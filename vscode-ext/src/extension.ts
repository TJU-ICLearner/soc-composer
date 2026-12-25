import { basename, dirname, extname, relative } from "node:path";
import * as vscode from "vscode";
import { CanvasPanel, errorMessage } from "./canvasPanel";
import { APPLY_QUICK_FIX, DrcDiagnosticsManager, SocComposerCodeActionProvider, type QuickFixRequest } from "./diagnostics";
import { IpTreeProvider, OPEN_TREE_FILE, REVEAL_RTL_SOURCE, type IpTreeItem } from "./ipTreeProvider";
import { FILELIST_GLOB, isProjectUri, isRtlWrapperUri, PROJECT_GLOB, workspaceRoot } from "./projectPaths";
import type { WorkspaceScanResult } from "./types";

const EXCLUDE = "**/{.git,.venv,node_modules,out}/**";

export function activate(context: vscode.ExtensionContext): void {
  const output = vscode.window.createOutputChannel("SoC Composer");
  const tree = new IpTreeProvider();
  const diagnostics = new DrcDiagnosticsManager();
  const view = vscode.window.createTreeView("socComposer.ipHierarchy", { treeDataProvider: tree });
  const canvas = new CanvasPanel(context.extensionUri, tree, diagnostics, output, (language) => {
    view.title = language === "zh" ? "IP 与层次结构" : "IP & Hierarchy";
  });
  const selector: vscode.DocumentSelector = [
    { scheme: "file", pattern: PROJECT_GLOB },
    { scheme: "file", pattern: "**/*.{v,sv,vh,svh}" },
  ];
  const actions = vscode.languages.registerCodeActionsProvider(
    selector, new SocComposerCodeActionProvider(diagnostics), SocComposerCodeActionProvider.metadata,
  );
  context.subscriptions.push(output, tree, diagnostics, canvas, view, actions);

  const register = <Args extends unknown[]>(id: string, handler: (...args: Args) => unknown) => {
    context.subscriptions.push(vscode.commands.registerCommand(id, async (...args: Args) => {
      try {
        return await handler(...args);
      } catch (error) {
        const message = errorMessage(error);
        output.appendLine(message);
        void vscode.window.showErrorMessage(message);
      }
    }));
  };

  const refreshWorkspace = async (rescan = false) => {
    const [projects, filelists] = await Promise.all([
      vscode.workspace.findFiles(PROJECT_GLOB, EXCLUDE), vscode.workspace.findFiles(FILELIST_GLOB, EXCLUDE),
    ]);
    const discovered: WorkspaceScanResult = {
      projects: projects.filter(isProjectUri).map((uri) => uri.fsPath).sort(),
      filelists: filelists.filter((uri) => uri.scheme === "file").map((uri) => uri.fsPath).sort(),
    };
    const root = workspaceRoot() ?? "";
    tree.setWorkspace(discovered, root);
    if (rescan && root) {
      const folderRoots = vscode.workspace.workspaceFolders?.map((folder) => folder.uri.fsPath) ?? [];
      const scans = await Promise.allSettled(folderRoots.map((folderRoot) => canvas.scan(folderRoot)));
      for (const scan of scans) {
        if (scan.status === "fulfilled") {
          discovered.projects.push(...scan.value.projects.filter((path) => isProjectUri(vscode.Uri.file(path))));
          discovered.filelists.push(...scan.value.filelists);
        } else {
          output.appendLine(errorMessage(scan.reason));
        }
      }
      tree.setWorkspace(discovered, root);
    }
  };

  const selectProject = async (uri?: vscode.Uri) => {
    const source = uri ?? (vscode.window.activeTextEditor?.document.uri.scheme === "file"
      ? vscode.window.activeTextEditor.document.uri : undefined);
    const matching = isRtlWrapperUri(source) ? await canvas.projectForWrapper(source) : undefined;
    return matching ?? chooseProject(source, canvas.projectPath);
  };
  const openCanvas = async (uri?: vscode.Uri) => {
    const project = await selectProject(uri);
    if (project) {
      await canvas.open(project);
    }
    return project;
  };

  const importIp = async (filelist?: vscode.Uri) => {
    const files = filelist ? [filelist] : await vscode.window.showOpenDialog({
      title: "Import IP Filelist", canSelectMany: false, filters: { Filelist: ["f"] },
    });
    if (files?.[0] && await openCanvas()) {
      await canvas.mutate("project.addIp", { sourcePath: files[0].fsPath });
    }
  };

  register("socComposer.openCanvas", openCanvas);
  register("socComposer.importIpFilelist", importIp);
  register("socComposer.refreshTree", async () => {
    await refreshWorkspace(true);
    await canvas.refresh();
  });
  register("socComposer.addIpToCanvas", async (item?: IpTreeItem) => {
    if (item?.topModule) {
      await canvas.mutate("project.instantiateIp", { moduleName: item.topModule });
    }
  });
  register("socComposer.drillIntoInstance", async (item?: IpTreeItem) => {
    if (item?.instancePath?.length) {
      await canvas.drillToPath(item.instancePath);
    }
  });
  register("socComposer.popHierarchy", () => canvas.popHierarchy());
  register("socComposer.reverseImportTop", async () => {
    const rtl = await vscode.window.showOpenDialog({
      title: "Select the Wrapper and Its RTL Sources",
      canSelectMany: true,
      filters: { "RTL Sources and Filelists": ["v", "sv", "f"] },
    });
    if (!rtl?.[0]) {
      return;
    }
    const topModule = await vscode.window.showInputBox({
      title: "Reverse-Import Top Wrapper",
      prompt: "Enter the top module declared in the selected sources",
      value: basename(rtl[0].fsPath, extname(rtl[0].fsPath)),
      validateInput: (input) => /^[a-zA-Z_][a-zA-Z0-9_$]*$/.test(input.trim()) ? undefined : "Enter a Verilog module name.",
    });
    if (topModule) {
      const destination = await chooseProjectDestination(rtl[0]);
      if (destination) {
        await canvas.reverseImport(rtl.map((uri) => uri.fsPath), topModule.trim(), destination);
      }
    }
  });
  register("socComposer.smartConnect", async () => {
    if (await openCanvas()) {
      await canvas.mutate("project.smartConnect", {});
    }
  });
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
      const uri = await selectProject();
      if (uri) await canvas.openSpecYaml(uri);
    }
  });
  register(APPLY_QUICK_FIX, (request: QuickFixRequest) => canvas.applyQuickFix(request));
  register("socComposer.undoCanvas", () => canvas.moveHistory("undo"));
  register("socComposer.redoCanvas", () => canvas.moveHistory("redo"));
  register(OPEN_TREE_FILE, (uri: vscode.Uri) => isProjectUri(uri) ? openCanvas(uri) : importIp(uri));
  register(REVEAL_RTL_SOURCE, (path: string, line: number, wrapperLine?: number) => canvas.revealRtl(path, line, wrapperLine));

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

async function chooseProject(source?: vscode.Uri, loadedPath?: string): Promise<vscode.Uri | undefined> {
  if (source && isProjectUri(source)) {
    return source;
  }
  if (loadedPath && (!source || workspaceRoot(source) === workspaceRoot(vscode.Uri.file(loadedPath)))) {
    return vscode.Uri.file(loadedPath);
  }
  const folder = source && vscode.workspace.getWorkspaceFolder(source);
  const pattern = folder ? new vscode.RelativePattern(folder, PROJECT_GLOB) : PROJECT_GLOB;
  const projects = (await vscode.workspace.findFiles(pattern, EXCLUDE)).filter(isProjectUri);
  if (projects.length === 1) {
    return projects[0];
  }
  if (projects.length > 1 && source) {
    const nearby = projects.filter((project) => dirname(project.fsPath) === dirname(source.fsPath));
    if (nearby.length === 1) {
      return nearby[0];
    }
  }
  if (!projects.length) {
    return createProject(source);
  }
  const options: (vscode.QuickPickItem & { uri?: vscode.Uri })[] = projects.map((uri) => ({
    label: basename(uri.fsPath),
    description: relative(workspaceRoot(uri) ?? dirname(uri.fsPath), dirname(uri.fsPath)),
    uri,
  }));
  options.push({ label: "$(new-file) Create Project..." });
  const choice = await vscode.window.showQuickPick(options, { title: "Open SoC Composer Project" });
  return choice?.uri ?? (choice ? createProject(source) : undefined);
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
