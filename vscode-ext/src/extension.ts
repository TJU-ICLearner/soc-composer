import { basename, dirname, extname, relative } from "node:path";
import * as vscode from "vscode";
import { bootstrapManagedBackend } from "./backendBootstrap";
import { configuredBackend, type LaunchCommand } from "./backendResolver";
import { CanvasPanel, errorMessage } from "./canvasPanel";
import { APPLY_QUICK_FIX, DrcDiagnosticsManager, SocComposerCodeActionProvider, type QuickFixRequest } from "./diagnostics";
import { IpTreeProvider, OPEN_TREE_FILE, REVEAL_RTL_SOURCE, type IpTreeItem } from "./ipTreeProvider";
import { FILELIST_GLOB, isProjectUri, PROJECT_GLOB, workspaceRoot } from "./projectPaths";
import { BackendSetupRequiredError, registerBackendRuntime } from "./rpcClient";
import { SmartOpen } from "./smartOpen";
import type { WorkspaceScanResult } from "./types";

const EXCLUDE = "**/{.git,.venv,node_modules,out,build,sim,__pycache__}/**";

function asUri(value: unknown): vscode.Uri | undefined {
  if (value && typeof value === "object") {
    const uri = value as vscode.Uri;
    if (typeof uri.fsPath === "string" && uri.fsPath.length > 0) {
      return uri.scheme === undefined ? vscode.Uri.file(uri.fsPath) : uri;
    }
  }
}

export function activate(context: vscode.ExtensionContext): void {
  const output = vscode.window.createOutputChannel("SoC Composer");
  const tree = new IpTreeProvider();
  const diagnostics = new DrcDiagnosticsManager();
  const view = vscode.window.createTreeView("socComposer.ipHierarchy", { treeDataProvider: tree });
  const canvas = new CanvasPanel(context.extensionUri, tree, diagnostics, output, (language) => {
    view.title = language === "zh" ? "IP 与层次结构" : "IP & Hierarchy";
  });
  const smart = new SmartOpen(canvas);
  canvas.setOpenCanceller((id) => smart.cancel(id));
  const selector: vscode.DocumentSelector = [
    { scheme: "soc-composer-preview" },
    { scheme: "file", pattern: PROJECT_GLOB },
    { scheme: "file", pattern: "**/*.{v,sv,vh,svh}" },
  ];
  const actions = vscode.languages.registerCodeActionsProvider(
    selector, new SocComposerCodeActionProvider(diagnostics), SocComposerCodeActionProvider.metadata,
  );
  context.subscriptions.push(output, tree, diagnostics, canvas, smart, view, actions);

  const register = <Args extends unknown[]>(id: string, handler: (...args: Args) => unknown) => {
    context.subscriptions.push(vscode.commands.registerCommand(id, async (...args: Args) => {
      try {
        return await handler(...args);
      } catch (error) {
        if (error instanceof BackendSetupRequiredError) return;
        const message = errorMessage(error);
        output.appendLine(message);
        void vscode.window.showErrorMessage(message);
      }
    }));
  };

  const extensionPath = context.extensionUri.fsPath;
  const runtime = { globalStoragePath: context.globalStorageUri.fsPath, extVersion: context.extension.packageJSON.version as string };
  const automatic = "Setup Backend Automatically (Recommended)";
  const selectPython = "Select Python Interpreter...";
  const showOutput = "Show Output";
  let installing: Promise<string | undefined> | undefined;
  register("socComposer.setupBackend", (forceReinstall: boolean = true) => {
    installing ??= Promise.resolve(vscode.window.withProgress({
      location: vscode.ProgressLocation.Notification, title: "Setting up SoC Composer Python backend", cancellable: true,
    }, async (progress, token) => {
      progress.report({ message: "Installing and verifying backend dependencies" });
      try {
        const { pythonPath } = await bootstrapManagedBackend({ extensionPath, ...runtime, forceReinstall, output, token });
        if (forceReinstall) void vscode.window.showInformationMessage("SoC Composer Python backend is ready.");
        return pythonPath;
      } catch (error) {
        if (token.isCancellationRequested) return;
        const message = errorMessage(error);
        output.appendLine(message);
        void Promise.resolve(vscode.window.showErrorMessage(`SoC Composer backend setup failed. ${message}`, showOutput))
          .then((choice) => { if (choice === showOutput) output.show(true); });
      }
    })).finally(() => { installing = undefined; });
    return installing;
  });

  const recoverBackend = async (configuredPathBase: string): Promise<LaunchCommand | undefined> => {
    const choice = await vscode.window.showErrorMessage("SoC Composer could not find a compatible Python backend.",
      automatic, selectPython, showOutput);
    if (choice === automatic) {
      const pythonPath = await vscode.commands.executeCommand<string>("socComposer.setupBackend", false);
      if (pythonPath) return configuredBackend(pythonPath, configuredPathBase);
    } else if (choice === selectPython) {
      const files = await vscode.window.showOpenDialog({ title: "Select Python Interpreter", canSelectMany: false });
      const pythonPath = files?.[0]?.fsPath;
      if (!pythonPath) return;
      const settings = vscode.workspace.getConfiguration("socComposer", vscode.Uri.file(configuredPathBase));
      const current = settings.inspect<string>("pythonPath");
      const target = current?.workspaceFolderValue !== undefined ? vscode.ConfigurationTarget.WorkspaceFolder
        : current?.workspaceValue !== undefined ? vscode.ConfigurationTarget.Workspace : vscode.ConfigurationTarget.Global;
      await settings.update("pythonPath", pythonPath, target);
      return configuredBackend(pythonPath, configuredPathBase);
    } else if (choice === showOutput) {
      output.show(true);
    }
  };
  let recovery: Promise<LaunchCommand | undefined> | undefined;
  context.subscriptions.push(registerBackendRuntime(extensionPath, {
    ...runtime,
    recover(configuredPathBase, failed) {
      failed.forEach((failure) => output.appendLine(failure));
      recovery ??= recoverBackend(configuredPathBase).finally(() => { recovery = undefined; });
      return recovery;
    },
  }));

  let scanRevision = 0;
  const refreshWorkspace = async () => {
    const revision = ++scanRevision;
    const [projects, filelists] = await Promise.all([
      vscode.workspace.findFiles(PROJECT_GLOB, EXCLUDE), vscode.workspace.findFiles(FILELIST_GLOB, EXCLUDE),
    ]);
    const discovered: WorkspaceScanResult = {
      projects: projects.filter(isProjectUri).map((uri) => uri.fsPath).sort(),
      filelists: filelists.filter((uri) => uri.scheme === "file").map((uri) => uri.fsPath).sort(),
    };
    const root = workspaceRoot() ?? "";
    if (revision === scanRevision) tree.setWorkspace(discovered, root);
  };

  const smartOpen = (clicked?: unknown, selected?: unknown, adding = false) => {
    const uris = Array.isArray(selected) ? selected.map(asUri).filter((uri): uri is vscode.Uri => Boolean(uri)) : undefined;
    return smart.open(asUri(clicked), uris, adding);
  };
  const openCanvas = async (resource?: unknown) => {
    const uri = asUri(resource);
    if (uri && !isProjectUri(uri)) {
      await smartOpen(uri);
      return canvas.projectPath;
    }
    const active = vscode.window.activeTextEditor?.document.uri;
    const project = uri ?? (canvas.projectPath ? vscode.Uri.file(canvas.projectPath)
      : isProjectUri(active) ? active : undefined);
    if (project) {
      await canvas.open(project);
    } else if (active?.scheme === "file" && /\.(?:v|sv|vh|svh|f)$/i.test(active.fsPath)) {
      await smartOpen(active);
    } else {
      const selected = await chooseProject();
      if (selected) await canvas.open(selected);
    }
    return canvas.projectPath;
  };

  const importIp = (clicked?: unknown, selected?: unknown) => smartOpen(clicked, selected, Boolean(canvas.getAddTarget()));

  const switchProject = async () => {
    const projects = (await vscode.workspace.findFiles(PROJECT_GLOB, EXCLUDE))
      .filter(isProjectUri)
      .sort((a, b) => a.fsPath.localeCompare(b.fsPath));
    const items: (vscode.QuickPickItem & ({ uri: vscode.Uri } | { action: "browse" | "create" }))[] =
      projects.map((uri) => {
        const directory = dirname(uri.fsPath);
        const icon = uri.fsPath === canvas.projectPath ? "$(check)" : "$(circuit-board)";
        return {
          label: `${icon} ${basename(uri.fsPath)}`,
          description: relative(workspaceRoot(uri) ?? directory, directory) || ".",
          detail: uri.fsPath,
          uri,
        };
      });
    items.push(...canvas.storedDrafts().map(({ uri, name }) => ({
      label: `$(edit) ${name}`, description: "Unsaved draft", uri,
    })));
    items.push(
      { label: "$(folder) Browse for Project File...", action: "browse" },
      { label: "$(new-file) Create New Project...", action: "create" },
    );
    const choice = await vscode.window.showQuickPick(items, { title: "Switch SoC Composer Project" });
    if (!choice) return;

    let project: vscode.Uri | undefined;
    if ("uri" in choice) {
      project = choice.uri;
    } else if (choice.action === "browse") {
      const files = await vscode.window.showOpenDialog({
        title: "Browse for Project File",
        canSelectMany: false,
        filters: { "SoC Composer Projects": ["yaml", "rtlis", "ldrit"] },
      });
      project = asUri(files?.[0]);
    } else {
      project = await createProject();
    }
    if (project) {
      await canvas.open(project);
    }
  };

  register("socComposer.openCanvas", openCanvas);
  register("socComposer.openSmart", (clicked?: unknown, selected?: unknown) => smartOpen(clicked, selected));
  register("socComposer.addTargets", (clicked?: unknown, selected?: unknown) => smartOpen(clicked, selected, true));
  register("socComposer.saveDraft", () => canvas.saveDraft());
  register("socComposer.previewWrapper", () => canvas.showWrapperPreview());
  register("socComposer.importIpFilelist", importIp);
  register("socComposer.importSelectedFiles", importIp);
  register("socComposer.switchProject", switchProject);
  register("socComposer.refreshTree", async () => {
    await refreshWorkspace();
    await canvas.refresh();
  });
  register("socComposer.addIpToCanvas", async (item?: IpTreeItem) => {
    if (item?.topModule) {
      await canvas.mutate("project.instantiateIp", { moduleName: item.topModule, ...(item.packageId && { packageId: item.packageId }) },
        undefined, item.ctx);
    }
  });
  register("socComposer.renameInstance", async (item?: IpTreeItem) => {
    const instanceName = item?.instanceName;
    const ctx = item?.ctx ?? canvas.context;
    if (!instanceName || !canvas.projectPath) return;
    const input = await vscode.window.showInputBox({
      title: "Rename Instance",
      value: instanceName,
      validateInput: (value) => value.trim() ? undefined : "Enter an instance name.",
    });
    const newName = input?.trim();
    if (newName && newName !== instanceName) {
      await canvas.mutate("project.updateInstance", { instanceName, newName }, undefined, ctx);
    }
  });
  register("socComposer.duplicateInstance", async (item?: IpTreeItem) => {
    if (item?.instanceName && canvas.projectPath) {
      await canvas.mutate("project.duplicateInstance", { instanceName: item.instanceName }, undefined, item.ctx);
    }
  });
  register("socComposer.removeInstance", async (item?: IpTreeItem) => {
    const instanceName = item?.instanceName;
    const ctx = item?.ctx ?? canvas.context;
    if (!instanceName || !canvas.projectPath) return;
    const confirmation = await vscode.window.showWarningMessage(`Remove ${instanceName} from the canvas?`, { modal: true }, "Remove");
    if (confirmation === "Remove") {
      await canvas.mutate("project.removeInstance", { instanceName }, undefined, ctx);
    }
  });
  register("socComposer.drillIntoInstance", async (item?: IpTreeItem) => {
    if (item?.instancePath?.length) {
      await canvas.drillToPath(item.instancePath, item.ctx);
    }
  });
  register("socComposer.popHierarchy", () => canvas.popHierarchy());
  register("socComposer.reverseImportTop", async () => {
    const rtl = await vscode.window.showOpenDialog({
      title: "Select a Wrapper or RTL Filelist", canSelectMany: true,
      filters: { "RTL Sources and Filelists": ["v", "sv", "vh", "svh", "f"] },
    });
    if (rtl?.length) await smartOpen(rtl[0], rtl);
  });
  register("socComposer.smartConnect", async () => {
    if (await openCanvas()) {
      await canvas.mutate("project.smartConnect", {});
    }
  });
  register("socComposer.syncIpDiff", async () => {
    if (canvas.projectPath || await openCanvas()) {
      await canvas.checkIpSyncDiff();
    }
  });
  register("socComposer.exportTable", async () => {
    if (canvas.projectPath || await openCanvas()) await canvas.exportTable();
  });
  register("socComposer.importTable", async () => {
    if (canvas.projectPath || await openCanvas()) await canvas.importTable();
  });
  register("socComposer.exportDiagramSvg", () => canvas.requestDiagramExport("svg"));
  register("socComposer.exportDiagramPng", () => canvas.requestDiagramExport("png"));
  register("socComposer.importIpxact", async (resource?: unknown) => {
    const xmlUri = asUri(resource);
    if (canvas.projectPath || await openCanvas()) {
      await canvas.importIpxact(xmlUri);
    }
  });
  register("socComposer.exportIpxact", async () => {
    if (canvas.projectPath || await openCanvas()) {
      await canvas.exportIpxact();
    }
  });
  register("socComposer.exportReviewPack", async () => {
    if (canvas.projectPath || await openCanvas()) {
      await canvas.exportReviewPack();
    }
  });
  register("socComposer.configureBusTemplates", async () => {
    if (canvas.projectPath || await openCanvas()) {
      await canvas.configureBusTemplates();
    }
  });
  register("socComposer.searchCanvas", () => canvas.openSearch());
  register("socComposer.generateWrapper", async () => {
    if (await openCanvas()) {
      await canvas.generateWrapper();
    }
  });
  register("socComposer.runVerilator", async () => {
    if (await openCanvas()) {
      await canvas.runVerilator();
    }
  });
  register("socComposer.switchLanguage", () => canvas.switchLanguage());
  register("socComposer.toggleTheme", () => canvas.toggleTheme());
  register("socComposer.openSpecYaml", async () => {
    if (canvas.projectPath) {
      await canvas.openSpecYaml();
    } else {
      const uri = await chooseProject();
      if (uri) await canvas.openSpecYaml(uri);
    }
  });
  register(APPLY_QUICK_FIX, (request: QuickFixRequest) => canvas.applyQuickFix(request));
  register("socComposer.undoCanvas", () => canvas.moveHistory("undo"));
  register("socComposer.redoCanvas", () => canvas.moveHistory("redo"));
  register(OPEN_TREE_FILE, (uri: vscode.Uri) => isProjectUri(uri) ? openCanvas(uri) : smartOpen(uri));
  register(REVEAL_RTL_SOURCE, (path: string | vscode.Uri, line: number, wrapperLine?: number) => canvas.revealRtl(path, line, wrapperLine));

  let scanTimer: NodeJS.Timeout | undefined;
  const scheduleScan = () => {
    clearTimeout(scanTimer);
    scanTimer = setTimeout(() => {
      void refreshWorkspace().catch((error) => output.appendLine(errorMessage(error)));
    }, 250);
  };
  for (const pattern of [PROJECT_GLOB, FILELIST_GLOB]) {
    const watcher = vscode.workspace.createFileSystemWatcher(pattern, false, true, false);
    context.subscriptions.push(watcher, watcher.onDidCreate(scheduleScan), watcher.onDidDelete(scheduleScan));
  }
  context.subscriptions.push(
    vscode.workspace.onDidChangeWorkspaceFolders(scheduleScan),
    { dispose: () => clearTimeout(scanTimer) },
  );
  void refreshWorkspace().catch((error) => output.appendLine(errorMessage(error)));
  const active = vscode.window.activeTextEditor?.document.uri;
  if (active && isProjectUri(active)) {
    canvas.watchProject(active);
  }
}

async function chooseProject(): Promise<vscode.Uri | undefined> {
  const projects = (await vscode.workspace.findFiles(PROJECT_GLOB, EXCLUDE)).filter(isProjectUri);
  if (projects.length === 1) return projects[0];
  if (!projects.length) {
    void vscode.window.showInformationMessage("Use Open with SoC Composer to scan a folder, RTL source, or filelist.");
    return;
  }
  const options = projects.map((uri) => ({ label: basename(uri.fsPath), detail: uri.fsPath, uri }));
  const choice = await vscode.window.showQuickPick(options, { title: "Open SoC Composer Project" });
  return choice?.uri;
}

async function createProject(source?: vscode.Uri): Promise<vscode.Uri | undefined> {
  const uri = await chooseProjectDestination(source);
  if (!uri) {
    return;
  }
  const name = basename(uri.fsPath);
  const top = basename(name, extname(name)).replace(/\.(?:soc|composer|stitch)$/, "");
  const topName = /^[a-zA-Z_][a-zA-Z0-9_]*$/.test(top) ? top : "soc_top";
  const edit = new vscode.WorkspaceEdit();
  edit.createFile(uri, { contents: Buffer.from(`top: ${topName}\n`, "utf8"), overwrite: false, ignoreIfExists: false });
  if (!await vscode.workspace.applyEdit(edit)) {
    throw new Error("VS Code could not create the SoC Composer project.");
  }
  return uri;
}

async function chooseProjectDestination(source?: vscode.Uri): Promise<vscode.Uri | undefined> {
  const folder = source ? vscode.Uri.file(dirname(source.fsPath)) : vscode.workspace.workspaceFolders?.[0]?.uri;
  const uri = await vscode.window.showSaveDialog({
    title: "Create SoC Composer Project",
    defaultUri: folder && vscode.Uri.joinPath(folder, "soc_top.soc.yaml"),
    filters: { "SoC Composer YAML": ["yaml"] },
  });
  if (!uri) {
    return;
  }
  const name = basename(uri.fsPath);
  if (uri.scheme !== "file" || (name !== "soc_top.yaml" && !/\.(?:soc|composer|stitch)\.yaml$/.test(name))) {
    throw new Error("Use soc_top.yaml or a filename ending in .soc.yaml, .composer.yaml, or .stitch.yaml.");
  }
  return uri;
}
