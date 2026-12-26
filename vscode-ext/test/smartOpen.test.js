const assert = require("node:assert/strict");
const { mkdir, mkdtemp, readdir, realpath, rm, symlink, writeFile } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { test } = require("node:test");
const { requireWithVscode, vscode } = require("./vscodeStub");
const { candidateItems, normalizeTargets, SmartOpen } = requireWithVscode("../out/smartOpen");

function setupVscode({ showQuickPick, showOpenDialog, showWarningMessage, isTrusted = true } = {}) {
  const warnings = [];
  const progressMessages = [];
  let cancelToken;
  vscode.workspace.isTrusted = isTrusted;
  vscode.workspace.textDocuments = [];
  vscode.workspace.getConfiguration = () => ({ get: (_key, fallback) => fallback });
  vscode.window = {
    activeTextEditor: undefined,
    showQuickPick,
    showOpenDialog,
    showWarningMessage: (msg) => { warnings.push(msg); return showWarningMessage?.(msg); },
    async withProgress(_options, task) {
      const source = new vscode.CancellationTokenSource();
      cancelToken = source;
      try {
        return await task({ report: (p) => progressMessages.push(p.message) }, source.token);
      } finally {
        source.dispose();
      }
    },
  };
  return { warnings, progressMessages, cancelProgress: () => cancelToken?.cancel() };
}

test("normalizeTargets preserves anchor, deduplicates symlinks, handles uppercase extensions, and skips invalid entries", async (t) => {
  const root = await realpath(await mkdtemp(join(tmpdir(), "soc-composer-targets-")));
  t.after(() => rm(root, { recursive: true, force: true }));
  const subDir = join(root, "ip_dir");
  await mkdir(subDir);
  const upperSv = join(root, "TOP.SV");
  const header = join(root, "defs.SVH");
  const proj = join(root, "design.soc.yaml");
  const readme = join(root, "README.md");
  const linkSv = join(root, "alias.sv");
  await Promise.all([
    writeFile(upperSv, "module top; endmodule\n"),
    writeFile(header, "`define W 8\n"),
    writeFile(proj, "top: design\n"),
    writeFile(readme, "# hi\n"),
  ]);
  await symlink(upperSv, linkSv);

  const nonFile = { scheme: "untitled", fsPath: "/untitled-1", toString: () => "untitled:/untitled-1" };
  const selected = [
    vscode.Uri.file(subDir),
    vscode.Uri.file(upperSv),
    vscode.Uri.file(linkSv),
    vscode.Uri.file(header),
    vscode.Uri.file(proj),
    vscode.Uri.file(readme),
    nonFile,
  ];
  // Anchor on header: header should come first, linkSv deduplicated with upperSv
  const openRes = await normalizeTargets(vscode.Uri.file(header), selected, undefined, false);
  assert.deepEqual(openRes.targets, [
    { path: header, kind: "file", explicit: true },
    { path: subDir, kind: "folder", explicit: true },
    { path: upperSv, kind: "file", explicit: true },
    { path: proj, kind: "file", explicit: true },
  ]);
  assert.equal(openRes.skipped.length, 2);
  assert.match(openRes.skipped[0], /README\.md is unsupported/);
  assert.match(openRes.skipped[1], /outside the local filesystem/);

  // adding = true rejects project YAML files
  const addRes = await normalizeTargets(vscode.Uri.file(proj), [vscode.Uri.file(proj), vscode.Uri.file(upperSv)], undefined, true);
  assert.deepEqual(addRes.targets, [{ path: upperSv, kind: "file", explicit: true }]);
  assert.match(addRes.skipped[0], /design\.soc\.yaml is unsupported/);
});

test("SmartOpen shows rich QuickPick on ambiguous choose intent and combines multi-selected RTL candidates", async (t) => {
  const root = await realpath(await mkdtemp(join(tmpdir(), "soc-composer-choose-")));
  t.after(() => rm(root, { recursive: true, force: true }));
  const ipA = join(root, "mac.sv");
  const ipB = join(root, "pwm.sv");
  await writeFile(ipA, "module mac; endmodule\n");
  await writeFile(ipB, "module pwm; endmodule\n");

  const candidates = [
    { id: "c1", kind: "wrapper", path: ipA, top: "mac", line: 1, unitId: "u1", children: 2, unresolved: 0, reasons: ["has active instances"] },
    { id: "c2", kind: "leaf", path: ipB, top: "pwm", line: 1, unitId: "u2", children: 0, unresolved: 1, reasons: ["standalone module"] },
  ];
  const items = candidateItems(candidates);
  assert.equal(items[0].label, "mac");
  assert.match(items[0].description, /2 child instances · 0 unresolved/);
  assert.match(items[0].detail, /mac\.sv:1 · has active instances/);

  let pickChoice;
  const pickCalls = [];
  setupVscode({
    showQuickPick: async (list, options) => {
      pickCalls.push({ list, options });
      return pickChoice ? pickChoice(list) : undefined;
    },
  });

  const accepted = [];
  const rpcCalls = [];
  let scanDisposed = 0;
  const smart = new SmartOpen({
    createScanClient(_resource, onProgress) {
      return {
        verifiedLaunch: { executable: "/usr/bin/python3", args: ["-m", "rtl_studio.server.rpc_server"] },
        async request(method, params) {
          rpcCalls.push([method, params]);
          if (method === "workspace.inspectTargets") {
            onProgress({ scanId: params.scanId, phase: "parse", done: 2, total: 2 });
            return { scanId: params.scanId, fingerprint: "fp-scan", intent: "choose", candidates, selectedIds: [], issues: [], truncated: false };
          }
          return {
            mode: "draft", yamlText: "top: soc_top\n", fingerprint: "fp-open", inputPaths: [ipA, ipB], issues: [], lossless: true,
            state: { protocolVersion: 2, topModule: "soc_top", yamlPath: params.draftPath, wrapperPath: join(root, "soc_top.sv"),
              wrapperCode: "module soc_top; endmodule\n", ipTree: [], nodes: [], edges: [], drcFindings: [], lineIndex: { yaml: {}, verilog: {} } },
          };
        },
        dispose() { scanDisposed++; },
      };
    },
    publishOpenProgress() {},
    finishOpenProgress() {},
    getAddTarget: () => undefined,
    acceptSmart: async (result, draftPath, add, _token, launch) => { accepted.push({ result, draftPath, add, launch }); },
  });
  t.after(() => smart.dispose());

  // Cancelling QuickPick does not call project.openSmart or acceptSmart
  await smart.open(vscode.Uri.file(root));
  assert.equal(pickCalls.length, 1);
  assert.equal(pickCalls[0].options.canPickMany, true);
  assert.equal(accepted.length, 0);
  assert.equal(scanDisposed, 1);

  // Multi-selecting two RTL candidates opens as "composition" and writes ZERO files
  pickChoice = (list) => list;
  await smart.open(vscode.Uri.file(root));
  assert.equal(rpcCalls.at(-1)[0], "project.openSmart");
  assert.equal(rpcCalls.at(-1)[1].intent, "composition");
  assert.deepEqual(rpcCalls.at(-1)[1].candidateIds, ["c1", "c2"]);
  assert.equal(accepted.length, 1);
  assert.equal(accepted[0].launch.executable, "/usr/bin/python3");
  assert.deepEqual((await readdir(root)).sort(), ["mac.sv", "pwm.sv"]);
});

test("SmartOpen handles empty scan without creating YAML and retries with Select .f", async (t) => {
  const root = await realpath(await mkdtemp(join(tmpdir(), "soc-composer-empty-")));
  t.after(() => rm(root, { recursive: true, force: true }));
  const flist = join(root, "rtl.f");
  await writeFile(flist, "top.sv\n");

  let inspectCount = 0;
  const quickPickPrompts = [];
  setupVscode({
    showQuickPick: async (items, options) => {
      quickPickPrompts.push({ items, options });
      return items[0]; // "Select .f"
    },
    showOpenDialog: async () => [vscode.Uri.file(flist)],
  });

  const accepted = [];
  const smart = new SmartOpen({
    createScanClient() {
      return {
        async request(method, params) {
          if (method === "workspace.inspectTargets") {
            inspectCount++;
            if (inspectCount === 1) {
              return { scanId: params.scanId, fingerprint: "fp0", intent: "empty", candidates: [], selectedIds: [],
                issues: [{ code: "EMPTY", severity: "info", message: "No RTL files found" }], truncated: false };
            }
            return { scanId: params.scanId, fingerprint: "fp1", intent: "leaf",
              candidates: [{ id: "c1", kind: "leaf", path: flist, top: "top", unitId: "u1", children: 0, unresolved: 0, reasons: ["from .f"] }],
              selectedIds: ["c1"], issues: [], truncated: false };
          }
          return {
            mode: "draft", yamlText: "top: top\n", fingerprint: "fp2", inputPaths: [flist], issues: [], lossless: true,
            state: { protocolVersion: 2, topModule: "top", yamlPath: params.draftPath, wrapperPath: join(root, "top.sv"),
              wrapperCode: "module top; endmodule\n", ipTree: [], nodes: [], edges: [], drcFindings: [], lineIndex: { yaml: {}, verilog: {} } },
          };
        },
        dispose() {},
      };
    },
    publishOpenProgress() {},
    finishOpenProgress() {},
    getAddTarget: () => undefined,
    acceptSmart: async (result) => { accepted.push(result); },
  });
  t.after(() => smart.dispose());

  await smart.open(vscode.Uri.file(root));
  assert.equal(inspectCount, 2);
  assert.deepEqual(quickPickPrompts[0].items, ["Select .f", "Add Search Path"]);
  assert.match(quickPickPrompts[0].options.placeHolder, /No RTL files found/);
  assert.equal(accepted.length, 1);
  assert.deepEqual(await readdir(root), ["rtl.f"]);
});

test("SmartOpen cancellation immediately disposes the scan client and untrusted workspaces are rejected", async (t) => {
  const root = await realpath(await mkdtemp(join(tmpdir(), "soc-composer-cancel-")));
  t.after(() => rm(root, { recursive: true, force: true }));
  const sv = join(root, "leaf.sv");
  await writeFile(sv, "module leaf; endmodule\n");

  setupVscode({ isTrusted: false });
  const untrusted = new SmartOpen({
    createScanClient() { throw new Error("should not spawn"); },
    publishOpenProgress() {},
    finishOpenProgress() {},
    getAddTarget: () => undefined,
    acceptSmart: async () => {},
  });
  await assert.rejects(untrusted.open(vscode.Uri.file(sv)), /Trust the workspace/);

  setupVscode({ isTrusted: true });
  let disposed = false;
  let finishedScanId;
  let acceptedCount = 0;
  let rejectPending;
  const smart = new SmartOpen({
    createScanClient() {
      return {
        request(_method, params) {
          setTimeout(() => smart.cancel(params.scanId), 10);
          return new Promise((_resolve, reject) => { rejectPending = reject; });
        },
        dispose() {
          disposed = true;
          rejectPending?.(new Error("disposed"));
        },
      };
    },
    publishOpenProgress() {},
    finishOpenProgress(scanId) { finishedScanId = scanId; },
    getAddTarget: () => undefined,
    acceptSmart: async () => { acceptedCount++; },
  });
  t.after(() => smart.dispose());

  await smart.open(vscode.Uri.file(sv));
  assert.equal(disposed, true);
  assert.ok(finishedScanId);
  assert.equal(acceptedCount, 0);
});
