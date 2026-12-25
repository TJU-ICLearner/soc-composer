const assert = require("node:assert/strict");
const { mkdtemp, readFile, realpath, rm, writeFile } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { test } = require("node:test");
const { requireWithVscode, vscode } = require("./vscodeStub");
const { CanvasPanel } = requireWithVscode("../out/canvasPanel");

test("syncs the RTL-first workbench through canvas edits, history, and manual saves", async (t) => {
  const directory = await realpath(await mkdtemp(join(tmpdir(), "soc-composer-panel-")));
  t.after(() => rm(directory, { recursive: true, force: true }));
  const yamlPath = join(directory, "project.stitch.yaml");
  const wrapperPath = join(directory, "top.sv");
  const original = "output: top.sv\nport: clk\n";
  const renamed = original.replace("clk", "clock_in");
  const manuallyRenamed = original.replace("clk", "sys_clk");
  await writeFile(yamlPath, original);

  const posts = [];
  const titles = [];
  const opened = [];
  const calls = [];
  const log = [];
  const settings = {};
  let saved;
  let themeChanged;
  let applyEdit = true;
  const disposable = () => ({ dispose() {} });
  const open = async (uri) => {
    const existing = vscode.workspace.textDocuments.find((doc) => doc.uri.fsPath === uri.fsPath);
    if (existing) return existing;
    let contents = await readFile(uri.fsPath, "utf8");
    const doc = {
      uri, version: 1, isDirty: false, eol: 1,
      getText: () => contents,
      positionAt: (offset) => new vscode.Position(0, offset),
      change(text) { contents = text; doc.version++; doc.isDirty = true; },
      async save() {
        await writeFile(uri.fsPath, contents);
        doc.isDirty = false;
        saved(doc);
        return true;
      },
    };
    vscode.workspace.textDocuments.push(doc);
    return doc;
  };
  Object.assign(vscode, {
    ColorThemeKind: { Light: 1, Dark: 2, HighContrast: 3, HighContrastLight: 4 },
    ConfigurationTarget: { Global: 1 },
    EndOfLine: { LF: 1, CRLF: 2 },
    ViewColumn: { One: 1, Two: 2 },
    WorkspaceEdit: class {
      replace(uri, range, text) { this.replacement = { uri, range, text }; }
    },
    window: {
      activeColorTheme: { kind: 4 },
      createTextEditorDecorationType: disposable,
      onDidChangeActiveTextEditor: disposable,
      onDidChangeTextEditorSelection: disposable,
      onDidChangeActiveColorTheme(listener) { themeChanged = listener; return disposable(); },
      setStatusBarMessage(message) { log.push(message); return disposable(); },
      async showTextDocument(uri, options) {
        opened.push([uri.fsPath, options.viewColumn]);
        return { document: await open(uri), selection: { active: new vscode.Position(0, 0) } };
      },
    },
  });
  Object.assign(vscode.workspace, {
    getWorkspaceFolder: () => undefined,
    getConfiguration: () => ({
      get: (key, fallback) => settings[key] ?? fallback,
      inspect: () => undefined,
      update: async (key, value) => { settings[key] = value; },
    }),
    openTextDocument: open,
    onDidChangeTextDocument: disposable,
    onDidSaveTextDocument(listener) { saved = listener; return disposable(); },
    onDidOpenTextDocument: disposable,
    onDidCloseTextDocument: disposable,
    onDidChangeConfiguration: disposable,
    async applyEdit({ replacement }) {
      if (!applyEdit) return false;
      const doc = await open(replacement.uri);
      assert.equal(replacement.range.end.character, doc.getText().length);
      doc.change(replacement.text);
      return true;
    },
  });

  const wrapperCode = (text) => `module top(input ${/port: (\w+)/.exec(text)[1]});\nendmodule\n`;
  const result = (yamlText) => ({
    yamlText,
    state: {
      protocolVersion: 2, topModule: "top", yamlPath, wrapperPath, wrapperCode: wrapperCode(yamlText),
      ipTree: [], nodes: [], edges: [], drcFindings: [], lineIndex: { yaml: {}, verilog: {} },
    },
  });
  const panel = new CanvasPanel(vscode.Uri.file(directory), { setLanguage() {}, setProject() {} },
    { clear() {}, update() {} }, { appendLine: (message) => log.push(message) }, () => {});
  t.after(() => panel.dispose());
  panel.view.open = async () => {};
  panel.view.post = (message) => posts.push(message);
  panel.view.setTitle = (title) => titles.push(title);
  panel.client = () => ({
    async request(method, params) {
      calls.push([method, params]);
      if (method === "project.renameTopPort") return result(renamed);
      if (method === "project.syncFromWrapper") {
        if (params.wrapperText.includes("broken")) throw new Error("RTL syntax error");
        return result(manuallyRenamed);
      }
      return result(params.text);
    },
  });

  assert.equal((await panel.projectForWrapper(vscode.Uri.file(wrapperPath))).fsPath, yamlPath);
  await panel.open(vscode.Uri.file(yamlPath));
  assert.deepEqual(opened, [[wrapperPath, vscode.ViewColumn.One]]);
  assert.equal(await readFile(wrapperPath, "utf8"), wrapperCode(original));
  assert.equal(posts.find((message) => message.type === "state").theme, "light");
  assert.equal(titles.at(-1), "SoC Composer — top");
  assert.deepEqual(posts.at(-1), { type: "cursorChanged", fileKind: "verilog", line: 1 });

  const change = { type: "renameTopPort", oldName: "clk", newName: "clock_in" };
  applyEdit = false;
  await assert.rejects(panel.handleMessage(change), /could not update the generated RTL wrapper/);
  assert.equal(await readFile(yamlPath, "utf8"), original);
  applyEdit = true;
  await panel.handleMessage(change);
  assert.equal(await readFile(yamlPath, "utf8"), renamed);
  assert.equal(await readFile(wrapperPath, "utf8"), wrapperCode(renamed));
  assert.equal(calls.some(([method]) => method === "project.syncFromWrapper"), false);

  await panel.moveHistory("undo");
  assert.equal(await readFile(yamlPath, "utf8"), original);
  assert.equal(await readFile(wrapperPath, "utf8"), wrapperCode(original));
  await panel.moveHistory("redo");
  assert.equal(await readFile(yamlPath, "utf8"), renamed);
  assert.equal(await readFile(wrapperPath, "utf8"), wrapperCode(renamed));
  assert.deepEqual(opened, [[wrapperPath, vscode.ViewColumn.One]]);

  const wrapper = await open(vscode.Uri.file(wrapperPath));
  saved(wrapper);
  await panel.pendingOperation;
  assert.equal(calls.some(([method]) => method === "project.syncFromWrapper"), false);
  await panel.handleMessage({ type: "promoteToTop", endpoint: "u_dma.en" });
  assert.deepEqual(calls.at(-1), ["project.promoteToTop", {
    filePath: yamlPath, text: renamed, bundleBuses: true, endpoint: "u_dma.en",
  }]);
  await panel.handleMessage({ type: "removeTopPort", portName: "clock_in" });
  assert.deepEqual(calls.at(-1), ["project.removeTopPort", {
    filePath: yamlPath, text: renamed, bundleBuses: true, portName: "clock_in",
  }]);
  wrapper.change("broken RTL\n");
  await wrapper.save();
  await panel.pendingOperation;
  assert.equal(await readFile(yamlPath, "utf8"), renamed);
  assert.equal(await readFile(wrapperPath, "utf8"), "broken RTL\n");
  assert.ok(log.some((line) => line.includes("RTL syntax error")));
  wrapper.change(`// manually changed\n${wrapperCode(manuallyRenamed)}`);
  await wrapper.save();
  await panel.pendingOperation;
  assert.equal(await readFile(yamlPath, "utf8"), manuallyRenamed);
  assert.equal(await readFile(wrapperPath, "utf8"), wrapperCode(manuallyRenamed));
  assert.equal(calls.filter(([method]) => method === "project.syncFromWrapper").length, 2);

  vscode.window.activeColorTheme.kind = vscode.ColorThemeKind.Dark;
  themeChanged();
  assert.deepEqual(posts.at(-1), { type: "themeChanged", theme: "dark" });
  await panel.handleMessage({ type: "toggleTheme", theme: "light" });
  assert.equal(settings.theme, "light");
  assert.deepEqual(posts.at(-1), { type: "themeChanged", theme: "light" });
  const postCount = posts.length;
  themeChanged();
  assert.equal(posts.length, postCount);
  await panel.handleMessage({ type: "openYaml" });
  assert.deepEqual(opened.at(-1), [yamlPath, vscode.ViewColumn.One]);

  // Verify .soc.yaml sibling discovery for RTL-first wrapper opening.
  const socYamlPath = join(directory, "alt_top.soc.yaml");
  const altWrapperPath = join(directory, "alt_top.sv");
  await writeFile(socYamlPath, "top: alt_top\noutput: alt_top.sv\n");
  await writeFile(altWrapperPath, "module alt_top; endmodule\n");
  assert.equal((await panel.projectForWrapper(vscode.Uri.file(altWrapperPath))).fsPath, socYamlPath);
});
