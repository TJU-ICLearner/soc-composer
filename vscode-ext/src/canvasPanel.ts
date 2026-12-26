import { basename, dirname, extname, join, resolve } from "node:path";
import { readFile, readdir, realpath, stat } from "node:fs/promises";
import * as vscode from "vscode";
import { CanvasView } from "./canvasView";
import { DrcDiagnosticsManager, quickFixesFor, type QuickFixRequest } from "./diagnostics";
import { IpTreeProvider } from "./ipTreeProvider";
import { isMissing, isProjectUri, workspaceRoot, writeTextAtomically } from "./projectPaths";
import { RpcClient, RpcError, resolvePython } from "./rpcClient";
import type {
  CanvasState, CanvasTheme, DiagramFormat, FileKind, HierarchyContext, HierarchyNode, HostMessage, InspectHierarchyResponse,
  Language, MutationResponse, ProjectResult, RpcMethods, ThemeSetting, VerilatorResult, WidthMismatchResult, WorkspaceScanResult,
} from "./types";

interface ProjectSnapshot {
  yamlText: string;
  wrapperCode: string;
}

interface HistoryEntry extends ProjectSnapshot {
  layoutOnly: boolean;
}

interface ActiveProject {
  uri: vscode.Uri;
  rpc: RpcClient;
  backendPath: string;
  yamlText?: string;
  state?: CanvasState;
  undo: HistoryEntry[];
  redo: HistoryEntry[];
  pendingWrapperSave?: { document: vscode.TextDocument; version: number };
}

type MutationMethod =
  | "project.addIp" | "project.instantiateIp" | "project.connect"
  | "project.disconnect" | "project.smartConnect" | "project.applyQuickFix"
  | "project.setTieOff" | "project.setFloating"
  | "project.promoteToTop" | "project.renameTopPort" | "project.removeTopPort"
  | "project.updateInstance" | "project.removeInstance" | "project.duplicateInstance" | "project.renameNet"
  | "project.saveLayout" | "project.clearLayout" | "project.connectBus" | "project.toggleInvert" | "project.setConcat"
  | "project.importTable";
type CursorMessage = { type: "cursorChanged"; fileKind: FileKind; line: number };

const rpcProjectTimeout = 120_000;
const tableFilters = { CSV: ["csv"], YAML: ["yaml", "yml"], JSON: ["json"] };
const sameUri = (a: vscode.Uri, b: vscode.Uri) => a.toString() === b.toString();
const openDocument = (uri: vscode.Uri) => vscode.workspace.textDocuments.find((document) => sameUri(document.uri, uri));
const isMethodNotFound = (error: unknown): boolean =>
  (error instanceof RpcError && (error.code === -32601 || /method not found/i.test(error.message)))
  || (error instanceof Error && /method not found/i.test(error.message));

export class CanvasPanel implements vscode.Disposable {
  private readonly view: CanvasView;
  private readonly decoration = vscode.window.createTextEditorDecorationType({
    isWholeLine: true,
    backgroundColor: "rgba(34, 211, 238, 0.20)",
    borderColor: "rgba(34, 211, 238, 0.72)",
    borderStyle: "solid",
    borderWidth: "0 0 0 2px",
  });
  private readonly listeners: vscode.Disposable[];
  private readonly clients = new Map<string, RpcClient>();
  private readonly highlightTimers = new Map<vscode.TextEditor, NodeJS.Timeout>();
  private project?: ActiveProject;
  private readonly subProjects = new Map<string, ActiveProject>();
  private hierarchyPath: string[] = [];
  private activeViewMode: HierarchyContext["mode"] = "editable";
  private activeSubSpecPath?: string;
  private activeRtlPath?: string;
  private inspectedState?: CanvasState;
  private pendingOperation: Promise<unknown> = Promise.resolve();
  private textTimer?: NodeJS.Timeout;
  private cursorTimer?: NodeJS.Timeout;
  private wrapperWrite?: vscode.TextDocument;
  private readonly generatedVersions = new WeakMap<vscode.TextDocument, number>();
  private bundleBuses = true;
  private cursor?: CursorMessage;
  private lintResult?: VerilatorResult;
  private disposed = false;

  constructor(
    extensionUri: vscode.Uri,
    private readonly tree: IpTreeProvider,
    private readonly diagnostics: DrcDiagnosticsManager,
    private readonly output: vscode.OutputChannel,
    private readonly onLanguage: (language: Language) => void,
  ) {
    this.view = new CanvasView(extensionUri, (message) => this.receive(message), () => this.postSnapshot());
    this.listeners = [
      vscode.window.onDidChangeActiveTextEditor((editor) => {
        if (editor && isProjectUri(editor.document.uri) && this.projectPath !== editor.document.uri.fsPath
          && this.activeSubSpecPath !== editor.document.uri.fsPath) {
          this.watchProject(editor.document.uri);
        } else if (editor) {
          this.selectionChanged(editor);
        }
      }),
      vscode.window.onDidChangeTextEditorSelection(({ textEditor }) => this.selectionChanged(textEditor)),
      vscode.window.onDidChangeActiveColorTheme(() => {
        if (this.themeSetting === "auto") this.publishTheme();
      }),
      vscode.workspace.onDidChangeTextDocument((event) => this.documentChanged(event)),
      vscode.workspace.onDidSaveTextDocument((document) => this.documentSaved(document)),
      vscode.workspace.onDidOpenTextDocument((document) => this.updateDocumentDiagnostics(document)),
      vscode.workspace.onDidCloseTextDocument((document) => this.updateDocumentDiagnostics(document)),
      vscode.workspace.onDidChangeConfiguration((event) => {
        if (event.affectsConfiguration("socComposer.language", this.project?.uri)) {
          this.publishLanguage();
        }
        if (event.affectsConfiguration("socComposer.theme", this.project?.uri)) {
          this.publishTheme();
        }
        if (event.affectsConfiguration("socComposer.bundleBuses", this.project?.uri)) {
          this.bundleBuses = this.configuration().get<boolean>("bundleBuses", true);
          this.runInBackground(this.refresh());
        }
        if (event.affectsConfiguration("socComposer.pythonPath")) {
          this.runInBackground(this.enqueue(() => this.resetClients()));
        }
      }),
    ];
    this.bundleBuses = this.configuration().get<boolean>("bundleBuses", true);
    this.publishLanguage();
  }

  get projectPath(): string | undefined {
    return this.project?.uri.fsPath;
  }

  private get activeProject(): ActiveProject | undefined {
    if (this.activeViewMode === "readonly_rtl") return undefined;
    return this.activeSubSpecPath ? this.subProjects.get(this.activeSubSpecPath) : this.project;
  }

  private get activeState(): CanvasState | undefined {
    return this.activeProject?.state ?? this.inspectedState;
  }

  private get language(): Language {
    return this.configuration().get<Language>("language", "en");
  }

  private get themeSetting(): ThemeSetting {
    return this.configuration().get<ThemeSetting>("theme", "auto");
  }

  private get theme(): CanvasTheme {
    const setting = this.themeSetting;
    if (setting !== "auto") return setting;
    const kind = vscode.window.activeColorTheme.kind;
    return kind === vscode.ColorThemeKind.Light || kind === vscode.ColorThemeKind.HighContrastLight ? "light" : "dark";
  }

  private configuration(uri = this.project?.uri): vscode.WorkspaceConfiguration {
    return vscode.workspace.getConfiguration("socComposer", uri);
  }

  private publishLanguage(): void {
    this.tree.setLanguage(this.language);
    this.onLanguage(this.language);
    this.view.post({ type: "languageChanged", language: this.language });
  }

  private publishTheme(): void {
    this.view.post({ type: "themeChanged", theme: this.theme });
  }

  private updateDocumentDiagnostics(document: vscode.TextDocument): void {
    const state = this.activeState;
    if (state && (document.uri.fsPath === state.yamlPath || document.uri.fsPath === this.activeRtlPath)) {
      this.diagnostics.update(state);
    }
  }

  private client(root: string, uri = vscode.Uri.file(root)): RpcClient {
    const projectDirectory = isProjectUri(uri) ? dirname(uri.fsPath) : root;
    const pythonPath = this.configuration(uri).get<string>("pythonPath");
    const key = JSON.stringify([root, projectDirectory, pythonPath]);
    let rpc = this.clients.get(key);
    if (!rpc) {
      rpc = new RpcClient({
        cwd: root,
        projectDirectory,
        pythonPath,
        timeoutMs: rpcProjectTimeout,
        log: (message) => this.output.append(message),
      });
      this.clients.set(key, rpc);
      void this.probeBackend(rpc, root, projectDirectory, pythonPath);
    }
    return rpc;
  }

  private async probeBackend(rpc: RpcClient, cwd: string, projectDirectory: string, pythonPath?: string): Promise<void> {
    try {
      const launch = await resolvePython(cwd, pythonPath, process.env, projectDirectory);
      const command = [launch.executable, ...launch.args].join(" ");
      this.output.appendLine(`[SoC Composer] Backend Python: ${command}`);
      const info = await rpc.request("ping", undefined);
      const methods = Array.isArray(info.methods) ? info.methods : [];
      this.output.appendLine(
        `[SoC Composer] Backend ready: rtl_studio ${info.version} (pyslang ${info.pyslang}, verilator ${info.verilator || "unavailable"}, ${methods.length} methods)`,
      );
      if (methods.length === 0 || !methods.includes("project.clearLayout") || !methods.includes("project.saveLayout")) {
        this.output.appendLine(
          "[SoC Composer] Backend Python environment is outdated; reload window or point socComposer.pythonPath to soc-composer/.venv/bin/python",
        );
      }
    } catch (error) {
      if (!this.disposed) {
        this.output.appendLine(`[SoC Composer] Backend startup probe: ${errorMessage(error)}`);
      }
    }
  }

  scan(root: string): Promise<WorkspaceScanResult> {
    return this.client(root).request("workspace.scan", { workspaceRoot: root });
  }

  async projectForWrapper(uri: vscode.Uri): Promise<vscode.Uri | undefined> {
    const path = await realpath(uri.fsPath).catch(() => uri.fsPath);
    for (const wrapper of [this.activeRtlPath, this.project?.state?.wrapperPath]) {
      if (wrapper && path === await realpath(wrapper).catch(() => wrapper)) return this.project?.uri;
    }
    const directory = dirname(uri.fsPath);
    const stem = basename(uri.fsPath, extname(uri.fsPath));
    const names = await readdir(directory).catch((error): string[] => {
      if (isMissing(error)) return [];
      throw error;
    });
    for (const suffix of [".soc.yaml", ".composer.yaml", ".stitch.yaml"]) {
      const sibling = `${stem}${suffix}`;
      if (names.includes(sibling)) return vscode.Uri.file(join(directory, sibling));
    }
    for (const name of names.sort()) {
      const candidate = vscode.Uri.file(join(directory, name));
      if (!isProjectUri(candidate)) continue;
      try {
        const rpc = this.client(workspaceRoot(candidate) ?? directory, candidate);
        const { state } = await rpc.request("project.load", { filePath: candidate.fsPath, text: await this.readSpec(candidate) });
        if (state.wrapperPath === path) return candidate;
      } catch (error) {
        this.output.appendLine(`${name}: ${errorMessage(error)}`);
      }
    }
  }

  watchProject(uri: vscode.Uri): void {
    this.runInBackground(this.enqueue(async () => {
      if (vscode.window.activeTextEditor?.document.uri.fsPath !== uri.fsPath) {
        return;
      }
      await this.sync(uri);
      const active = vscode.window.activeTextEditor;
      if (active) {
        this.selectionChanged(active);
      }
    }));
  }

  async open(uri: vscode.Uri, preserveFocus = true): Promise<void> {
    await this.enqueue(async () => {
      if (uri.fsPath === this.activeSubSpecPath && this.activeProject) {
        await this.syncProject(this.activeProject);
      } else {
        await this.sync(uri);
      }
      await this.showActiveRtl(preserveFocus && this.hierarchyPath.length > 0);
      await this.view.open(preserveFocus);
    });
  }

  async refresh(): Promise<void> {
    await this.enqueue(async () => {
      const root = this.project;
      if (!root) return;
      await this.syncProject(root, true);
      const project = this.activeProject;
      if (!project) {
        await this.drillInto(this.hierarchyPath);
      } else if (project !== root) {
        await this.syncProject(project, true);
      }
    });
  }

  async drillToPath(instancePath: string[]): Promise<void> {
    await this.enqueue(async () => {
      if (instancePath.length) {
        await this.drillInto(instancePath);
      } else {
        await this.navigateBreadcrumb(0);
      }
      await this.view.open();
    });
  }

  async popHierarchy(): Promise<void> {
    await this.enqueue(async () => {
      if (this.hierarchyPath.length) await this.navigateBreadcrumb(this.hierarchyPath.length - 1);
    });
  }

  private async drillInto(instancePath: string[]): Promise<void> {
    const root = this.requireProject();
    const text = await this.readSpec(root.uri);
    const response = await root.rpc.request("project.inspectHierarchy", {
      filePath: root.uri.fsPath, text, instancePath, bundleBuses: this.bundleBuses,
    });
    if (await this.readSpec(root.uri) !== text) {
      throw new Error("The project changed while inspecting the hierarchy. Try again.");
    }
    await this.showHierarchy(root, instancePath, response);
  }

  private async showHierarchy(root: ActiveProject, instancePath: string[], response: InspectHierarchyResponse): Promise<void> {
    const { mode, breadcrumb } = response;
    const base = dirname(root.uri.fsPath);
    const subSpecPath = response.subSpecPath ? resolve(base, response.subSpecPath) : undefined;
    const rtlFile = response.rtlFile ? resolve(base, response.rtlFile)
      : resolve(subSpecPath ? dirname(subSpecPath) : base, response.state.wrapperPath);
    const hierarchyContext = response.state.hierarchyContext ?? {
      mode, breadcrumb, rtlFile, specPath: subSpecPath, canPromoteEditable: mode === "readonly_rtl",
    };
    let state: CanvasState = { ...response.state, hierarchyContext };
    let subProject: ActiveProject | undefined;
    let yamlText: string | undefined;
    if (mode === "editable") {
      if (!subSpecPath) throw new Error("The editable sub-canvas spec is missing.");
      const uri = vscode.Uri.file(subSpecPath);
      const backendPath = await realpath(subSpecPath);
      if (backendPath === root.backendPath) throw new Error("The sub-canvas resolves to the root spec.");
      subProject = this.subProjects.get(subSpecPath) ?? { uri, backendPath, rpc: root.rpc, undo: [], redo: [] };
      state = this.validateState(subProject, state, hierarchyContext);
      yamlText = response.yamlText ?? await readFile(backendPath, "utf8");
    } else if (state.protocolVersion !== 2) {
      throw new Error("The SoC Composer backend must support canvas protocol version 2.");
    }
    const editor = await this.showRtl(rtlFile, true, subProject, state);
    this.hierarchyPath = [...instancePath];
    this.activeViewMode = mode;
    this.activeSubSpecPath = subSpecPath;
    this.activeRtlPath = rtlFile;
    this.inspectedState = mode === "readonly_rtl" ? state : undefined;
    this.resetCanvasCursor();
    if (subProject && yamlText !== undefined) {
      if (subProject.yamlText !== yamlText) {
        subProject.undo.length = 0;
        subProject.redo.length = 0;
      }
      this.subProjects.set(subProject.uri.fsPath, subProject);
      this.publish(subProject, state, yamlText);
    } else {
      this.publishCanvas(state);
    }
    this.publishRtlCursor(editor);
  }

  private async navigateBreadcrumb(depth: number): Promise<void> {
    if (!Number.isInteger(depth)) return;
    if (depth > 0) {
      const instancePath = this.hierarchyPath.slice(0, depth);
      if (instancePath.length) await this.drillInto(instancePath);
      return;
    }
    const root = await this.syncProject(this.requireProject());
    const state = this.requireState(root);
    const editor = await this.showRtl(state.wrapperPath, true, root, state);
    this.resetHierarchy();
    this.activeRtlPath = state.wrapperPath;
    this.publishCanvas(state);
    this.publishRtlCursor(editor);
  }

  private async promoteSubProject(): Promise<void> {
    if (this.activeViewMode !== "readonly_rtl" || !this.hierarchyPath.length) return;
    const root = this.requireProject();
    const instancePath = this.hierarchyPath;
    const response = await root.rpc.request("project.promoteSubProject", {
      filePath: root.uri.fsPath, text: await this.readSpec(root.uri), instancePath, bundleBuses: this.bundleBuses,
    });
    if (response.mode !== "editable" || !response.subSpecPath) {
      throw new Error("The backend could not create an editable sub-canvas.");
    }
    await this.showHierarchy(root, instancePath, response);
    void vscode.window.showInformationMessage(`Created editable sub-canvas: ${basename(response.subSpecPath)}`);
  }

  async mutate<M extends MutationMethod>(
    method: M,
    params: Omit<RpcMethods[M]["params"], "filePath" | "text" | "bundleBuses">,
    expectedPath = this.activeProject?.uri.fsPath,
  ): Promise<void> {
    const layoutOnly = method === "project.saveLayout" || method === "project.clearLayout";
    if (this.reportReadonly(layoutOnly)) return;
    await this.enqueue(async () => {
      if (this.reportReadonly(layoutOnly)) return;
      const project = await this.syncProject(this.requireActiveProject(expectedPath));
      const previous = this.snapshot(project);
      if (layoutOnly) this.checkSpecEditable(project);
      else this.checkEditable(project, this.requireState(project));
      let result: MutationResponse | WidthMismatchResult;
      try {
        result = await project.rpc.request(method, {
          ...params, filePath: project.uri.fsPath, text: previous.yamlText, bundleBuses: this.bundleBuses,
        } as RpcMethods[M]["params"]);
      } catch (error) {
        if (layoutOnly && isMethodNotFound(error)) {
          this.output.appendLine(
            `[SoC Composer] ${method} failed with Method not found. Backend Python environment is outdated; reload window or point socComposer.pythonPath to soc-composer/.venv/bin/python`,
          );
          return;
        }
        throw error;
      }
      if (!("state" in result)) {
        const { needsWidthMapping, ...prompt } = result;
        this.view.post({ type: "widthMismatch", prompt: { ...prompt, screenX: 0, screenY: 0 } });
        return;
      }
      if (await this.applyMutation(project, previous, result, layoutOnly)) {
        project.undo.push({ ...previous, layoutOnly });
        project.redo.length = 0;
      }
      const widthMismatches = result.widthMismatches ?? [];
      if (method === "project.smartConnect" || (method === "project.connectBus" && widthMismatches.length > 0)) {
        this.view.post({
          type: "smartConnectResult", applied: result.applied ?? 0, skipped: result.skipped ?? 0, widthMismatches,
        });
        if (method === "project.smartConnect" && widthMismatches.length > 0) {
          this.output.appendLine(`Smart Connect skipped ${widthMismatches.length} connection(s) due to width mismatches.`);
        }
      }
    });
  }

  async exportTable(): Promise<void> {
    if (this.reportReadonly()) return;
    const project = this.requireActiveProject(this.activeProject?.uri.fsPath);
    const destination = await vscode.window.showSaveDialog({
      title: "Export Connection Table",
      defaultUri: vscode.Uri.file(join(dirname(project.uri.fsPath), `${this.requireState(project).topModule}-connections.csv`)),
      filters: tableFilters,
    });
    if (!destination) return;
    const suffix = extname(destination.fsPath).slice(1).toLowerCase();
    const format = suffix === "yml" ? "yaml" : suffix;
    if (destination.scheme !== "file" || (format !== "csv" && format !== "yaml" && format !== "json")) {
      throw new Error("Choose a local .csv, .yaml, or .json file for the connection table.");
    }
    const { outputPath } = await this.enqueue(async () => {
      const active = await this.syncProject(this.requireActiveProject(project.uri.fsPath));
      return active.rpc.request("project.exportTable", {
        filePath: active.uri.fsPath, text: this.snapshot(active).yamlText, outputPath: destination.fsPath, format,
      });
    });
    void vscode.window.showInformationMessage(`Exported connection table to ${basename(outputPath)}.`);
  }

  async importTable(): Promise<void> {
    if (this.reportReadonly()) return;
    const project = this.requireActiveProject(this.activeProject?.uri.fsPath);
    const files = await vscode.window.showOpenDialog({
      title: "Import Connection Table",
      canSelectMany: false,
      defaultUri: vscode.Uri.file(dirname(project.uri.fsPath)),
      filters: tableFilters,
    });
    const table = files?.[0];
    if (!table) return;
    if (table.scheme !== "file") throw new Error("Choose a local connection table file.");
    await this.mutate("project.importTable", { tablePath: table.fsPath }, project.uri.fsPath);
  }

  requestDiagramExport(format: DiagramFormat): void {
    this.view.post({ type: "requestExportDiagram", format });
  }

  openSearch(): void {
    this.view.post({ type: "openSearch" });
  }

  private async exportDiagram({ format, content, suggestedName }: Extract<HostMessage, { type: "exportDiagram" }>): Promise<void> {
    if (format !== "svg" && format !== "png") return;
    const project = this.requireProject();
    const name = basename(suggestedName?.replace(/\\/g, "/") ?? "") || this.activeState?.topModule || "schematic";
    const filename = name.toLowerCase().endsWith(`.${format}`) ? name : `${name}.${format}`;
    const title = format.toUpperCase();
    const destination = await vscode.window.showSaveDialog({
      title: `Export Schematic as ${title}`,
      defaultUri: vscode.Uri.file(join(dirname(this.activeProject?.uri.fsPath ?? project.uri.fsPath), filename)),
      filters: { [title]: [format] },
    });
    if (!destination) return;
    const bytes = format === "svg" ? Buffer.from(content, "utf8")
      : Buffer.from(content.replace(/^data:image\/png;base64,/i, ""), "base64");
    await vscode.workspace.fs.writeFile(destination, bytes);
  }

  async reverseImport(sources: string[], topModule: string, destination: vscode.Uri): Promise<void> {
    await this.enqueue(async () => {
      const exists = await vscode.workspace.fs.stat(destination).then(() => true, (error) => {
        if (error instanceof vscode.FileSystemError && error.code === "FileNotFound") {
          return false;
        }
        throw error;
      });
      if (exists) {
        throw new Error("Choose a new filename for the reverse-imported project.");
      }
      const rpc = this.client(workspaceRoot(destination) ?? dirname(destination.fsPath), destination);
      const result = await rpc.request("project.reverseImport", {
        sources, topModule, outputYamlPath: destination.fsPath, bundleBuses: this.bundleBuses,
      });
      this.output.appendLine(JSON.stringify(result.report, null, 2));
    });
    await this.open(destination);
  }

  async applyQuickFix(request: QuickFixRequest): Promise<void> {
    if (request.fix.action === "locate") {
      const path = request.projectPath || this.requireProject().uri.fsPath;
      await this.open(vscode.Uri.file(path), false);
      const line = request.finding.verilogLine || this.findHighlightLine(request.finding.endpoint);
      if (line) this.setCursor("verilog", line);
      return;
    }
    if (this.reportReadonly()) return;
    let reason: string | undefined;
    if (request.fix.action === "waive") {
      reason = await vscode.window.showInputBox({
        title: "Add DRC Waiver",
        prompt: "Enter the reason for waiving this finding",
        validateInput: (input) => input.trim() ? undefined : "A waiver reason is required.",
      });
      if (!reason?.trim()) {
        return;
      }
    }
    await this.mutate("project.applyQuickFix", {
      action: request.fix.action,
      endpoint: request.fix.endpoint ?? request.finding.endpoint,
      ruleId: request.fix.ruleId ?? request.finding.ruleId,
      reason: reason?.trim(),
    }, request.projectPath);
  }

  async switchLanguage(language: Language = this.language === "en" ? "zh" : "en"): Promise<void> {
    await this.updateSetting("language", language);
  }

  async toggleTheme(theme: CanvasTheme = this.theme === "light" ? "dark" : "light"): Promise<void> {
    await this.updateSetting("theme", theme);
    this.publishTheme();
  }

  private async updateSetting<T>(key: string, value: T): Promise<void> {
    const configuration = this.configuration();
    const current = configuration.inspect<T>(key);
    const target = current?.workspaceFolderValue !== undefined ? vscode.ConfigurationTarget.WorkspaceFolder
      : current?.workspaceValue !== undefined ? vscode.ConfigurationTarget.Workspace
        : vscode.ConfigurationTarget.Global;
    await configuration.update(key, value, target);
  }

  async openSpecYaml(uri = this.activeProject?.uri): Promise<void> {
    if (uri) {
      await vscode.window.showTextDocument(uri, { viewColumn: vscode.ViewColumn.One, preview: false });
    }
  }

  async generateWrapper(): Promise<void> {
    const projectPath = this.activeProject?.uri.fsPath;
    await this.enqueue(async () => {
      if (this.reportReadonly()) return;
      const project = await this.syncProject(this.requireActiveProject(projectPath));
      const outputPath = await this.generate(project);
      void vscode.window.showInformationMessage(`Generated ${basename(outputPath)}.`);
    });
  }

  async runVerilator(): Promise<void> {
    const projectPath = this.activeProject?.uri.fsPath;
    await this.enqueue(async () => {
      if (this.reportReadonly()) return;
      try {
        const project = await this.syncProject(this.requireActiveProject(projectPath));
        const result = await project.rpc.request("project.runVerilator", {
          filePath: project.uri.fsPath, text: project.yamlText,
        }, 150_000);
        this.output.appendLine([result.message, result.stderr].filter(Boolean).join("\n"));
        this.lintResult = { type: "verilatorResult", passed: result.passed, walltimeMs: result.walltimeMs, message: result.message };
      } catch (error) {
        this.lintResult = { type: "verilatorResult", passed: false, message: errorMessage(error) };
      }
      this.view.post(this.lintResult);
      if (this.lintResult.passed) {
        void vscode.window.showInformationMessage(this.lintResult.message);
      } else {
        void vscode.window.showWarningMessage(this.lintResult.message, "Show SoC Composer Output").then((choice) => {
          if (choice) {
            this.output.show(true);
          }
        });
      }
    });
  }

  async moveHistory(from: "undo" | "redo"): Promise<void> {
    const projectPath = this.activeProject?.uri.fsPath;
    await this.enqueue(async () => {
      if (!this.project || this.reportReadonly()) return;
      const project = await this.syncProject(this.requireActiveProject(projectPath));
      const target = project[from].at(-1);
      if (!target) return;
      const previous = this.snapshot(project);
      if (target.layoutOnly) this.checkSpecEditable(project);
      else this.checkEditable(project, this.requireState(project));
      const { state } = await project.rpc.request("project.updateText", {
        filePath: project.uri.fsPath, text: target.yamlText, bundleBuses: this.bundleBuses,
      });
      await this.applyMutation(project, previous, {
        state: { ...state, wrapperCode: target.wrapperCode }, yamlText: target.yamlText,
      }, target.layoutOnly);
      project[from].pop();
      project[from === "undo" ? "redo" : "undo"].push({ ...previous, layoutOnly: target.layoutOnly });
    });
  }

  async revealRtl(path: string, line: number, wrapperLine?: number): Promise<void> {
    await this.reveal(vscode.Uri.file(path), line);
    if (!this.hierarchyPath.length && wrapperLine && wrapperLine > 0) {
      clearTimeout(this.cursorTimer);
      this.setCursor("verilog", wrapperLine);
    }
  }

  private enqueue<T>(operation: () => T | Promise<T>): Promise<T> {
    const result = this.pendingOperation.then(() => {
      if (this.disposed) {
        throw new Error("SoC Composer was disposed.");
      }
      return operation();
    });
    this.pendingOperation = result.catch(() => undefined);
    return result;
  }

  private runInBackground(operation: Promise<unknown>): void {
    void operation.catch((error) => {
      if (!this.disposed) {
        this.output.appendLine(errorMessage(error));
      }
    });
  }

  private requireProject(): ActiveProject {
    if (!this.project) {
      throw new Error("Open the SoC Composer project for this action.");
    }
    return this.project;
  }

  private requireActiveProject(expectedPath?: string): ActiveProject {
    const project = this.activeProject;
    if (!project || project.uri.fsPath !== expectedPath) {
      throw new Error("Open the matching SoC Composer canvas for this action.");
    }
    return project;
  }

  private reportReadonly(silent = false): boolean {
    if (this.activeViewMode === "editable") return false;
    if (!silent) {
      void vscode.window.showInformationMessage("This RTL canvas is read-only. Create an editable sub-canvas to make changes.");
    }
    return true;
  }

  private async resetClients(): Promise<void> {
    for (const rpc of this.clients.values()) {
      rpc.dispose();
    }
    this.clients.clear();
    if (this.project) {
      const uri = this.project.uri;
      const instancePath = this.hierarchyPath;
      this.project = undefined;
      await this.sync(uri);
      if (instancePath.length) await this.drillInto(instancePath);
    }
  }

  private readSpec(uri: vscode.Uri): Promise<string> {
    const document = openDocument(uri);
    return document?.isDirty ? Promise.resolve(document.getText()) : readFile(uri.fsPath, "utf8");
  }

  private async sync(uri: vscode.Uri): Promise<ActiveProject> {
    const changedProject = !this.project || !sameUri(this.project.uri, uri);
    if (changedProject) {
      clearTimeout(this.textTimer);
      this.project = {
        uri,
        rpc: this.client(workspaceRoot(uri) ?? dirname(uri.fsPath), uri),
        backendPath: await realpath(uri.fsPath),
        undo: [], redo: [],
      };
      this.subProjects.clear();
      this.resetHierarchy();
      this.diagnostics.clear();
      this.tree.setProject();
      this.publishLanguage();
    }
    return this.syncProject(this.requireProject());
  }

  private async syncProject(project: ActiveProject, force = false): Promise<ActiveProject> {
    const { uri } = project;
    const text = await this.readSpec(uri);
    if (!force && project.state && project.yamlText === text) return project;
    try {
      const result = await project.rpc.request(
        project.state ? "project.updateText" : "project.load", { filePath: uri.fsPath, text, bundleBuses: this.bundleBuses },
      );
      const state = this.validateState(project, result.state);
      if (await this.readSpec(uri) !== text) {
        throw new Error("The project changed during synchronization.");
      }
      if (project.yamlText !== text) {
        project.undo.length = 0;
        project.redo.length = 0;
      }
      this.publish(project, state, text);
    } catch (error) {
      if (openDocument(uri) && error instanceof RpcError) {
        const line = /^Line (\d+):/i.exec(error.message);
        this.diagnostics.showTextError(uri, error.message, line ? Number(line[1]) : 1);
      }
      if (project === this.activeProject && !project.state) {
        this.postState();
      }
      throw error;
    }
    return project;
  }

  private validateState(project: ActiveProject, state: CanvasState,
    hierarchyContext = project === this.project ? state?.hierarchyContext : project.state?.hierarchyContext): CanvasState {
    if (state?.protocolVersion !== 2) {
      throw new Error("The SoC Composer backend must support canvas protocol version 2.");
    }
    const path = project.uri.fsPath;
    if (resolve(state.yamlPath) !== project.backendPath) {
      throw new Error("The SoC Composer backend returned state for a different project.");
    }
    return { ...state, hierarchyContext, yamlPath: path, wrapperPath: resolve(dirname(path), state.wrapperPath) };
  }

  private resetCanvasCursor(): void {
    clearTimeout(this.cursorTimer);
    this.cursor = undefined;
    this.lintResult = undefined;
  }

  private resetHierarchy(): void {
    this.hierarchyPath = [];
    this.activeViewMode = "editable";
    this.activeSubSpecPath = undefined;
    this.activeRtlPath = undefined;
    this.inspectedState = undefined;
    this.resetCanvasCursor();
  }

  private publish(project: ActiveProject, state: CanvasState, yamlText: string): void {
    const previousWrapperPath = project.state?.wrapperPath;
    project.state = state;
    project.yamlText = yamlText;
    if (project.pendingWrapperSave && project.pendingWrapperSave.document.uri.fsPath !== state.wrapperPath) {
      project.pendingWrapperSave = undefined;
    }
    if (project === this.project) {
      this.tree.setProject(state.ipTree, state.yamlPath, state.designHierarchy);
    }
    if (project === this.activeProject) {
      if (project === this.project || this.activeRtlPath === previousWrapperPath) {
        this.activeRtlPath = state.wrapperPath;
      }
      this.publishCanvas(state);
    }
  }

  private publishCanvas(state: CanvasState): void {
    this.diagnostics.update(state);
    const topModule = this.project?.state?.topModule;
    const title = [topModule, ...this.hierarchyPath].filter(Boolean).join(" › ");
    this.view.setTitle(title ? `SoC Composer — ${title}` : "SoC Composer");
    this.postState();
  }

  private postState(): void {
    if (!this.project) {
      return;
    }
    const state: CanvasState = this.activeState ?? {
      protocolVersion: 2, topModule: "", language: "", yamlPath: this.project.uri.fsPath,
      wrapperPath: "", wrapperCode: "",
      stats: { ips: 0, modules: 0, connections: 0, topPorts: 0, drcErrors: 0, drcWarnings: 0 },
      ipTree: [], nodes: [], edges: [], drcFindings: [], lineIndex: { yaml: {}, verilog: {} },
    };
    this.view.post({ type: "state", state, language: this.language, bundleBuses: this.bundleBuses, theme: this.theme });
  }

  private postSnapshot(): void {
    this.postState();
    if (this.cursor) {
      this.view.post(this.cursor);
    }
    if (this.lintResult) {
      this.view.post(this.lintResult);
    }
  }

  private async applyMutation(
    project: ActiveProject,
    previous: ProjectSnapshot,
    result: ProjectResult,
    layoutOnly = false,
  ): Promise<boolean> {
    const state = this.validateState(project, result.state);
    if (layoutOnly) {
      state.wrapperCode = previous.wrapperCode;
      state.wrapperPath = this.requireState(project).wrapperPath;
    }
    const yamlText = await this.persistSpec(project, previous.yamlText, result.yamlText);
    const changed = yamlText !== previous.yamlText || state.wrapperCode !== previous.wrapperCode;
    try {
      if (!layoutOnly && changed) {
        await this.writeWrapper(project, state);
      }
    } catch (error) {
      if (yamlText !== previous.yamlText) {
        try {
          await writeTextAtomically(project.backendPath, previous.yamlText, yamlText);
        } catch (rollbackError) {
          throw new Error(`${errorMessage(error)} Could not restore the spec: ${errorMessage(rollbackError)}`);
        }
      }
      throw error;
    }
    this.publish(project, state, yamlText);
    return changed;
  }

  private requireState(project: ActiveProject): CanvasState {
    if (!project.state) throw new Error("Load the SoC Composer project first.");
    return project.state;
  }

  private snapshot(project: ActiveProject): ProjectSnapshot {
    const state = this.requireState(project);
    if (project.yamlText === undefined) throw new Error("Load the SoC Composer project first.");
    return { yamlText: project.yamlText, wrapperCode: state.wrapperCode };
  }

  private checkEditable(project: ActiveProject, state: CanvasState): void {
    this.checkSpecEditable(project);
    if (project.pendingWrapperSave || openDocument(vscode.Uri.file(state.wrapperPath))?.isDirty) {
      throw new Error("Save a valid RTL wrapper before editing the canvas.");
    }
  }

  private checkSpecEditable(project: ActiveProject): void {
    if (openDocument(project.uri)?.isDirty) {
      throw new Error("Save the spec YAML before editing the canvas.");
    }
  }

  private async persistSpec(project: ActiveProject, previous: string, revised: string): Promise<string> {
    if (openDocument(project.uri)?.isDirty) {
      throw new Error("Save the spec YAML before updating it from the workbench.");
    }
    const text = previous.includes("\r\n") ? revised.replace(/\r?\n/g, "\r\n") : revised;
    if (text !== previous) {
      await writeTextAtomically(project.backendPath, text, previous);
    } else if (await readFile(project.backendPath, "utf8") !== previous) {
      throw new Error("The spec YAML changed on disk. Retry the workbench action.");
    }
    return text;
  }

  private checkWrapperTarget(project: ActiveProject, state: CanvasState): void {
    const base = dirname(state.yamlPath);
    const matches = (path: string) => Boolean(path) && resolve(base, path) === state.wrapperPath;
    const includesTarget = (nodes: HierarchyNode[]): boolean =>
      nodes.some((node) => matches(node.sourceFile) || includesTarget(node.children));
    if (state.wrapperPath === project.backendPath || state.nodes.some((node) => matches(node.sourceFile))
      || state.ipTree.some((ip) => matches(ip.sourcePath) || includesTarget(ip.hierarchy))
      || state.designHierarchy?.instances.some((instance) => matches(instance.sourceFile) || includesTarget(instance.children))) {
      throw new Error("Wrapper output would overwrite a project input. Choose a separate output path.");
    }
  }

  private async ensureWrapper(project: ActiveProject, state: CanvasState): Promise<void> {
    try {
      await stat(state.wrapperPath);
    } catch (error) {
      if (!isMissing(error)) throw error;
      this.checkWrapperTarget(project, state);
      await writeTextAtomically(state.wrapperPath, state.wrapperCode).catch((writeError) => {
        if (writeError.code !== "EEXIST") throw writeError;
      });
    }
  }

  private async showActiveRtl(preserveFocus: boolean): Promise<void> {
    const path = this.activeRtlPath;
    if (!path) return;
    const editor = await this.showRtl(path, preserveFocus, this.activeProject, this.activeState);
    this.publishRtlCursor(editor);
  }

  private async showRtl(path: string, preserveFocus: boolean, project?: ActiveProject, state?: CanvasState): Promise<vscode.TextEditor> {
    if (project && state?.wrapperPath === path) await this.ensureWrapper(project, state);
    return vscode.window.showTextDocument(vscode.Uri.file(path), {
      viewColumn: vscode.ViewColumn.One, preview: false, preserveFocus,
    });
  }

  private publishRtlCursor(editor: vscode.TextEditor): void {
    clearTimeout(this.cursorTimer);
    this.setCursor("verilog", editor.selection.active.line + 1);
  }

  private async writeWrapper(project: ActiveProject, state: CanvasState): Promise<void> {
    this.checkEditable(project, state);
    this.checkWrapperTarget(project, state);
    await this.ensureWrapper(project, state);
    const document = await vscode.workspace.openTextDocument(vscode.Uri.file(state.wrapperPath));
    this.checkEditable(project, state);
    const original = document.getText();
    const eol = document.eol === vscode.EndOfLine.CRLF ? "\r\n" : "\n";
    const text = state.wrapperCode.replace(/\r?\n/g, eol);
    if (text === original) return;

    this.wrapperWrite = document;
    try {
      await this.replaceText(document, original, text);
      if (!await document.save()) {
        throw new Error("VS Code could not save the generated RTL wrapper.");
      }
      if (!document.isDirty) this.generatedVersions.set(document, document.version);
    } catch (error) {
      if (document.isDirty && document.getText() === text) {
        await this.replaceText(document, text, original);
      }
      throw error;
    } finally {
      this.wrapperWrite = undefined;
    }
  }

  private async replaceText(document: vscode.TextDocument, original: string, text: string): Promise<void> {
    const edit = new vscode.WorkspaceEdit();
    edit.replace(document.uri, new vscode.Range(document.positionAt(0), document.positionAt(original.length)), text);
    if (!await vscode.workspace.applyEdit(edit) || document.getText() !== text) {
      throw new Error("VS Code could not update the generated RTL wrapper.");
    }
  }

  private async generate(project: ActiveProject): Promise<string> {
    this.checkEditable(project, this.requireState(project));
    const { outputPath } = await project.rpc.request("project.generateWrapper", {
      filePath: project.uri.fsPath, text: project.yamlText,
    });
    return outputPath;
  }

  private documentChanged(event: vscode.TextDocumentChangeEvent): void {
    const { document } = event;
    const project = [this.activeProject, this.project].find((candidate) => candidate && sameUri(document.uri, candidate.uri));
    if (!project || !event.contentChanges.length) return;
    clearTimeout(this.textTimer);
    this.textTimer = setTimeout(() => {
      this.runInBackground(this.enqueue(async () => {
        if (this.isCurrentProject(project) && !document.isClosed) {
          await this.syncProject(project);
        }
      }));
    }, 250);
  }

  private documentSaved(document: vscode.TextDocument): void {
    if (this.activeViewMode === "readonly_rtl" && document.uri.fsPath === this.activeRtlPath) return;
    const project = [this.activeProject, this.project].find((candidate) => candidate
      && (sameUri(document.uri, candidate.uri) || document.uri.fsPath === candidate.state?.wrapperPath));
    if (!project) return;
    const savedVersion = document.version;
    if (document.uri.fsPath === project.state?.wrapperPath) {
      if (this.wrapperWrite === document || this.generatedVersions.get(document) === savedVersion) return;
      const save = { document, version: savedVersion };
      project.pendingWrapperSave = save;
      this.runInBackground(this.enqueue(() => this.syncFromWrapper(project, save)));
      return;
    }
    if (!sameUri(document.uri, project.uri)) return;
    this.runInBackground(this.enqueue(async () => {
      if (this.isCurrentProject(project) && document.version === savedVersion) {
        await this.syncProject(project);
        if (this.configuration().get("autoGenerateWrapper", true)) {
          await this.writeWrapper(project, this.requireState(project));
        }
        if (this.activeProject === project && this.configuration().get("autoVerilatorOnSave", false)) {
          this.runInBackground(this.runVerilator());
        }
      }
    }));
  }

  private isCurrentProject(project: ActiveProject): boolean {
    return project === this.project || project === this.subProjects.get(project.uri.fsPath);
  }

  private async syncFromWrapper(project: ActiveProject, save: NonNullable<ActiveProject["pendingWrapperSave"]>): Promise<void> {
    const { document, version } = save;
    const current = () => this.isCurrentProject(project) && project.pendingWrapperSave === save
      && project.state?.wrapperPath === document.uri.fsPath && document.version === version;
    if (!current()) return;
    try {
      const text = await readFile(project.backendPath, "utf8");
      if (!current()) return;
      const wrapperText = document.getText();
      const result = await project.rpc.request("project.syncFromWrapper", {
        filePath: project.uri.fsPath, wrapperText, text, bundleBuses: this.bundleBuses,
      });
      if (!current()) return;
      project.pendingWrapperSave = undefined;
      try {
        // The backend returns line numbers for the generated wrapper.
        await this.applyMutation(project, { yamlText: text, wrapperCode: wrapperText }, result);
      } catch (error) {
        project.pendingWrapperSave ??= save;
        throw error;
      }
      project.undo.length = 0;
      project.redo.length = 0;
      if (this.activeProject === project && this.configuration().get("autoVerilatorOnSave", false)) {
        this.runInBackground(this.runVerilator());
      }
    } catch (error) {
      if (!current()) return;
      this.output.appendLine(`Could not sync ${basename(document.uri.fsPath)} to the canvas. ${errorMessage(error)}`);
      vscode.window.setStatusBarMessage("Check the SoC Composer output, then fix and save the wrapper again.", 8000);
    }
  }

  private selectionChanged(editor: vscode.TextEditor): void {
    const path = editor.document.uri.fsPath;
    const kind = path === this.activeProject?.uri.fsPath ? "yaml" : path === this.activeRtlPath ? "verilog" : undefined;
    if (!kind) {
      return;
    }
    clearTimeout(this.cursorTimer);
    const line = editor.selection.active.line + 1;
    this.cursorTimer = setTimeout(() => {
      if ((kind === "yaml" ? this.activeProject?.uri.fsPath : this.activeRtlPath) === path) {
        this.setCursor(kind, line);
      }
    }, 40);
  }

  private setCursor(fileKind: FileKind, line: number): void {
    this.cursor = { type: "cursorChanged", fileKind, line };
    this.view.post(this.cursor);
  }

  private async reveal(uri: vscode.Uri, line: number, preserveFocus = false): Promise<void> {
    if (!Number.isInteger(line) || line < 1) {
      return;
    }
    const project = [this.activeProject, this.project].find((candidate) => candidate?.state?.wrapperPath === uri.fsPath);
    if (project?.state) {
      await this.ensureWrapper(project, project.state);
    }
    const document = await vscode.workspace.openTextDocument(uri);
    const row = document.lineAt(Math.min(line - 1, document.lineCount - 1));
    const position = row.range.start;
    const selection = new vscode.Selection(position, position);
    const editor = await vscode.window.showTextDocument(document, {
      viewColumn: vscode.ViewColumn.One, selection, preview: false, preserveFocus,
    });
    editor.revealRange(row.range, vscode.TextEditorRevealType.InCenter);
    clearTimeout(this.highlightTimers.get(editor));
    editor.setDecorations(this.decoration, [row.range]);
    this.highlightTimers.set(editor, setTimeout(() => {
      editor.setDecorations(this.decoration, []);
      this.highlightTimers.delete(editor);
    }, 900));
    this.selectionChanged(editor);
  }

  private findHighlightLine(endpoint: string): number | undefined {
    const state = this.activeState;
    const edge = state?.edges.find((candidate) => candidate.sourceEndpoint === endpoint || candidate.targetEndpoint === endpoint);
    const pin = state?.nodes.flatMap((node) => node.busGroups.flatMap((group) => group.pins)).find((item) => item.endpoint === endpoint);
    return edge?.verilogLine || pin?.verilogLine || undefined;
  }

  private receive(message: HostMessage): void {
    void this.handleMessage(message).catch((error) => {
      this.output.appendLine(errorMessage(error));
      void vscode.window.showErrorMessage(errorMessage(error));
    });
  }

  private async handleMessage(message: HostMessage): Promise<void> {
    const state = this.activeState;
    const specPath = this.activeProject?.uri.fsPath;
    switch (message?.type) {
      case "ready":
        this.postSnapshot();
        break;
      case "revealSource": {
        if (!state) {
          return;
        }
        const path = message.file === "yaml" ? specPath
          : message.file === "rtl" && message.path ? message.path : this.activeRtlPath;
        if (path) {
          const base = dirname(state.yamlPath || this.requireProject().uri.fsPath);
          await this.reveal(vscode.Uri.file(resolve(base, path)), message.line, this.hierarchyPath.length > 0);
        }
        break;
      }
      case "drillDown":
        await this.enqueue(() => this.drillInto([...this.hierarchyPath, message.instance]));
        break;
      case "navigateBreadcrumb":
        await this.enqueue(() => this.navigateBreadcrumb(message.depth));
        break;
      case "promoteSubProject":
        await this.enqueue(() => this.promoteSubProject());
        break;
      case "connect": {
        const { type, ...params } = message;
        await this.mutate("project.connect", params, specPath);
        break;
      }
      case "disconnect": {
        const { type, ...params } = message;
        await this.mutate("project.disconnect", params, specPath);
        break;
      }
      case "setTieOff":
        if (this.activeViewMode === "readonly_rtl") return;
        await this.mutate("project.setTieOff", { endpoint: message.endpoint, value: message.value }, specPath);
        break;
      case "setFloating":
        if (this.activeViewMode === "readonly_rtl") return;
        await this.mutate("project.setFloating", { endpoint: message.endpoint, floating: message.floating }, specPath);
        break;
      case "smartConnect":
        await this.mutate("project.smartConnect", {}, specPath);
        break;
      case "promoteToTop":
      case "renameTopPort":
      case "removeTopPort":
      case "updateInstance":
      case "removeInstance":
      case "duplicateInstance":
      case "renameNet":
      case "saveLayout":
      case "clearLayout":
      case "connectBus":
      case "toggleInvert":
      case "setConcat": {
        const { type, ...params } = message;
        await this.mutate(`project.${type}`, params, specPath);
        break;
      }
      case "undo":
      case "redo":
        await this.moveHistory(message.type);
        break;
      case "exportDiagram":
        await this.exportDiagram(message);
        break;
      case "toggleTheme":
        if (message.theme === "light" || message.theme === "dark") {
          await this.toggleTheme(message.theme);
        }
        break;
      case "openYaml":
        await this.openSpecYaml();
        break;
      case "toggleBundle":
        this.bundleBuses = message.bundleBuses;
        await this.refresh();
        break;
      case "runVerilator":
        await this.runVerilator();
        break;
      case "applyQuickFix": {
        if (this.reportReadonly()) break;
        const finding = state?.drcFindings.find((item) => item.endpoint === message.endpoint
          && (!message.ruleId || item.ruleId === message.ruleId));
        const fix = finding && quickFixesFor(finding).find((item) => item.action === message.action);
        if (specPath && finding && fix) {
          await this.applyQuickFix({ projectPath: specPath, finding, fix });
        }
        break;
      }
      case "toggleLanguage":
        if (message.language === "en" || message.language === "zh") {
          await this.switchLanguage(message.language);
        }
        break;
    }
  }

  dispose(): void {
    this.disposed = true;
    clearTimeout(this.textTimer);
    clearTimeout(this.cursorTimer);
    for (const timer of this.highlightTimers.values()) {
      clearTimeout(timer);
    }
    for (const listener of this.listeners) {
      listener.dispose();
    }
    for (const rpc of this.clients.values()) {
      rpc.dispose();
    }
    this.view.dispose();
    this.decoration.dispose();
  }
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
