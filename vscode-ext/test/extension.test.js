const assert = require("node:assert/strict");
const { dirname, join } = require("node:path");
const { test } = require("node:test");
const { requireWithVscode, vscode } = require("./vscodeStub");
const { CanvasPanel } = requireWithVscode("../out/canvasPanel");
const { activate } = requireWithVscode("../out/extension");
const { PROJECT_GLOB } = requireWithVscode("../out/projectPaths");

const workspace = { uri: vscode.Uri.file(join(__dirname, "../..")) };
const file = (...segments) => vscode.Uri.file(join(workspace.uri.fsPath, ...segments));
const acceptance = file("examples", "acceptance_example", "soc_top.stitch.yaml");
const subsystem = file("examples", "subsys_demo", "peri_subsys_top.stitch.yaml");

function activateCommands(t, { projects = [acceptance], loaded, showOpenDialog, showQuickPick, showInputBox, showWarningMessage } = {}) {
  const handlers = new Map();
  const opened = [];
  const mutations = [];
  const errors = [];
  const searches = [];
  const disposable = () => ({ dispose() {} });
  const context = { extensionUri: file("vscode-ext"), subscriptions: [] };
  Object.assign(vscode, {
    commands: {
      registerCommand(id, handler) {
        handlers.set(id, handler);
        return disposable();
      },
    },
    RelativePattern: class {
      constructor(base, pattern) {
        Object.assign(this, { base, pattern });
      }
    },
    window: {
      createOutputChannel: () => ({ ...disposable(), appendLine() {} }),
      showErrorMessage: (message) => errors.push(message),
      createTreeView: disposable,
      createTextEditorDecorationType: disposable,
      onDidChangeActiveTextEditor: disposable,
      onDidChangeTextEditorSelection: disposable,
      onDidChangeActiveColorTheme: disposable,
      showOpenDialog,
      showQuickPick,
      showInputBox,
      showWarningMessage,
    },
  });
  vscode.languages.registerCodeActionsProvider = disposable;
  Object.assign(vscode.workspace, {
    workspaceFolders: [workspace],
    getWorkspaceFolder(uri) {
      assert.ok(uri.fsPath);
      return workspace;
    },
    getConfiguration: () => ({ get: (_key, fallback) => fallback }),
    async findFiles(pattern, exclude) {
      searches.push([pattern, exclude]);
      return (pattern.pattern ?? pattern) === PROJECT_GLOB ? projects : [];
    },
    createFileSystemWatcher: () => ({ ...disposable(), onDidCreate: disposable, onDidDelete: disposable }),
    onDidChangeWorkspaceFolders: disposable,
    onDidChangeTextDocument: disposable,
    onDidSaveTextDocument: disposable,
    onDidOpenTextDocument: disposable,
    onDidCloseTextDocument: disposable,
    onDidChangeConfiguration: disposable,
  });
  t.mock.getter(CanvasPanel.prototype, "projectPath", () => (opened.at(-1) ?? loaded)?.fsPath);
  t.mock.method(CanvasPanel.prototype, "open", async (uri) => { opened.push(uri); });
  t.mock.method(CanvasPanel.prototype, "mutate", async (method, params) => { mutations.push([method, params]); });
  t.mock.method(CanvasPanel.prototype, "projectForWrapper", async () => undefined);
  activate(context);
  t.after(() => {
    for (const subscription of context.subscriptions) subscription.dispose();
    assert.deepEqual(errors, []);
  });
  return { handlers, opened, mutations, searches };
}

test("IP import treats sidebar context as a dialog request and passes the selected path to addIp", async (t) => {
  const source = file("examples", "subsys_demo", "ip", "timer_ip", "filelist.f");
  const dialogs = [];
  const { handlers, opened, mutations } = activateCommands(t, {
    async showOpenDialog(options) {
      dialogs.push(options);
      return [source];
    },
  });
  const importIp = handlers.get("socComposer.importIpFilelist");
  await importIp({ view: "socComposer.ipHierarchy" });
  await importIp({ fsPath: "", scheme: "file" });
  const expectedFilters = {
    "IP Filelists & RTL (*.f, *.v, *.sv)": ["f", "v", "sv"],
    "Filelist (*.f)": ["f"],
    "Verilog / SystemVerilog (*.v, *.sv)": ["v", "sv"],
  };
  assert.deepEqual(dialogs.map((options) => ({ ...options, defaultUri: options.defaultUri.fsPath })), [
    {
      title: "Import IP Filelists & RTL Files (Multi-Select)", canSelectMany: true,
      filters: expectedFilters, defaultUri: workspace.uri.fsPath,
    },
    {
      title: "Import IP Filelists & RTL Files (Multi-Select)", canSelectMany: true,
      filters: expectedFilters, defaultUri: dirname(acceptance.fsPath),
    },
  ]);
  assert.deepEqual(opened.map((uri) => uri.fsPath), [acceptance.fsPath, acceptance.fsPath]);
  assert.deepEqual(mutations, [
    ["project.addIp", { sourcePath: source.fsPath, autoInstantiate: true }],
    ["project.addIp", { sourcePath: source.fsPath, autoInstantiate: true }],
  ]);
});

test("IP import accepts an explicit RTL URI and skips a dialog result without a source path", async (t) => {
  const source = file("examples", "subsys_demo", "ip", "timer_ip", "timer_top.sv");
  const dialog = t.mock.fn(async () => [{ scheme: "file", fsPath: "" }]);
  const { handlers, mutations } = activateCommands(t, { loaded: subsystem, showOpenDialog: dialog });
  const importIp = handlers.get("socComposer.importIpFilelist");
  await importIp(source);
  assert.equal(dialog.mock.callCount(), 0);
  await importIp();
  assert.equal(dialog.mock.callCount(), 1);
  assert.deepEqual(mutations, [["project.addIp", { sourcePath: source.fsPath, autoInstantiate: true }]]);
});

test("IP import supports multi-select dialog and Explorer multi-selection (clickedUri, selectedUris[])", async (t) => {
  const macFlist = file("examples", "multi_ip_import_demo", "ip_a_mac", "filelist.f");
  const sensorFlist = file("examples", "multi_ip_import_demo", "ip_b_sensor", "filelist.f");
  const pwmCore = file("examples", "multi_ip_import_demo", "loose_rtl", "pwm_core.v");
  const pwmTop = file("examples", "multi_ip_import_demo", "loose_rtl", "pwm_top.sv");
  const watchdog = file("examples", "multi_ip_import_demo", "loose_rtl", "watchdog.v");
  const allSelected = [macFlist, sensorFlist, pwmCore, pwmTop, watchdog];

  const dialog = t.mock.fn(async (options) => {
    assert.equal(options.canSelectMany, true);
    return allSelected;
  });
  const { handlers, mutations } = activateCommands(t, { loaded: acceptance, showOpenDialog: dialog });
  const importIp = handlers.get("socComposer.importIpFilelist");
  const importSelected = handlers.get("socComposer.importSelectedFiles");

  await importIp({ view: "socComposer.ipHierarchy" });
  assert.equal(dialog.mock.callCount(), 1);

  await importIp(macFlist, allSelected);
  await importSelected(pwmTop, [pwmCore, pwmTop, watchdog]);
  assert.equal(dialog.mock.callCount(), 1);

  assert.deepEqual(mutations, [
    ["project.addIp", { sourcePaths: allSelected.map((uri) => uri.fsPath), autoInstantiate: true }],
    ["project.addIp", { sourcePaths: allSelected.map((uri) => uri.fsPath), autoInstantiate: true }],
    ["project.addIp", { sourcePaths: [pwmCore.fsPath, pwmTop.fsPath, watchdog.fsPath], autoInstantiate: true }],
  ]);
});

test("Switch Project lists workspace projects in path order and opens the selected project", async (t) => {
  const picker = t.mock.fn(async (items) => items[1]);
  const { handlers, opened, searches } = activateCommands(t, {
    projects: [subsystem, file("examples", "notes.yaml"), acceptance],
    loaded: acceptance,
    showQuickPick: picker,
  });
  await handlers.get("socComposer.switchProject")({ view: "socComposer.ipHierarchy" });
  assert.equal(picker.mock.callCount(), 1);
  const [items] = picker.mock.calls[0].arguments;
  assert.deepEqual(items.map(({ label, description }) => [label, description]), [
    ["$(check) soc_top.stitch.yaml", join("examples", "acceptance_example")],
    ["$(circuit-board) peri_subsys_top.stitch.yaml", join("examples", "subsys_demo")],
    ["$(folder) Browse for Project File...", undefined],
    ["$(new-file) Create New Project...", undefined],
  ]);
  assert.deepEqual(searches.at(-1), [PROJECT_GLOB, "**/{.git,.venv,node_modules,out}/**"]);
  assert.deepEqual(opened, [subsystem]);
});

test("Open Canvas handles toolbar context and prefers a nearby project for explicitly opened RTL", async (t) => {
  const { handlers, opened } = activateCommands(t, { loaded: acceptance, projects: [acceptance, subsystem] });
  const openCanvas = handlers.get("socComposer.openCanvas");
  await openCanvas({ view: "socComposer.ipHierarchy" });
  await openCanvas(file("examples", "subsys_demo", "ip", "timer_ip", "timer_top.sv"));
  assert.deepEqual(opened.map((uri) => uri.fsPath), [acceptance.fsPath, subsystem.fsPath]);
});

test("TreeView lifecycle commands edit placed instances and honor dialog cancellation", async (t) => {
  const renameDialog = t.mock.fn(async () => rename);
  const removeDialog = t.mock.fn(async () => remove);
  let rename;
  let remove;
  const { handlers, mutations } = activateCommands(t, {
    loaded: acceptance, showInputBox: renameDialog, showWarningMessage: removeDialog,
  });
  const placed = { instanceName: "u_dma", instancePath: ["u_dma"] };
  const nested = { instancePath: ["u_dma", "u_fifo"] };
  for (const action of ["renameInstance", "duplicateInstance", "removeInstance"]) {
    await handlers.get(`socComposer.${action}`)(nested);
  }
  assert.equal(renameDialog.mock.callCount(), 0);
  assert.equal(removeDialog.mock.callCount(), 0);

  await handlers.get("socComposer.renameInstance")(placed);
  await handlers.get("socComposer.removeInstance")(placed);
  assert.deepEqual(mutations, []);

  rename = "  u_dma0  ";
  remove = "Remove";
  await handlers.get("socComposer.renameInstance")(placed);
  await handlers.get("socComposer.duplicateInstance")(placed);
  await handlers.get("socComposer.removeInstance")(placed);
  assert.equal(renameDialog.mock.calls[0].arguments[0].value, "u_dma");
  assert.deepEqual(removeDialog.mock.calls[0].arguments, ["Remove u_dma from the canvas?", { modal: true }, "Remove"]);
  assert.deepEqual(mutations, [
    ["project.updateInstance", { instanceName: "u_dma", newName: "u_dma0" }],
    ["project.duplicateInstance", { instanceName: "u_dma" }],
    ["project.removeInstance", { instanceName: "u_dma" }],
  ]);
});

test("table, diagram, and search commands route to the active Canvas panel", async (t) => {
  const calls = [];
  t.mock.method(CanvasPanel.prototype, "exportTable", async () => { calls.push("exportTable"); });
  t.mock.method(CanvasPanel.prototype, "importTable", async () => { calls.push("importTable"); });
  t.mock.method(CanvasPanel.prototype, "requestDiagramExport", (format) => { calls.push(format); });
  t.mock.method(CanvasPanel.prototype, "openSearch", () => { calls.push("openSearch"); });
  const { handlers, opened } = activateCommands(t);
  for (const action of ["exportTable", "importTable", "exportDiagramSvg", "exportDiagramPng", "searchCanvas"]) {
    await handlers.get(`socComposer.${action}`)();
  }
  assert.deepEqual(opened, [acceptance]);
  assert.deepEqual(calls, ["exportTable", "importTable", "svg", "png", "openSearch"]);
});
