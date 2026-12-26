const assert = require("node:assert/strict");
const { mkdtemp, rm } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { test } = require("node:test");
const { requireWithVscode, vscode } = require("./vscodeStub");
const { CanvasPanel } = requireWithVscode("../out/canvasPanel");
const backendBootstrap = require("../out/backendBootstrap");
const { activate } = requireWithVscode("../out/extension");
const { PROJECT_GLOB } = requireWithVscode("../out/projectPaths");
const { BackendSetupRequiredError, RpcClient } = require("../out/rpcClient");
const { SmartOpen } = requireWithVscode("../out/smartOpen");

const workspace = { uri: vscode.Uri.file(join(__dirname, "../..")) };
const file = (...segments) => vscode.Uri.file(join(workspace.uri.fsPath, ...segments));
const acceptance = file("examples", "acceptance_example", "soc_top.stitch.yaml");
const subsystem = file("examples", "subsys_demo", "peri_subsys_top.stitch.yaml");

function activateCommands(t, { projects = [acceptance], loaded, addTarget, drafts = [], showOpenDialog, showQuickPick,
  showInputBox, showWarningMessage, showErrorMessage, withProgress, getConfiguration, extensionUri = file("vscode-ext") } = {}) {
  const handlers = new Map();
  const opened = [];
  const mutations = [];
  const smartCalls = [];
  const errors = [];
  const searches = [];
  const contexts = [];
  const outputShows = [];
  const disposable = () => ({ dispose() {} });
  const context = { extensionUri, subscriptions: [], globalStorageUri: file("vscode-ext", "out", "global-storage"),
    extension: { packageJSON: require("../package.json") } };
  Object.assign(vscode, {
    commands: {
      registerCommand(id, handler) {
        handlers.set(id, handler);
        return disposable();
      },
      async executeCommand(id, ...args) {
        contexts.push([id, ...args]);
        return handlers.get(id)?.(...args);
      },
    },
    RelativePattern: class {
      constructor(base, pattern) {
        Object.assign(this, { base, pattern });
      }
    },
    window: {
      createOutputChannel: () => ({ ...disposable(), appendLine() {}, append() {}, show: (preserveFocus) => outputShows.push(preserveFocus) }),
      showErrorMessage: showErrorMessage ?? ((message) => errors.push(message)),
      showInformationMessage: () => undefined,
      createTreeView: () => ({ ...disposable(), title: "" }),
      createTextEditorDecorationType: disposable,
      onDidChangeActiveTextEditor: disposable,
      onDidChangeTextEditorSelection: disposable,
      onDidChangeActiveColorTheme: disposable,
      showOpenDialog,
      showQuickPick,
      showInputBox,
      showWarningMessage,
      withProgress,
    },
  });
  vscode.languages.registerCodeActionsProvider = disposable;
  Object.assign(vscode.workspace, {
    workspaceFolders: [workspace],
    getWorkspaceFolder(uri) {
      assert.ok(uri.fsPath);
      return workspace;
    },
    getConfiguration: getConfiguration ?? (() => ({ get: (_key, fallback) => fallback })),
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
  t.mock.method(CanvasPanel.prototype, "mutate", async (method, params, _path, ctx) => { mutations.push([method, params, ctx]); });
  t.mock.method(CanvasPanel.prototype, "getAddTarget", () => addTarget);
  t.mock.method(CanvasPanel.prototype, "storedDrafts", () => drafts);
  t.mock.method(SmartOpen.prototype, "open", async (clicked, selected, adding = false) => {
    smartCalls.push({ clicked: clicked?.fsPath, selected: selected?.map((uri) => uri.fsPath), adding });
  });
  activate(context);
  t.after(() => {
    for (const subscription of context.subscriptions) subscription.dispose();
    assert.deepEqual(errors, []);
  });
  return { handlers, opened, mutations, smartCalls, searches, contexts, context, outputShows };
}

test("Smart Open and Add Targets commands route Explorer selections and multi-selections to SmartOpen", async (t) => {
  const folder = file("examples", "multi_ip_import_demo");
  const rtl = file("examples", "multi_ip_import_demo", "loose_rtl", "pwm_top.sv");
  const flist = file("examples", "multi_ip_import_demo", "ip_a_mac", "filelist.f");
  const { handlers, smartCalls } = activateCommands(t);

  await handlers.get("socComposer.openSmart")(folder);
  await handlers.get("socComposer.openSmart")(rtl, [folder, rtl, flist]);
  await handlers.get("socComposer.addTargets")(flist, [rtl, flist]);

  assert.deepEqual(smartCalls, [
    { clicked: folder.fsPath, selected: undefined, adding: false },
    { clicked: rtl.fsPath, selected: [folder.fsPath, rtl.fsPath, flist.fsPath], adding: false },
    { clicked: flist.fsPath, selected: [rtl.fsPath, flist.fsPath], adding: true },
  ]);
});

test("IP import aliases delegate to SmartOpen and honor active add target without creating YAML", async (t) => {
  const source = file("examples", "subsys_demo", "ip", "timer_ip", "timer_top.sv");
  const flist = file("examples", "subsys_demo", "ip", "timer_ip", "filelist.f");
  const { handlers: noCanvas, smartCalls: openCalls } = activateCommands(t);
  await noCanvas.get("socComposer.importIpFilelist")({ view: "socComposer.ipHierarchy" });
  await noCanvas.get("socComposer.importSelectedFiles")(source, [source, flist]);
  assert.deepEqual(openCalls, [
    { clicked: undefined, selected: undefined, adding: false },
    { clicked: source.fsPath, selected: [source.fsPath, flist.fsPath], adding: false },
  ]);

  const { handlers: withCanvas, smartCalls: addCalls } = activateCommands(t, {
    loaded: subsystem,
    addTarget: { ctx: { sessionId: "s1", revision: 1, instancePath: [] }, doc: { filePath: subsystem.fsPath, text: "", bundleBuses: true }, title: "sub", instanceCount: 1 },
  });
  await withCanvas.get("socComposer.importIpFilelist")(source);
  assert.deepEqual(addCalls, [{ clicked: source.fsPath, selected: undefined, adding: true }]);
});

test("contributes localized Open with SoC Composer and Add to Current Canvas menus in explorer/context", () => {
  const pkg = require("../package.json");
  const nlsEn = require("../package.nls.json");
  const nlsZh = require("../package.nls.zh-cn.json");
  assert.equal(pkg.version, "2.4.0");
  assert.equal(pkg.contributes.commands.find(({ command }) => command === "socComposer.setupBackend").title, "%command.setupBackend%");
  assert.equal(pkg.contributes.commands.find(({ command }) => command === "socComposer.syncIpDiff").title, "%command.syncIpDiff%");
  assert.equal(pkg.contributes.commands.find(({ command }) => command === "socComposer.importIpxact").title, "%command.importIpxact%");
  assert.equal(pkg.contributes.commands.find(({ command }) => command === "socComposer.exportIpxact").title, "%command.exportIpxact%");
  assert.equal(pkg.contributes.commands.find(({ command }) => command === "socComposer.exportReviewPack").title, "%command.exportReviewPack%");
  assert.equal(pkg.contributes.commands.find(({ command }) => command === "socComposer.configureBusTemplates").title, "%command.configureBusTemplates%");
  assert.equal(nlsEn["command.setupBackend"], "Setup / Repair Python Backend");
  assert.equal(nlsZh["command.setupBackend"], "安装 / 修复 Python 后端");
  assert.equal(nlsEn["command.syncIpDiff"], "Check IP Upgrade Diff");
  assert.equal(nlsZh["command.syncIpDiff"], "检查 IP 升级差异");
  assert.equal(nlsEn["command.openSmart"], "Open with SoC Composer");
  assert.equal(nlsEn["command.addTargets"], "Add to Current Canvas");
  assert.equal(nlsZh["command.openSmart"], "用 SoC Composer 打开");
  assert.equal(nlsZh["command.addTargets"], "添加到当前画布");
  assert.ok(nlsEn["command.importIpxact"] && nlsZh["command.importIpxact"]);
  assert.ok(nlsEn["command.exportIpxact"] && nlsZh["command.exportIpxact"]);
  assert.ok(nlsEn["command.exportReviewPack"] && nlsZh["command.exportReviewPack"]);
  assert.ok(nlsEn["command.configureBusTemplates"] && nlsZh["command.configureBusTemplates"]);

  const explorerMenu = pkg.contributes.menus["explorer/context"];
  assert.deepEqual(explorerMenu.map((entry) => entry.command), [
    "socComposer.openSmart",
    "socComposer.addTargets",
    "socComposer.importIpxact",
  ]);
  assert.match(explorerMenu[0].when, /explorerResourceIsFolder/);
  assert.match(explorerMenu[0].when, /vh\|svh/);
  assert.match(explorerMenu[0].when, /\/i\)$/);
  assert.match(explorerMenu[1].when, /socComposer\.canAdd/);
  assert.match(explorerMenu[2].when, /resourceExtname == \.xml/);
  assert.ok(pkg.contributes.menus.commandPalette.some((entry) => entry.command === "socComposer.importSelectedFiles" && entry.when === "false"));
});

test("automatic recovery invokes the setup command with cancellable progress and the extension's runtime paths", async (t) => {
  const root = await mkdtemp(join(tmpdir(), "soc-composer-recovery-"));
  t.after(() => rm(root, { force: true, recursive: true }));
  const cancellation = new vscode.CancellationTokenSource();
  t.after(() => cancellation.dispose());
  const setup = t.mock.method(backendBootstrap, "bootstrapManagedBackend", async () => {
    cancellation.cancel();
    throw new Error("cancelled");
  });
  const prompt = t.mock.fn(async (_message, first) => first);
  const withProgress = t.mock.fn(async (_options, task) => task({ report() {} }, cancellation.token));
  const { context, contexts } = activateCommands(t, { extensionUri: vscode.Uri.file(root), showErrorMessage: prompt, withProgress });
  const client = new RpcClient({ cwd: context.extensionUri.fsPath, env: { PATH: "" } });
  t.after(() => client.dispose());
  await assert.rejects(client.connect(), BackendSetupRequiredError);
  assert.deepEqual(prompt.mock.calls[0].arguments.slice(1), [
    "Setup Backend Automatically (Recommended)", "Select Python Interpreter...", "Show Output",
  ]);
  assert.equal(prompt.mock.callCount(), 1);
  assert.ok(contexts.some(([id, repair]) => id === "socComposer.setupBackend" && repair === false));
  assert.equal(withProgress.mock.calls[0].arguments[0].cancellable, true);
  const [options] = setup.mock.calls[0].arguments;
  assert.equal(options.extensionPath, context.extensionUri.fsPath);
  assert.equal(options.globalStoragePath, context.globalStorageUri.fsPath);
  assert.equal(options.extVersion, "2.4.0");
  assert.equal(options.forceReinstall, false);
  assert.equal(options.token, cancellation.token);
});

test("backend recovery can show the output and select a Python interpreter in the effective settings scope", async (t) => {
  const root = await mkdtemp(join(tmpdir(), "soc-composer-actions-"));
  t.after(() => rm(root, { force: true, recursive: true }));
  const missingPython = join(root, "selected-python");
  let choice = "Show Output";
  const update = t.mock.fn(async () => undefined);
  const { context, outputShows } = activateCommands(t, {
    extensionUri: vscode.Uri.file(root),
    showErrorMessage: async () => choice,
    showOpenDialog: async () => [vscode.Uri.file(missingPython)],
    getConfiguration: () => ({ get: (_key, fallback) => fallback, inspect: () => ({ workspaceFolderValue: "old" }), update }),
  });
  const client = new RpcClient({ cwd: context.extensionUri.fsPath, env: { PATH: "" } });
  t.after(() => client.dispose());
  await assert.rejects(client.connect(), BackendSetupRequiredError);
  assert.deepEqual(outputShows, [true]);
  choice = "Select Python Interpreter...";
  await assert.rejects(client.connect(), /could not start the selected backend/);
  assert.deepEqual(update.mock.calls[0].arguments, ["pythonPath", missingPython, vscode.ConfigurationTarget.WorkspaceFolder]);
});

test("Switch Project lists workspace projects in path order plus unsaved drafts and opens the selected project", async (t) => {
  const picker = t.mock.fn(async (items) => items[1]);
  const draftUri = vscode.Uri.file(join(workspace.uri.fsPath, ".soc-composer-draft.soc.yaml"));
  const { handlers, opened, searches } = activateCommands(t, {
    projects: [subsystem, file("examples", "notes.yaml"), acceptance],
    loaded: acceptance,
    drafts: [{ uri: draftUri, name: "draft_top" }],
    showQuickPick: picker,
  });
  await handlers.get("socComposer.switchProject")({ view: "socComposer.ipHierarchy" });
  assert.equal(picker.mock.callCount(), 1);
  const [items] = picker.mock.calls[0].arguments;
  assert.deepEqual(items.map(({ label, description }) => [label, description]), [
    ["$(check) soc_top.stitch.yaml", join("examples", "acceptance_example")],
    ["$(circuit-board) peri_subsys_top.stitch.yaml", join("examples", "subsys_demo")],
    ["$(edit) draft_top", "Unsaved draft"],
    ["$(folder) Browse for Project File...", undefined],
    ["$(new-file) Create New Project...", undefined],
  ]);
  assert.deepEqual(searches.at(-1), [PROJECT_GLOB, "**/{.git,.venv,node_modules,out,build,sim,__pycache__}/**"]);
  assert.deepEqual(opened, [subsystem]);
});

test("Open Canvas handles toolbar context and routes explicitly opened RTL through SmartOpen", async (t) => {
  const rtl = file("examples", "subsys_demo", "ip", "timer_ip", "timer_top.sv");
  const { handlers, opened, smartCalls } = activateCommands(t, { loaded: acceptance, projects: [acceptance, subsystem] });
  const openCanvas = handlers.get("socComposer.openCanvas");
  await openCanvas({ view: "socComposer.ipHierarchy" });
  await openCanvas(rtl);
  assert.deepEqual(opened.map((uri) => uri.fsPath), [acceptance.fsPath]);
  assert.deepEqual(smartCalls, [{ clicked: rtl.fsPath, selected: undefined, adding: false }]);
});

test("TreeView lifecycle commands edit placed instances with context and honor dialog cancellation", async (t) => {
  const renameDialog = t.mock.fn(async () => rename);
  const removeDialog = t.mock.fn(async () => remove);
  let rename;
  let remove;
  const { handlers, mutations } = activateCommands(t, {
    loaded: acceptance, showInputBox: renameDialog, showWarningMessage: removeDialog,
  });
  const ctx = { sessionId: "sess-1", revision: 3, instancePath: [] };
  const placed = { instanceName: "u_dma", instancePath: ["u_dma"], ctx };
  const nested = { instancePath: ["u_dma", "u_fifo"], ctx };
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
  await handlers.get("socComposer.addIpToCanvas")({ topModule: "dma_top", packageId: "pkg:dma", ctx });
  assert.equal(renameDialog.mock.calls[0].arguments[0].value, "u_dma");
  assert.deepEqual(removeDialog.mock.calls[0].arguments, ["Remove u_dma from the canvas?", { modal: true }, "Remove"]);
  assert.deepEqual(mutations, [
    ["project.updateInstance", { instanceName: "u_dma", newName: "u_dma0" }, ctx],
    ["project.duplicateInstance", { instanceName: "u_dma" }, ctx],
    ["project.removeInstance", { instanceName: "u_dma" }, ctx],
    ["project.instantiateIp", { moduleName: "dma_top", packageId: "pkg:dma" }, ctx],
  ]);
});

test("table, diagram, search, saveDraft, previewWrapper, and reverseImport commands route properly", async (t) => {
  const calls = [];
  const rtl = file("examples", "subsys_demo", "peri_subsys_top.sv");
  t.mock.method(CanvasPanel.prototype, "exportTable", async () => { calls.push("exportTable"); });
  t.mock.method(CanvasPanel.prototype, "importTable", async () => { calls.push("importTable"); });
  t.mock.method(CanvasPanel.prototype, "requestDiagramExport", (format) => { calls.push(format); });
  t.mock.method(CanvasPanel.prototype, "openSearch", () => { calls.push("openSearch"); });
  t.mock.method(CanvasPanel.prototype, "saveDraft", async () => { calls.push("saveDraft"); });
  t.mock.method(CanvasPanel.prototype, "showWrapperPreview", async () => { calls.push("previewWrapper"); });
  const { handlers, opened, smartCalls } = activateCommands(t, {
    showOpenDialog: async () => [rtl],
  });
  for (const action of ["exportTable", "importTable", "exportDiagramSvg", "exportDiagramPng", "searchCanvas", "saveDraft", "previewWrapper", "reverseImportTop"]) {
    await handlers.get(`socComposer.${action}`)();
  }
  assert.deepEqual(opened, [acceptance]);
  assert.deepEqual(calls, ["exportTable", "importTable", "svg", "png", "openSearch", "saveDraft", "previewWrapper"]);
  assert.deepEqual(smartCalls, [{ clicked: rtl.fsPath, selected: [rtl.fsPath], adding: false }]);
});

test("v2.4 IP-XACT, Review Pack, and Custom Bus Template commands route cleanly", async (t) => {
  const calls = [];
  const xml = file("examples", "subsys_demo", "peri_subsys_top.ipxact.xml");
  t.mock.method(CanvasPanel.prototype, "importIpxact", async (uri) => { calls.push(["importIpxact", uri?.fsPath ?? null]); });
  t.mock.method(CanvasPanel.prototype, "exportIpxact", async () => { calls.push(["exportIpxact"]); });
  t.mock.method(CanvasPanel.prototype, "exportReviewPack", async () => { calls.push(["exportReviewPack"]); });
  t.mock.method(CanvasPanel.prototype, "configureBusTemplates", async () => { calls.push(["configureBusTemplates"]); });
  const { handlers, opened } = activateCommands(t, {});
  await handlers.get("socComposer.importIpxact")(xml);
  await handlers.get("socComposer.exportIpxact")();
  await handlers.get("socComposer.exportReviewPack")();
  await handlers.get("socComposer.configureBusTemplates")();
  assert.deepEqual(opened, [acceptance]);
  assert.deepEqual(calls, [
    ["importIpxact", xml.fsPath],
    ["exportIpxact"],
    ["exportReviewPack"],
    ["configureBusTemplates"],
  ]);
});
