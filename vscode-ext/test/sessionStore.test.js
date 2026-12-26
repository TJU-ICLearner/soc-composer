const assert = require("node:assert/strict");
const { link, mkdtemp, readdir, readFile, realpath, rm, symlink, writeFile } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { test } = require("node:test");
const { requireWithVscode, vscode } = require("./vscodeStub");
const {
  assertManagedOutput, logicalDraftPath, PREVIEW_SCHEME, PreviewStore, readOutput, rejectExisting, sameContext, saveDraftAs,
} = requireWithVscode("../out/sessionStore");

test("PreviewStore serves virtual documents and fires onDidChange only when text changes", (t) => {
  const store = new PreviewStore();
  t.after(() => store.dispose());
  const changed = [];
  store.onDidChange((uri) => changed.push(uri.toString()));

  const uri = store.update("sess-1", "/tmp/soc_top.sv", "module soc_top; endmodule\n");
  assert.equal(uri.scheme, PREVIEW_SCHEME);
  assert.equal(store.provideTextDocumentContent(uri), "module soc_top; endmodule\n");
  assert.equal(changed.length, 1);

  // Same content does not fire duplicate change
  store.update("sess-1", "/tmp/soc_top.sv", "module soc_top; endmodule\n");
  assert.equal(changed.length, 1);

  // Updated content fires change
  store.update("sess-1", "/tmp/soc_top.sv", "module soc_top(input clk); endmodule\n");
  assert.equal(changed.length, 2);
  assert.equal(store.provideTextDocumentContent(uri), "module soc_top(input clk); endmodule\n");
});

test("sameContext compares sessionId, revision, and instancePath and logicalDraftPath does not touch disk", async (t) => {
  const dir = await realpath(await mkdtemp(join(tmpdir(), "soc-composer-store-")));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const draft1 = logicalDraftPath(dir);
  const draft2 = logicalDraftPath(dir);
  assert.notEqual(draft1, draft2);
  assert.match(draft1, /\.soc\.yaml$/);
  assert.deepEqual(await readdir(dir), []);

  const a = { sessionId: "s1", revision: 2, instancePath: ["u_sub", "u_dma"] };
  assert.equal(sameContext(a, { sessionId: "s1", revision: 2, instancePath: ["u_sub", "u_dma"] }), true);
  assert.equal(sameContext(a, { sessionId: "s1", revision: 3, instancePath: ["u_sub", "u_dma"] }), false);
  assert.equal(sameContext(a, { sessionId: "s2", revision: 2, instancePath: ["u_sub", "u_dma"] }), false);
  assert.equal(sameContext(a, { sessionId: "s1", revision: 2, instancePath: ["u_sub"] }), false);
  assert.equal(sameContext(a, undefined), false);
});

test("saveDraftAs publishes only the chosen .soc.yaml and refuses overwriting existing files or RTL inputs", async (t) => {
  const dir = await realpath(await mkdtemp(join(tmpdir(), "soc-composer-saveas-")));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const inputRtl = join(dir, "leaf.sv");
  const existingYaml = join(dir, "existing.soc.yaml");
  const existingOut = join(dir, "existing_top.sv");
  await Promise.all([
    writeFile(inputRtl, "module leaf; endmodule\n"),
    writeFile(existingYaml, "top: existing\n"),
    writeFile(existingOut, "module existing_top; endmodule\n"),
  ]);

  const doc = { filePath: logicalDraftPath(dir), text: "top: soc_top\n", bundleBuses: true };
  const makePrepare = (outputPath, inputPaths = [inputRtl]) => async (destination) => ({
    yamlText: "top: soc_top\noutput: soc_top.generated.sv\n",
    fingerprint: "fp1",
    inputPaths,
    issues: [],
    lossless: true,
    outputPath,
    state: {
      protocolVersion: 2, topModule: "soc_top", yamlPath: destination, wrapperPath: outputPath,
      wrapperCode: "module soc_top; endmodule\n", ipTree: [], nodes: [], edges: [], drcFindings: [], lineIndex: { yaml: {}, verilog: {} },
    },
  });

  // Rejects non-.soc.yaml filename
  await assert.rejects(
    saveDraftAs(vscode.Uri.file(join(dir, "bad.sv")), doc, makePrepare(join(dir, "soc_top.generated.sv"))),
    /ending in \.soc\.yaml/,
  );

  // Rejects existing destination file
  await assert.rejects(
    saveDraftAs(vscode.Uri.file(existingYaml), doc, makePrepare(join(dir, "soc_top.generated.sv"))),
    /already exists/,
  );

  // Rejects output overlapping an input RTL file
  await assert.rejects(
    saveDraftAs(vscode.Uri.file(join(dir, "overlap.soc.yaml")), doc, makePrepare(inputRtl)),
    /would overlap a project input/,
  );

  // Rejects existing output file
  await assert.rejects(
    saveDraftAs(vscode.Uri.file(join(dir, "clash.soc.yaml")), doc, makePrepare(existingOut)),
    /already exists/,
  );

  // Succeeds on clean destination and writes ONLY the chosen YAML
  const cleanDest = join(dir, "my_soc.soc.yaml");
  const cleanOut = join(dir, "soc_top.generated.sv");
  const saved = await saveDraftAs(vscode.Uri.file(cleanDest), doc, makePrepare(cleanOut));
  assert.equal(saved.destination, cleanDest);
  assert.equal(await readFile(cleanDest, "utf8"), "top: soc_top\noutput: soc_top.generated.sv\n");
  await assert.rejects(rejectExisting(cleanDest), /already exists/);
  await assert.rejects(readFile(cleanOut, "utf8"), { code: "ENOENT" });
});

test("readOutput and assertManagedOutput reject symlinks, hardlinks, and external edits", async (t) => {
  const dir = await realpath(await mkdtemp(join(tmpdir(), "soc-composer-managed-")));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const managedPath = join(dir, "top.sv");
  const symPath = join(dir, "sym.sv");
  const hardPath = join(dir, "hard.sv");
  await writeFile(managedPath, "module top; endmodule\n");
  await symlink(managedPath, symPath);

  await assert.rejects(readOutput(symPath), /no aliases/);
  const snapshot = await readOutput(managedPath);
  await assertManagedOutput(snapshot);

  // External text change detected
  await writeFile(managedPath, "module top; /* edited */ endmodule\n");
  await assert.rejects(assertManagedOutput(snapshot), /changed outside SoC Composer/);

  // Hardlink (nlink > 1) rejected
  await link(managedPath, hardPath);
  await assert.rejects(readOutput(managedPath), /no aliases/);
});
