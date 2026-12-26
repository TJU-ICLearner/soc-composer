import { randomUUID } from "node:crypto";
import { basename, dirname, extname, isAbsolute, join, resolve } from "node:path";
import { lstat, readFile, realpath, stat } from "node:fs/promises";
import * as vscode from "vscode";
import { CanvasView } from "./canvasView";
import { DrcDiagnosticsManager, quickFixesFor, type QuickFixRequest } from "./diagnostics";
import { IpTreeProvider } from "./ipTreeProvider";
import { isMissing, isProjectUri, workspaceRoot, writeTextAtomically } from "./projectPaths";
import { RpcClient, RpcError } from "./rpcClient";
import {
  assertManagedOutput, PREVIEW_SCHEME, PreviewStore, readOutput, rejectExisting, sameContext, saveDraftAs,
  type ManagedOutput,
} from "./sessionStore";
import type { LaunchCommand } from "./backendResolver";
import type { AddTarget } from "./smartOpen";
import type {
  BusProtocolTemplate, CanvasState, CanvasTheme, DiagramFormat, FileKind, HierarchyContext, HierarchyNode,
  HostMessage, InspectHierarchyResponse, Choice, Doc, Issue, Language, MutationResponse, NamingConvention, Plan,
  ProjectResult, RequestContext, RpcMethods, ScanProgress, Scope, SessionContext, SessionMode, SmartSession, Snapshot,
  ThemeSetting, VerilatorResult, WidthMismatchResult, WorkspaceScanResult,
} from "./types";

interface ProjectSnapshot {
  yamlText: string;
  wrapperCode: string;
  originalWrapperText?: string;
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
  id: string;
  mode: SessionMode;
  lossless: boolean;
  originalRtl?: string;
  originalWrapperText?: string;
  revision: number;
  fingerprint?: string;
  inputPaths?: string[];
  previewUri?: vscode.Uri;
  yamlPreview?: vscode.Uri;
  managed?: ManagedOutput;
  pendingWrapperSave?: { path: string; text: string };
  wrapperSyncStatus?: "pending" | "conflict" | "failed";
  overlay?: CanvasState;
  hasOverlayError?: boolean;
  children?: Map<string, ActiveProject>;

}

type MutationMethod =
  | "project.addIp" | "project.instantiateIp" | "project.connect" | "project.connectInterface"
  | "project.disconnect" | "project.smartConnect" | "project.applyQuickFix"
  | "project.setTieOff" | "project.setFloating"
  | "project.promoteToTop" | "project.renameTopPort" | "project.removeTopPort"
  | "project.updateInstance" | "project.removeInstance" | "project.duplicateInstance" | "project.renameNet"
  | "project.saveLayout" | "project.clearLayout" | "project.saveRegions"
  | "project.connectBus" | "project.toggleInvert" | "project.setConcat"
  | "project.applySyncDiff" | "project.importTable"
  | "project.importIpxact" | "project.saveTeamConventions";
type CursorMessage = { type: "cursorChanged"; fileKind: FileKind; line: number };

const historyLimit = 100;
const blocked = (state: CanvasState) => (state.stats?.drcErrors ?? 0) > 0
  || state.drcFindings.some((finding) => finding.severity === "ERROR" && !finding.waived)
  || state.issues?.some((issue) => issue.severity === "error");

function issueFor(error: unknown): Issue[] {
  if (error instanceof RpcError && error.data && typeof error.data === "object" && "issues" in error.data
    && Array.isArray(error.data.issues) && error.data.issues.length) return error.data.issues as Issue[];
  return [{ code: error instanceof RpcError ? String(error.code) : "HOST_ERROR", severity: "error", message: errorMessage(error) }];
}

const rpcProjectTimeout = 120_000;
const tableFilters = { CSV: ["csv"], YAML: ["yaml", "yml"], JSON: ["json"] };
const sameUri = (a: vscode.Uri, b: vscode.Uri) => a.toString() === b.toString();
const openDocument = (uri: vscode.Uri) => vscode.workspace.textDocuments.find((document) => sameUri(document.uri, uri));
const isMethodNotFound = (error: unknown): boolean =>
  (error instanceof RpcError && (error.code === -32601 || /method not found/i.test(error.message)))
  || (error instanceof Error && /method not found/i.test(error.message));

export class CanvasPanel implements vscode.Disposable {
  private readonly primaryView: CanvasView;
  private view: CanvasView;
  private primaryProject?: ActiveProject;
  private readonly smartViews = new Map<ActiveProject, CanvasView>();
  private readonly viewVersions = new WeakMap<CanvasView, number>();
  private readonly decoration = vscode.window.createTextEditorDecorationType({
    isWholeLine: true,
    backgroundColor: "rgba(34, 211, 238, 0.20)",
    borderColor: "rgba(34, 211, 238, 0.72)",
    borderStyle: "solid",
    borderWidth: "0 0 0 2px",
  });
  private readonly listeners: vscode.Disposable[];
  private readonly clients = new Map<string, RpcClient>();
  private readonly previews = new PreviewStore();
  private readonly sessions = new Map<string, ActiveProject>();
  private readonly plans = new Map<string, { ctx: SessionContext; scope: Scope; plan: Plan }>();
  private instancePreview?: {
    ctx: SessionContext;
    params: Omit<RpcMethods["project.updateInstance"]["params"], "filePath" | "text" | "bundleBuses">;
    result: Snapshot;
    baseFingerprint?: string;
  };
  private cancelOpen?: (scanId: string) => void;

  private readonly highlightTimers = new Map<vscode.TextEditor, NodeJS.Timeout>();
  private project?: ActiveProject;
  private subProjects = new Map<string, ActiveProject>();
  private hierarchyPath: string[] = [];
  private activeViewMode: HierarchyContext["mode"] = "editable";
  private activeSubSpecPath?: string;
  private activeRtlPath?: string;
  private inspectedState?: CanvasState;
  private pendingOperation: Promise<unknown> = Promise.resolve();
  private readonly textTimers = new Map<ActiveProject, NodeJS.Timeout>();
  private cursorTimer?: NodeJS.Timeout;
  private bundleBuses = true;
  private cursor?: CursorMessage;
  private lintResult?: VerilatorResult;
  private disposed = false;

  constructor(
    private readonly extensionUri: vscode.Uri,
    private readonly tree: IpTreeProvider,
    private readonly diagnostics: DrcDiagnosticsManager,
    private readonly output: vscode.OutputChannel,
    private readonly onLanguage: (language: Language) => void,
  ) {
    this.view = this.primaryView = this.createView();
    this.listeners = [
      vscode.workspace.registerTextDocumentContentProvider(PREVIEW_SCHEME, this.previews),
      vscode.window.onDidChangeActiveTextEditor((editor) => {
        if (editor && !this.view.isOpen && isProjectUri(editor.document.uri) && this.projectPath !== editor.document.uri.fsPath) {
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
      vscode.workspace.onDidCloseTextDocument((document) => {
        this.updateDocumentDiagnostics(document);
        if (sameUri(document.uri, this.activeProject?.uri ?? document.uri) && this.activeProject?.overlay) {
          this.runInBackground(this.refresh());
        }
        this.updateCanAdd();
      }),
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
    this.updateCanAdd();
  }

  get projectPath(): string | undefined {
    return this.project?.uri.fsPath;
  }

  private get activeProject(): ActiveProject | undefined {
    if (this.activeViewMode === "readonly_rtl") return undefined;
    return this.activeSubSpecPath ? this.subProjects.get(this.activeSubSpecPath) : this.project;
  }

  private get activeState(): CanvasState | undefined {
    return this.activeProject?.overlay ?? this.activeProject?.state ?? this.inspectedState;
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
      this.updateDiagnostics(state);
    }
  }

  private backendOptions(resource: vscode.Uri, configuredPathBase: string) {
    return {
      cwd: this.extensionUri.fsPath,
      configuredPathBase,
      pythonPath: this.configuration(resource).get<string>("pythonPath"),
      timeoutMs: rpcProjectTimeout,
      log: (message: string) => this.output.append(message),
      allowFallback: async (_executable: string, error: string) => {
        const choice = await vscode.window.showWarningMessage(`SoC Composer Python could not start. ${error}`,
          "Try Auto-Discovery", "Open Settings");
        if (choice === "Open Settings") await vscode.commands.executeCommand("workbench.action.openSettings", "socComposer.pythonPath");
        return choice === "Try Auto-Discovery";
      },
    };
  }

  private client(root: string, uri = vscode.Uri.file(root), launch?: LaunchCommand): RpcClient {
    const options = this.backendOptions(uri, root);
    const python = options.pythonPath?.trim() ?? "";
    const key = JSON.stringify([launch, python, /[\\/]/.test(python) && !isAbsolute(python) ? root : ""]);
    let rpc = this.clients.get(key);
    if (!rpc) {
      rpc = new RpcClient({ ...options, preferredLaunch: launch,
        ...(launch && { requireMethods: ["project.openSmart", "project.prepareSaveAs"] }) });
      this.clients.set(key, rpc);
    }
    return rpc;
  }

  createScanClient(resource: vscode.Uri, onScanProgress: (progress: ScanProgress) => void): RpcClient {
    return new RpcClient({
      ...this.backendOptions(resource, workspaceRoot(resource) ?? dirname(resource.fsPath)),
      requireMethods: ["workspace.inspectTargets", "project.openSmart"],
      readOnlyScan: true,
      onScanProgress,
    });
  }

  setOpenCanceller(cancel: (scanId: string) => void): void {
    this.cancelOpen = cancel;
  }

  publishOpenProgress(progress: ScanProgress): void {
    this.view.post({ type: "openProgress", ...progress });
  }

  finishOpenProgress(scanId: string): void {
    for (const view of [this.primaryView, ...this.smartViews.values()]) view.clearOpenProgress(scanId);
    this.postState();
  }

  get context(): SessionContext | undefined {
    const root = this.project;
    return root ? { sessionId: root.id, revision: root.revision, instancePath: [...this.hierarchyPath] } : undefined;
  }

  private editable(project = this.activeProject): boolean {
    return Boolean(project?.state && project.lossless && project.yamlText && !project.overlay && !project.hasOverlayError
      && !project.pendingWrapperSave && (project.mode !== "existing" || !openDocument(project.uri)?.isDirty));
  }

  private updateCanAdd(): void {
    const project = this.activeProject;
    const rtlDirty = project?.mode === "existing" && project.state && openDocument(vscode.Uri.file(project.state.wrapperPath))?.isDirty;
    void vscode.commands.executeCommand("setContext", "socComposer.canAdd", this.view.isOpen && this.editable(project) && !rtlDirty);
  }

  getAddTarget(): AddTarget | undefined {
    const project = this.activeProject;
    const ctx = this.context;
    if (!this.view.isOpen || !this.editable(project) || !ctx || !project) return;
    const state = this.requireState(project);
    if (project.managed && openDocument(vscode.Uri.file(project.managed.path))?.isDirty) return;
    return { ctx, doc: this.doc(project), title: state.topModule,
      instanceCount: state.nodes.filter((node) => node.kind === "ip").length };
  }

  async acceptSmart(
    result: SmartSession, draftPath: string, add?: AddTarget, token?: vscode.CancellationToken, launch?: LaunchCommand,
  ): Promise<void> {
    await this.enqueue(async () => {
      if (token?.isCancellationRequested) return;
      if (add) {
        this.assertContext(add.ctx);
        const project = this.requireActiveProject(add.doc.filePath);
        if (!this.getAddTarget()) throw new Error("The receiving canvas is no longer editable.");
        if (result.issues.some((issue) => issue.severity === "error")) throw new Error("Resolve target conflicts before adding IP.");
        await this.syncProject(project);
        this.assertContext(add.ctx);
        this.checkEditable(project, this.requireState(project));
        if (project.mode === "inspect" && result.lossless === false) {
          throw new Error("The merge could not preserve the inspected RTL model.");
        }
        await this.commitEdit(project, this.snapshot(project), result);
        return;
      }
      if (result.mode === "existing") {
        if (!isProjectUri(vscode.Uri.file(result.state.yamlPath))) throw new Error("The backend did not return a project file.");
        const uri = vscode.Uri.file(result.state.yamlPath);
        const loaded = await this.loadProject(uri, result, token, launch);
        if (!loaded || token?.isCancellationRequested) return;
      } else {
        if ((result.mode !== "draft" && result.mode !== "inspect") || result.state.yamlPath !== draftPath) {
          throw new Error("The backend returned an invalid Smart Open session.");
        }
        const uri = vscode.Uri.file(draftPath);
        const rpc = this.client(workspaceRoot(uri) ?? dirname(draftPath), uri, launch);
        const project = this.newProject(uri, draftPath, result.mode, rpc);
        project.originalRtl = result.originalRtl;
        project.lossless = result.lossless;
        const state = this.validateState(project, result.state, result.state.hierarchyContext);
        this.activateProject(project, true);
        this.publish(project, state, result.yamlText, result);
      }
      await this.showActiveRtl(false);
      await this.view.open(true);
      this.updateCanAdd();
    });
  }

  scan(root: string): Promise<WorkspaceScanResult> {
    const client = this.client(root);
    return client.request("workspace.scan", { workspaceRoot: root });
  }

  private createView(): CanvasView {
    const view = new CanvasView(this.extensionUri, (message) => {
      if (view === this.view) this.receive(message);
    }, () => {
      if (view === this.view) this.postSnapshot();
    }, () => {
      const owner = view === this.primaryView ? this.primaryProject
        : [...this.smartViews].find(([, candidate]) => candidate === view)?.[0];
      if (owner && view.isActive && view !== this.view) {
        this.runInBackground(this.enqueue(async () => {
          if (!view.isActive || this.view === view) return;
          this.activateProject(owner);
          this.publish(owner, this.requireState(owner), this.snapshot(owner).yamlText);
          await this.showActiveRtl(true);
        }));
      }
      this.updateCanAdd();
    }, () => this.canvasClosed(view));
    return view;
  }

  private canvasClosed(view: CanvasView): void {
    this.viewVersions.delete(view);
    this.updateCanAdd();
    const project = [...this.smartViews].find(([, item]) => item === view)?.[0]
      ?? (view === this.primaryView ? this.primaryProject : undefined);
    if (this.disposed || !project || project.mode === "existing" || !project.yamlText) return;
    void Promise.resolve(vscode.window.showInformationMessage("This canvas has an unsaved draft.", "Save As", "Keep Draft", "Discard"))
      .then(async (choice) => {
        if (choice === "Save As") {
          await this.open(project.uri);
          await this.saveDraft();
        } else if (choice === "Discard" && !view.isOpen) {
          this.sessions.delete(project.uri.fsPath);
          this.smartViews.delete(project);
          if (project === this.project) {
            this.project = undefined;
            this.resetHierarchy();
            this.tree.setProject();
            this.diagnostics.clear();
          }
        }
      }).catch((error) => this.output.appendLine(errorMessage(error)));
  }

  storedDrafts(): { uri: vscode.Uri; name: string }[] {
    return [...this.sessions.values()].filter((project) => project.mode !== "existing" && project.yamlText)
      .map((project) => ({ uri: project.uri, name: project.state?.topModule ?? "Draft" }));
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
      this.updateCanAdd();
    });
  }

  async refresh(bundleBuses?: boolean, expectedContext?: SessionContext): Promise<void> {
    await this.enqueue(async () => {
      this.assertContext(expectedContext);
      if (bundleBuses !== undefined) this.bundleBuses = bundleBuses;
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

  async drillToPath(instancePath: string[], expectedContext?: SessionContext): Promise<void> {
    await this.enqueue(async () => {
      this.assertContext(expectedContext);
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
    const text = await this.readSpec(root);
    const response = await root.rpc.request("project.inspectHierarchy", {
      filePath: root.uri.fsPath, text, instancePath, bundleBuses: this.bundleBuses,
    });
    if (await this.readSpec(root) !== text) {
      throw new Error("The project changed while inspecting the hierarchy. Try again.");
    }
    await this.showHierarchy(root, instancePath, response);
  }

  private async showHierarchy(root: ActiveProject, instancePath: string[], response: InspectHierarchyResponse): Promise<void> {
    const { breadcrumb } = response;
    const mode = root.mode !== "existing" ? "readonly_rtl" : response.mode;
    const base = dirname(root.uri.fsPath);
    const subSpecPath = response.subSpecPath ? resolve(base, response.subSpecPath) : undefined;
    const rtlFile = response.rtlFile ? resolve(base, response.rtlFile)
      : resolve(subSpecPath ? dirname(subSpecPath) : base, response.state.wrapperPath);
    const hierarchyContext = {
      ...response.state.hierarchyContext, mode, breadcrumb, rtlFile, specPath: subSpecPath,
      canPromoteEditable: mode === "readonly_rtl" && root.mode === "existing",
    };
    let state: CanvasState = { ...response.state, hierarchyContext };
    let subProject: ActiveProject | undefined;
    let yamlText: string | undefined;
    if (mode === "editable" && root.mode === "existing") {
      if (!subSpecPath) throw new Error("The editable sub-canvas spec is missing.");
      const uri = vscode.Uri.file(subSpecPath);
      const backendPath = await realpath(subSpecPath);
      if (backendPath === root.backendPath) throw new Error("The sub-canvas resolves to the root spec.");
      subProject = this.subProjects.get(subSpecPath) ?? this.newProject(uri, backendPath, "existing", root.rpc);
      state = this.validateState(subProject, state, hierarchyContext);
      yamlText = response.yamlText ?? await readFile(backendPath, "utf8");
    } else if (state.protocolVersion !== 2) {
      throw new Error("The SoC Composer backend must support canvas protocol version 2.");
    }
    if (subProject && !subProject.state) await this.captureOutput(subProject, state, response.inputPaths);
    const editor = await this.showRtl(rtlFile, true, subProject, state);
    this.hierarchyPath = [...instancePath];
    this.activeViewMode = mode;
    this.activeSubSpecPath = subSpecPath;
    this.activeRtlPath = rtlFile;
    this.inspectedState = mode === "readonly_rtl" ? state : undefined;
    this.resetCanvasCursor();
    if (subProject && yamlText !== undefined) {

      this.subProjects.set(subProject.uri.fsPath, subProject);
      this.publish(subProject, state, yamlText, response);
    } else {
      this.advanceRevision();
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
    const editor = await this.showRtl(root.originalRtl ?? state.wrapperPath, true, root, state);
    this.resetHierarchy();
    this.activeRtlPath = root.originalRtl ?? state.wrapperPath;
    this.advanceRevision();
    this.publishCanvas(state);
    this.publishRtlCursor(editor);
  }

  private async promoteSubProject(): Promise<void> {
    if (!this.hierarchyPath.length && this.activeProject?.mode === "inspect") {
      const project = this.activeProject;
      this.checkSpecEditable(project);
      const result = await project.rpc.request("project.load", this.doc(project));
      const state = this.validateState(project, result.state, result.state.hierarchyContext);
      if (result.lossless === false) throw new Error("This RTL model cannot be edited losslessly.");
      project.mode = "draft";
      this.publish(project, state, result.yamlText, result);
      await this.showActiveRtl(true);
      return;
    }
    if (this.activeViewMode !== "readonly_rtl" || !this.hierarchyPath.length) return;
    const root = this.requireProject();
    if (root.mode !== "existing") throw new Error("Open the RTL instance in its own draft to edit it.");
    const instancePath = this.hierarchyPath;
    const response = await root.rpc.request("project.promoteSubProject", {
      filePath: root.uri.fsPath, text: await this.readSpec(root), instancePath, bundleBuses: this.bundleBuses,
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
    expectedContext?: SessionContext,
  ): Promise<{ applied?: number; issues?: Issue[] } | undefined> {
    const layoutOnly = method === "project.saveLayout" || method === "project.clearLayout" || method === "project.saveRegions";
    return this.enqueue(async () => {
      this.assertContext(expectedContext);
      if (this.reportReadonly(layoutOnly && !expectedContext)) {
        if (expectedContext) throw new Error("The canvas is read-only.");
        return;
      }
      const project = await this.syncProject(this.requireActiveProject(expectedPath));
      this.assertContext(expectedContext);
      const previous = this.snapshot(project);
      if (layoutOnly) this.checkSpecEditable(project);
      else this.checkEditable(project, this.requireState(project));
      if (project.mode === "inspect") await this.validateFork(project);
      let result: MutationResponse | WidthMismatchResult;
      try {
        const change = method === "project.updateInstance"
          ? params as Omit<RpcMethods["project.updateInstance"]["params"], "filePath" | "text" | "bundleBuses">
          : undefined;
        const preview = change && this.instancePreview && change.instanceName === this.instancePreview.params.instanceName
          && change.params !== undefined ? this.instancePreview : undefined;
        if (preview && expectedContext && change) {
          if (!sameContext(preview.ctx, this.context) || change.instanceName !== preview.params.instanceName
            || change.newName !== preview.params.newName || !this.sameParameters(change.params, preview.params.params)) {
            throw new Error("Instance edits changed. Preview the new values first.");
          }
          const base = await project.rpc.request("project.load", this.doc(project));
          if (base.fingerprint !== preview.baseFingerprint || await this.readSpec(project) !== previous.yamlText) {
            throw new Error("Instance preview is stale. Preview the updated design again.");
          }
          result = preview.result;
        } else {
          result = await project.rpc.request(method, { ...params, ...this.doc(project) } as RpcMethods[M]["params"]);
        }
      } catch (error) {
        if (layoutOnly && isMethodNotFound(error) && !expectedContext) {
          this.output.appendLine(`[SoC Composer] ${method} failed with Method not found. Backend Python environment is outdated; reload window or point socComposer.pythonPath to an updated backend`);
          return;
        }
        throw error;
      }
      if (!("state" in result)) {
        const { needsWidthMapping, ...prompt } = result;
        this.view.post({ type: "widthMismatch", prompt: { ...prompt, screenX: 0, screenY: 0 } });
        return;
      }
      await this.commitEdit(project, previous, result, layoutOnly);
      const widthMismatches = result.widthMismatches ?? [];
      if (method === "project.smartConnect" || (method === "project.connectBus" && widthMismatches.length > 0)) {
        this.view.post({
          type: "smartConnectResult", applied: result.applied ?? 0, skipped: result.skipped ?? 0, widthMismatches,
        });
        if (method === "project.smartConnect" && widthMismatches.length > 0) {
          this.output.appendLine(`Smart Connect skipped ${widthMismatches.length} connection(s) due to width mismatches.`);
        }
      }
      return { applied: result.applied, issues: result.issues };
    });
  }

  private sameParameters(left: Record<string, string> = {}, right: Record<string, string> = {}): boolean {
    return Object.keys(left).length === Object.keys(right).length
      && Object.keys(left).every((key) => Object.hasOwn(right, key) && right[key] === left[key]);
  }

  private async validateFork(project: ActiveProject): Promise<void> {
    const base = await project.rpc.request("project.load", this.doc(project));
    this.validateState(project, base.state);
    if (base.lossless === false) throw new Error("The inspected RTL cannot be edited losslessly.");
  }

  private async commitEdit(project: ActiveProject, previous: ProjectSnapshot, result: ProjectResult, layoutOnly = false): Promise<void> {
    await this.applyMutation(project, previous, result, layoutOnly, () => {
      this.pushHistory(project.undo, { ...previous, layoutOnly });
      project.redo.length = 0;
      if (project.mode === "inspect") project.mode = "draft";
    });
  }

  private pushHistory(history: HistoryEntry[], entry: HistoryEntry): void {
    history.push(entry);
    if (history.length > historyLimit) history.shift();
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
        filePath: active.uri.fsPath, text: await this.readSpec(active), outputPath: destination.fsPath, format,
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

  async importIpxact(resource?: vscode.Uri, place?: boolean): Promise<void> {
    if (this.reportReadonly()) return;
    const project = this.requireActiveProject(this.activeProject?.uri.fsPath);
    let xmlUri = resource;
    if (!xmlUri) {
      const files = await vscode.window.showOpenDialog({
        title: "Import IEEE 1685 IP-XACT XML",
        canSelectMany: false,
        defaultUri: vscode.Uri.file(dirname(project.uri.fsPath)),
        filters: { "IP-XACT XML": ["xml"] },
      });
      xmlUri = files?.[0];
    }
    if (!xmlUri) return;
    if (xmlUri.scheme !== "file") throw new Error("Choose a local IP-XACT .xml file.");
    let shouldPlace = place;
    if (shouldPlace === undefined) {
      const choice = await vscode.window.showQuickPick(
        [
          { label: "Import & Place on Canvas", description: "Register IP and place an instance", place: true },
          { label: "Import to IP Library Only", description: "Register package without placing an instance", place: false },
        ],
        { title: "Import IP-XACT Component" },
      );
      if (!choice) return;
      shouldPlace = choice.place;
    }
    await this.mutate("project.importIpxact", { xmlPath: xmlUri.fsPath, place: shouldPlace }, project.uri.fsPath);
    void vscode.window.showInformationMessage(`Imported IP-XACT component from ${basename(xmlUri.fsPath)}.`);
  }

  async exportIpxact(): Promise<void> {
    const project = this.requireActiveProject(this.activeProject?.uri.fsPath);
    const topModule = this.requireState(project).topModule;
    const schemaChoice = await vscode.window.showQuickPick(
      [
        { label: "IEEE 1685-2014 (Recommended)", description: "ipxact: namespace", schemaVersion: "1685-2014" as const },
        { label: "IEEE 1685-2009", description: "spirit: namespace", schemaVersion: "1685-2009" as const },
      ],
      { title: "Select IEEE 1685 IP-XACT Schema Version" },
    );
    if (!schemaChoice) return;
    const destination = await vscode.window.showSaveDialog({
      title: "Export IEEE 1685 IP-XACT XML",
      defaultUri: vscode.Uri.file(join(dirname(project.uri.fsPath), `${topModule}.ipxact.xml`)),
      filters: { "IP-XACT XML": ["xml"] },
    });
    if (!destination) return;
    if (destination.scheme !== "file") throw new Error("Choose a local .xml file for IP-XACT export.");
    const result = await this.enqueue(async () => {
      const active = await this.syncProject(this.requireActiveProject(project.uri.fsPath));
      return active.rpc.request("project.exportIpxact", {
        filePath: active.uri.fsPath,
        text: await this.readSpec(active),
        outputPath: destination.fsPath,
        schemaVersion: schemaChoice.schemaVersion,
      });
    });
    const openAction = "Open XML";
    const choice = await vscode.window.showInformationMessage(
      `Exported IP-XACT (${result.schemaVersion}, ${result.portCount} ports, ${result.busInterfaceCount} bus interfaces) to ${basename(result.xmlPath)}.`,
      openAction,
    );
    if (choice === openAction) {
      const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(result.xmlPath));
      await vscode.window.showTextDocument(doc, { preview: false });
    }
  }

  async exportReviewPack(payload?: { canvasSvg?: string; lang?: Language; outputDir?: string }): Promise<void> {
    const project = this.requireActiveProject(this.activeProject?.uri.fsPath);
    const defaultDir = join(dirname(project.uri.fsPath), "review_pack");
    let outputDir = payload?.outputDir;
    if (!outputDir) {
      if (payload?.canvasSvg) {
        outputDir = defaultDir;
      } else {
        const destChoice = await vscode.window.showQuickPick(
          [
            { label: "Export to review_pack/", description: defaultDir, action: "default" as const },
            { label: "Choose Output Folder...", description: "Select a custom directory", action: "browse" as const },
          ],
          { title: "Export Design Review Pack (MD / HTML / SVG)" },
        );
        if (!destChoice) return;
        if (destChoice.action === "default") {
          outputDir = defaultDir;
        } else {
          const folders = await vscode.window.showOpenDialog({
            title: "Select Review Pack Output Folder",
            canSelectFiles: false,
            canSelectFolders: true,
            canSelectMany: false,
            defaultUri: vscode.Uri.file(dirname(project.uri.fsPath)),
          });
          const folder = folders?.[0];
          if (!folder) return;
          if (folder.scheme !== "file") throw new Error("Choose a local output folder.");
          outputDir = folder.fsPath;
        }
      }
    }
    const lang = payload?.lang ?? this.language;
    const result = await this.enqueue(async () => {
      const active = await this.syncProject(this.requireActiveProject(project.uri.fsPath));
      return active.rpc.request("project.exportReviewPack", {
        filePath: active.uri.fsPath,
        text: await this.readSpec(active),
        outputDir,
        lang,
        ...(payload?.canvasSvg ? { canvasSvg: payload.canvasSvg } : {}),
      });
    });
    const openHtml = "Open HTML in Browser";
    const openMarkdown = "Open Markdown";
    const choice = await vscode.window.showInformationMessage(
      `Exported Design Review Pack to ${basename(result.outputDir)}/ (${basename(result.htmlPath)}).`,
      openHtml,
      openMarkdown,
    );
    if (choice === openHtml) {
      await vscode.env?.openExternal?.(vscode.Uri.file(result.htmlPath));
    } else if (choice === openMarkdown) {
      const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(result.markdownPath));
      await vscode.window.showTextDocument(doc, { preview: false });
    }
  }

  async configureBusTemplates(): Promise<void> {
    if (this.reportReadonly()) return;
    const project = this.requireActiveProject(this.activeProject?.uri.fsPath);
    const choice = await vscode.window.showQuickPick(
      [
        {
          label: "Insert Starter Custom Bus Template & Team Header",
          description: "Add CUSTOM_CMD bus template and team naming/header block to .soc.yaml",
          action: "starter" as const,
        },
        {
          label: "Open Spec YAML (.soc.yaml)",
          description: "Edit bus_templates and naming directly",
          action: "openYaml" as const,
        },
      ],
      { title: "Configure Custom Bus Templates & Team Naming" },
    );
    if (!choice) return;
    if (choice.action === "openYaml") {
      await this.openSpecYaml();
      return;
    }
    const current = await this.enqueue(async () => {
      const active = await this.syncProject(this.requireActiveProject(project.uri.fsPath));
      return active.rpc.request("project.getTeamConventions", {
        filePath: active.uri.fsPath,
        text: await this.readSpec(active),
      });
    });
    const starterTemplate: BusProtocolTemplate = {
      name: "CUSTOM_CMD",
      display_name: "Custom Command Bus",
      signal_class: "bus_ctrl",
      color_hex: "#0d9488",
      master_prefixes: ["m_cmd_"],
      slave_prefixes: ["s_cmd_"],
      min_match_members: 2,
      members: [
        { role: "valid", aliases: ["vld"], direction_from_master: "out", required: true, width_hint: 1 },
        { role: "ready", aliases: ["rdy"], direction_from_master: "in", required: true, width_hint: 1 },
        { role: "addr", aliases: ["address"], direction_from_master: "out", required: false, width_hint: 32 },
        { role: "data", aliases: ["wdata"], direction_from_master: "out", required: false, width_hint: 32 },
      ],
    };
    const busTemplates = current.busTemplates.some((tpl) => tpl.name.toLowerCase() === "custom_cmd")
      ? current.busTemplates
      : [...current.busTemplates, starterTemplate];
    const naming: NamingConvention = current.naming ?? {
      net_template: "{src_inst}_{src_port}",
      header_template: "Copyright (c) 2026 {company}\nAuthor: {author}\nModule: {top_name} ({hdl_lang})",
      author: "SoC Integration Team",
      company: "Your Silicon Team",
      indent_spaces: 2,
      port_align: true,
      signal_prefix: "",
    };
    await this.mutate("project.saveTeamConventions", { busTemplates, naming }, project.uri.fsPath);
    const openYaml = "Open Spec YAML";
    const next = await vscode.window.showInformationMessage(
      "Saved starter custom bus template and team naming conventions to .soc.yaml.",
      openYaml,
    );
    if (next === openYaml) await this.openSpecYaml();
  }

  async requestDiagramExport(format: DiagramFormat): Promise<void> {
    this.requireProject();
    await this.view.open();
    this.view.post({ type: "requestExportDiagram", format });
  }

  async openSearch(): Promise<void> {
    this.requireProject();
    await this.view.open();
    this.view.post({ type: "openSearch" });
  }

  async checkIpSyncDiff(request?: RequestContext): Promise<void> {
    await this.enqueue(async () => {
      this.assertContext(request?.ctx);
      const project = await this.syncProject(this.requireActiveProject(this.activeProject?.uri.fsPath));
      this.assertContext(request?.ctx);
      const diff = await project.rpc.request("project.syncDiff", this.doc(project));
      if (!request) await this.view.open();
      const ctx = request?.ctx ?? this.context;
      this.view.post({
        type: "syncDiffResult",
        ...(ctx && { ctx }),
        ...(request && { requestId: request.requestId }),
        diff,
      });
    });
  }

  private isInterfaceEndpoint(state: CanvasState | undefined, endpoint: string): boolean {
    return Boolean(state?.nodes.some((node) => node.busGroups.some((group) =>
      group.pins.some((pin) => pin.endpoint === endpoint && pin.signalKind === "sv_interface"))));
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
    if (destination.scheme !== "file" || extname(destination.fsPath).toLowerCase() !== `.${format}`) {
      throw new Error(`Choose a local .${format} file.`);
    }
    if (format === "svg") await writeTextAtomically(destination.fsPath, content);
    else await writeTextAtomically(destination.fsPath, bytes);
  }

  async applyQuickFix(request: QuickFixRequest): Promise<void> {
    this.assertContext(request.ctx);
    const active = this.activeState;
    const current = active?.drcFindings.some((finding) => finding.ruleId === request.finding.ruleId
      && finding.endpoint === request.finding.endpoint && finding.net === request.finding.net
      && !finding.waived && (!request.findingId || finding.id === request.findingId));
    if (!current || active?.yamlPath !== request.projectPath) throw new Error("The diagnostic belongs to an older canvas revision.");
    if (request.fix.action === "locate") {
      await this.view.open(false);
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
    }, request.projectPath, request.ctx);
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
    if (!uri) return;
    const project = this.activeProject;
    const resource = project && project.mode !== "existing" && sameUri(uri, project.uri) ? project.yamlPreview : uri;
    if (resource) await vscode.window.showTextDocument(resource, { viewColumn: vscode.ViewColumn.One, preview: false });
  }

  async showWrapperPreview(): Promise<void> {
    const project = this.activeProject;
    const state = this.activeState;
    if (!project || !state) throw new Error("Open a SoC Composer canvas to preview its RTL wrapper.");
    const code = project.mode === "inspect" && project.yamlText
      ? (await project.rpc.request("project.load", this.doc(project))).state : state;
    const uri = this.previews.update(project.id, code.wrapperPath, code.wrapperCode);
    await vscode.window.showTextDocument(uri, { viewColumn: vscode.ViewColumn.One, preview: false });
  }

  async saveDraft(expectedContext = this.context): Promise<void> {
    const project = this.requireActiveProject(this.activeProject?.uri.fsPath);
    if (project.mode === "existing" || !project.yamlText) throw new Error("Open a serializable draft to save it as .soc.yaml.");
    const destination = await vscode.window.showSaveDialog({
      title: "Save Draft as .soc.yaml",
      defaultUri: vscode.Uri.file(join(dirname(project.uri.fsPath), `${this.requireState(project).topModule}.soc.yaml`)),
      filters: { "SoC Composer YAML": ["yaml"] },
    });
    if (!destination) return;
    await this.enqueue(async () => {
      this.assertContext(expectedContext);
      if (project !== this.activeProject || project.mode === "existing") throw new Error("The active draft changed.");
      const doc = this.doc(project);
      const { result, destination: path } = await saveDraftAs(destination, doc, (path) =>
        project.rpc.request("project.prepareSaveAs", { ...doc, destination: path,
          ...(project.originalRtl && { originalRtl: project.originalRtl }) }));
      const oldPath = project.uri.fsPath;
      project.uri = vscode.Uri.file(path);
      project.backendPath = path;
      project.mode = "existing";
      project.originalRtl = undefined;
      project.undo.length = 0;
      project.redo.length = 0;
      this.sessions.delete(oldPath);
      this.sessions.set(path, project);
      this.publish(project, this.validateState(project, result.state), result.yamlText, result);
      await this.showActiveRtl(true);
      void vscode.window.showInformationMessage(`Saved ${basename(path)}.`);
    });
  }

  async generateWrapper(): Promise<void> {
    const projectPath = this.activeProject?.uri.fsPath;
    await this.enqueue(async () => {
      if (this.reportReadonly()) return;
      const project = await this.syncProject(this.requireActiveProject(projectPath), true);
      if (project.mode !== "existing") throw new Error("Save the draft before generating an RTL file.");
      const state = this.requireState(project);
      this.checkEditable(project, state);
      if (blocked(state)) throw new Error("Resolve blocking design findings before generating the RTL wrapper.");
      await this.checkWrapperTarget(project, state, project.inputPaths);
      if (project.managed) {
        await this.writeWrapper(project, state, project.managed);
      } else {
        await rejectExisting(state.wrapperPath);
        await writeTextAtomically(state.wrapperPath, state.wrapperCode, undefined, () => this.checkSpecEditable(project));
        project.managed = await readOutput(state.wrapperPath);
      }
      void vscode.window.showInformationMessage(`Generated ${basename(state.wrapperPath)}.`);
    });
  }

  async runVerilator(expectedContext?: SessionContext): Promise<void> {
    const projectPath = this.activeProject?.uri.fsPath;
    await this.enqueue(async () => {
      this.assertContext(expectedContext);
      if (this.reportReadonly()) return;
      try {
        const project = await this.syncProject(this.requireActiveProject(projectPath));
        const result = await project.rpc.request("project.runVerilator", {
          filePath: project.uri.fsPath, text: project.yamlText,
        }, 150_000);
        this.output.appendLine([result.message, result.stderr].filter(Boolean).join("\n"));
        this.lintResult = {
          type: "verilatorResult", passed: result.passed, walltimeMs: result.walltimeMs, message: result.message,
          ...(this.context && { ctx: this.context }), ...(project.fingerprint && { fingerprint: project.fingerprint }),
        };
      } catch (error) {
        if (expectedContext) throw error;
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

  async moveHistory(from: "undo" | "redo", expectedContext = this.context): Promise<void> {
    const projectPath = this.activeProject?.uri.fsPath;
    await this.enqueue(async () => {
      this.assertContext(expectedContext);
      if (!this.project || this.reportReadonly()) return;
      const project = await this.syncProject(this.requireActiveProject(projectPath));
      this.assertContext(expectedContext);
      const target = project[from].at(-1);
      if (!target) return;
      const previous = this.snapshot(project);
      if (target.layoutOnly) this.checkSpecEditable(project);
      else this.checkEditable(project, this.requireState(project));
      const result = await project.rpc.request("project.updateText", {
        ...this.doc(project), text: target.yamlText,
      });
      await this.applyMutation(project, previous, {
        ...result, state: { ...result.state, wrapperCode: target.wrapperCode }, yamlText: target.yamlText,
      }, target.layoutOnly, () => {
        project[from].pop();
        this.pushHistory(project[from === "undo" ? "redo" : "undo"], { ...previous, layoutOnly: target.layoutOnly });
        project.originalWrapperText = target.originalWrapperText;
      });
    });
  }

  async revealRtl(path: string | vscode.Uri, line: number, wrapperLine?: number): Promise<void> {
    await this.reveal(typeof path === "string" ? vscode.Uri.file(path) : path, line);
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
    if (this.activeViewMode === "editable" && this.activeProject?.lossless !== false) return false;
    if (!silent) void vscode.window.showInformationMessage("This RTL canvas is read-only. Save a serializable model as a separate project to continue.");
    return true;
  }

  private assertContext(expected?: SessionContext): void {
    if (expected && !sameContext(expected, this.context)) {
      throw new RpcError(-32010, "The canvas changed. Review the latest revision and retry.");
    }
  }

  private advanceRevision(): void {
    if (this.project) this.project.revision++;
    this.plans.clear();
    this.instancePreview = undefined;
  }

  private async resetClients(): Promise<void> {
    for (const rpc of this.clients.values()) rpc.dispose();
    this.clients.clear();
    for (const project of this.sessions.values()) {
      project.rpc = this.client(workspaceRoot(project.uri) ?? dirname(project.uri.fsPath), project.uri);
      for (const child of project.children?.values() ?? []) child.rpc = project.rpc;
    }
  }

  private doc(project: ActiveProject): Doc {
    return { filePath: project.uri.fsPath, text: this.snapshot(project).yamlText, bundleBuses: this.bundleBuses };
  }

  private readSpec(project: ActiveProject): Promise<string> {
    if (project.mode !== "existing") return Promise.resolve(project.yamlText ?? "");
    const document = openDocument(project.uri);
    return document?.isDirty ? Promise.resolve(document.getText()) : readFile(project.backendPath, "utf8");
  }

  private newProject(uri: vscode.Uri, backendPath: string, mode: SessionMode, rpc?: RpcClient): ActiveProject {
    return {
      uri, backendPath, mode, id: randomUUID(), revision: 0, lossless: true, undo: [], redo: [],
      rpc: rpc ?? this.client(workspaceRoot(uri) ?? dirname(uri.fsPath), uri),
    };
  }

  private activateProject(project: ActiveProject, standalone = false): void {
    if (standalone && !this.smartViews.has(project)) this.smartViews.set(project, this.createView());
    const view = this.smartViews.get(project) ?? this.primaryView;
    if (this.project === project && this.view === view) return;
    this.view = view;
    if (view === this.primaryView) this.primaryProject = project;
    this.project = project;
    this.sessions.set(project.uri.fsPath, project);
    this.subProjects = project.children ??= new Map();
    this.bundleBuses = this.configuration(project.uri).get<boolean>("bundleBuses", true);
    this.resetHierarchy();
    this.advanceRevision();
    this.diagnostics.clear();
    this.publishLanguage();
  }

  private async sync(uri: vscode.Uri): Promise<ActiveProject> {
    const project = await this.loadProject(uri);
    if (!project) throw new Error("SoC Composer could not load the project.");
    return project;
  }

  private async loadProject(
    uri: vscode.Uri, smart?: Snapshot, token?: vscode.CancellationToken, launch?: LaunchCommand,
  ): Promise<ActiveProject | undefined> {
    const existing = this.sessions.get(uri.fsPath);
    if (existing) {
      await this.syncProject(existing, Boolean(smart));
      if (token?.isCancellationRequested) return;
      if (existing !== this.project || smart && !this.smartViews.has(existing)) {
        if (launch) existing.rpc = this.client(workspaceRoot(uri) ?? dirname(uri.fsPath), uri, launch);
        this.activateProject(existing, Boolean(smart));
        this.publish(existing, this.requireState(existing), this.snapshot(existing).yamlText);
      }
      return existing;
    }
    const rpc = this.client(workspaceRoot(uri) ?? dirname(uri.fsPath), uri, launch);
    const project = this.newProject(uri, await realpath(uri.fsPath), "existing", rpc);
    project.originalRtl = smart && "originalRtl" in smart ? smart.originalRtl as string | undefined : undefined;
    const text = await readFile(project.backendPath, "utf8");
    const bundleBuses = this.configuration(uri).get<boolean>("bundleBuses", true);
    const result = smart?.yamlText === text ? smart : await project.rpc.request("project.load", {
      filePath: uri.fsPath, text, bundleBuses,
    });
    const state = this.validateState(project, result.state, result.state.hierarchyContext);
    if (await readFile(project.backendPath, "utf8") !== text || await realpath(uri.fsPath) !== project.backendPath) {
      throw new Error("The project changed during loading. Try again.");
    }
    await this.captureOutput(project, state, result.inputPaths);
    if (token?.isCancellationRequested) return;
    this.activateProject(project, Boolean(smart));
    this.publish(project, state, text, result);
    if (openDocument(uri)?.isDirty) await this.syncProject(project);
    return project;
  }

  private async syncProject(project: ActiveProject, force = false): Promise<ActiveProject> {
    const { uri } = project;
    const text = await this.readSpec(project);
    const dirty = project.mode === "existing" && Boolean(openDocument(uri)?.isDirty);
    if (!force && project.state && !project.overlay && !project.hasOverlayError && project.yamlText === text && !dirty) return project;
    if (!text && project.mode === "inspect") return project;
    try {
      const result = await project.rpc.request("project.updateText", { filePath: uri.fsPath, text, bundleBuses: this.bundleBuses });
      const state = this.validateState(project, result.state);
      if (await this.readSpec(project) !== text || Boolean(openDocument(uri)?.isDirty) !== dirty) {
        throw new Error("The project changed during synchronization.");
      }
      this.diagnostics.clearTextError(uri);
      project.hasOverlayError = false;
      if (dirty) {
        project.overlay = state;
        if (project === this.activeProject) {
          this.advanceRevision();
          this.publishCanvas(state);
        }
      } else {
        const previous = project.state && this.snapshot(project);
        if (previous && project.yamlText !== text) {
          this.pushHistory(project.undo, { ...previous, layoutOnly: false });
          project.redo.length = 0;
        }
        this.publish(project, state, text, result);
      }
    } catch (error) {
      if (openDocument(uri) && error instanceof RpcError) {
        const line = /^Line (\d+):/i.exec(error.message);
        project.hasOverlayError = true;
        this.diagnostics.showTextError(uri, error.message, line ? Number(line[1]) : 1);
        this.updateCanAdd();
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

  private publish(project: ActiveProject, state: CanvasState, yamlText: string, result?: Partial<ProjectResult>): void {
    project.state = state;
    project.yamlText = yamlText;
    project.overlay = undefined;
    if (result?.fingerprint !== undefined) project.fingerprint = result.fingerprint;
    if (result?.inputPaths !== undefined) project.inputPaths = result.inputPaths;
    if (result?.lossless !== undefined) project.lossless = project.lossless && result.lossless;
    if (result?.issues !== undefined) state.issues = result.issues;
    if (project === this.activeProject) {
      this.activeRtlPath = project.mode === "inspect" && project.originalRtl ? project.originalRtl : state.wrapperPath;
      this.advanceRevision();
      this.publishCanvas(state);
    }
  }

  private publishCanvas(state: CanvasState): void {
    const project = this.activeProject;
    if (project) {
      project.previewUri = this.previews.update(project.id, state.wrapperPath, state.wrapperCode);
      if (project.mode !== "existing" && project.yamlText) {
        project.yamlPreview = this.previews.update(project.id, project.uri.fsPath, project.yamlText);
      }
    }
    const ctx = this.context;
    this.tree.setProject(state.ipTree, state.yamlPath, state.designHierarchy, ctx, {
      wrapperUri: project?.mode === "inspect" && project.originalRtl ? vscode.Uri.file(project.originalRtl) : undefined,
      issues: state.issues, editable: this.editable(project),
    });
    this.updateDiagnostics(state);
    const topModule = this.project?.state?.topModule;
    const title = [topModule, ...this.hierarchyPath].filter(Boolean).join(" › ");
    this.view.setTitle(title ? `SoC Composer — ${title}` : "SoC Composer");
    this.postState();
    this.updateCanAdd();
  }

  private updateDiagnostics(state: CanvasState): void {
    const project = this.activeProject;
    const preview = project && (project.mode === "draft" || !project.originalRtl && !project.originalWrapperText && !project.managed)
      ? project.previewUri : undefined;
    this.diagnostics.update(state, this.context, {
      wrapperUri: preview ?? (this.activeRtlPath ? vscode.Uri.file(this.activeRtlPath) : undefined),
      yamlUri: project?.mode !== "existing" ? project?.yamlPreview : undefined,
      editable: this.editable(project),
    });
  }

  private postState(): void {
    const state = this.activeState;
    const ctx = this.context;
    if (!state || !ctx) return;
    const project = this.activeProject;
    this.view.post({
      type: "state", state, ctx, language: this.language, bundleBuses: this.bundleBuses, theme: this.theme,
      mode: project?.mode ?? "inspect", lossless: project?.lossless ?? false,
      dirty: Boolean(project && (project.mode === "draft" || project.overlay)),
      canUndo: this.editable(project) && Boolean(project?.undo.length),
      canRedo: this.editable(project) && Boolean(project?.redo.length),
      ...(project?.fingerprint && { fingerprint: project.fingerprint }),
    });
  }

  private postSnapshot(): void {
    this.postState();
    if (this.cursor) this.view.post(this.cursor);
    if (this.lintResult) this.view.post(this.lintResult);
  }

  private async applyMutation(
    project: ActiveProject,
    previous: ProjectSnapshot,
    result: ProjectResult,
    layoutOnly: boolean,
    onChanged: () => void,
    fromWrapper = false,
  ): Promise<void> {
    const state = this.validateState(project, result.state);
    if (layoutOnly) {
      state.wrapperCode = previous.wrapperCode;
      state.wrapperPath = this.requireState(project).wrapperPath;
    }
    if (result.issues) state.issues = result.issues;
    const managed = !layoutOnly && !fromWrapper && project.mode === "existing" && project.lossless
      && result.lossless !== false && !blocked(state) && state.wrapperPath === project.managed?.path
      ? project.managed : undefined;
    if (managed) {
      await this.checkWrapperTarget(project, state, result.inputPaths ?? project.inputPaths);
      await assertManagedOutput(managed);
    }
    const spec = project.mode === "existing" ? await readOutput(project.backendPath) : undefined;
    const yamlText = spec ? await this.persistSpec(project, spec, previous.yamlText, result.yamlText) : result.yamlText;
    const changed = yamlText !== previous.yamlText || state.wrapperCode !== previous.wrapperCode;
    try {
      if (managed && changed) await this.writeWrapper(project, state, managed);
    } catch (error) {
      if (spec && yamlText !== previous.yamlText) {
        try {
          await writeTextAtomically(spec.path, previous.yamlText, yamlText, () => this.checkSpecEditable(project));
        } catch (rollbackError) {
          throw new Error(`${errorMessage(error)} Could not restore the spec: ${errorMessage(rollbackError)}`);
        }
      }
      throw error;
    }
    if (changed) onChanged();
    this.publish(project, state, yamlText, result);
    if (changed && project.mode === "draft" && project.originalRtl && !fromWrapper
      && !vscode.workspace.textDocuments.some((document) => project.previewUri && sameUri(document.uri, project.previewUri))) {
      await this.showActiveRtl(true).catch((error) => this.output.appendLine(errorMessage(error)));
    }
  }

  private requireState(project: ActiveProject): CanvasState {
    if (!project.state) throw new Error("Load the SoC Composer project first.");
    return project.state;
  }

  private snapshot(project: ActiveProject): ProjectSnapshot {
    const state = this.requireState(project);
    if (project.yamlText === undefined) throw new Error("Load the SoC Composer project first.");
    return { yamlText: project.yamlText, wrapperCode: state.wrapperCode, originalWrapperText: project.originalWrapperText };
  }

  private checkEditable(project: ActiveProject, state: CanvasState): void {
    this.checkSpecEditable(project);
    if (project.pendingWrapperSave || (project.mode === "existing" && openDocument(vscode.Uri.file(state.wrapperPath))?.isDirty)) {
      throw new Error("Save or revert the RTL wrapper before editing the canvas.");
    }
  }

  private checkSpecEditable(project: ActiveProject): void {
    if (!project.lossless || !project.yamlText) throw new Error("This canvas is read-only.");
    if (project.mode === "existing" && (project.hasOverlayError || openDocument(project.uri)?.isDirty)) {
      throw new Error("Save or revert the spec YAML before editing the canvas.");
    }
  }

  private async persistSpec(project: ActiveProject, spec: ManagedOutput, previous: string, revised: string): Promise<string> {
    this.checkSpecEditable(project);
    if (spec.text !== previous || await realpath(project.uri.fsPath) !== project.backendPath) {
      throw new Error("The spec YAML changed on disk. Retry the workbench action.");
    }
    const text = previous.includes("\r\n") ? revised.replace(/\r?\n/g, "\r\n") : revised;
    if (text !== previous) {
      await writeTextAtomically(spec.path, text, previous, async () => {
        await assertManagedOutput(spec);
        this.checkSpecEditable(project);
      });
    }
    return text;
  }

  private async checkWrapperTarget(project: ActiveProject, state: CanvasState, inputPaths?: string[]): Promise<void> {
    const path = state.wrapperPath;
    const base = dirname(state.yamlPath);
    if (!/\.(?:v|sv)$/i.test(path) || path === project.backendPath || await realpath(dirname(path)) !== dirname(path)) {
      throw new Error("Choose a separate local RTL output for the wrapper.");
    }
    const sources = new Set(inputPaths ?? []);
    function collect(nodes: HierarchyNode[]): void {
      for (const node of nodes) {
        if (node.sourceFile) sources.add(node.sourceFile);
        collect(node.children);
      }
    }
    for (const node of state.nodes) if (node.sourceFile) sources.add(node.sourceFile);
    for (const ip of state.ipTree) {
      if (ip.sourcePath) sources.add(ip.sourcePath);
      collect(ip.hierarchy ?? []);
    }
    for (const instance of state.designHierarchy?.instances ?? []) {
      if (instance.sourceFile) sources.add(instance.sourceFile);
      collect(instance.children);
    }
    for (const source of sources) {
      const absolute = resolve(base, source);
      if (absolute === path || await realpath(absolute).catch(() => absolute) === path) {
        throw new Error("Wrapper output would overwrite a project input. Choose a separate output path.");
      }
    }
  }

  private async captureOutput(project: ActiveProject, state: CanvasState, inputPaths?: string[]): Promise<void> {
    try {
      const output = await readOutput(state.wrapperPath);
      project.originalWrapperText = output.text;
      if (inputPaths && output.text.replace(/\r\n/g, "\n") === state.wrapperCode.replace(/\r\n/g, "\n")) {
        await this.checkWrapperTarget(project, state, inputPaths);
        project.managed = output;
      }
    } catch (error) {
      if (!isMissing(error)) this.output.appendLine(errorMessage(error));
    }
  }

  private async showActiveRtl(preserveFocus: boolean): Promise<void> {
    const path = this.activeRtlPath;
    if (!path) return;
    const editor = await this.showRtl(path, preserveFocus, this.activeProject, this.activeState);
    this.publishRtlCursor(editor);
  }

  private async rtlUri(path: string, project?: ActiveProject, state?: CanvasState): Promise<vscode.Uri> {
    if (project && state?.wrapperPath === path) {
      const exists = project.mode !== "draft" && await stat(path).then((info) => info.isFile(), (error: unknown) => {
        if (isMissing(error)) return false;
        throw error;
      });
      if (!exists) return project.previewUri = this.previews.update(project.id, path, state.wrapperCode);
    }
    return vscode.Uri.file(path);
  }

  private async showRtl(path: string, preserveFocus: boolean, project?: ActiveProject, state?: CanvasState): Promise<vscode.TextEditor> {
    return vscode.window.showTextDocument(await this.rtlUri(path, project, state), {
      viewColumn: vscode.ViewColumn.One, preview: false, preserveFocus,
    });
  }

  private publishRtlCursor(editor: vscode.TextEditor): void {
    clearTimeout(this.cursorTimer);
    this.setCursor("verilog", editor.selection.active.line + 1);
  }

  private async writeWrapper(project: ActiveProject, state: CanvasState, expected: ManagedOutput): Promise<void> {
    const text = expected.text.includes("\r\n") ? state.wrapperCode.replace(/\r?\n/g, "\r\n") : state.wrapperCode;
    const validate = async () => {
      await assertManagedOutput(expected);
      this.checkEditable(project, state);
    };
    await validate();
    if (text !== expected.text) {
      await writeTextAtomically(expected.path, text, expected.text, validate);
      project.managed = await readOutput(expected.path);
      if (project.managed.text !== text) project.managed = undefined;
    }
    project.originalWrapperText = text;
  }

  private documentChanged(event: vscode.TextDocumentChangeEvent): void {
    const { document } = event;
    if (!event.contentChanges.length) return;
    const project = [this.activeProject, this.project].find((candidate) => candidate?.mode === "existing"
      && (sameUri(document.uri, candidate.uri) || document.uri.fsPath === candidate.state?.wrapperPath));
    if (!project) return;
    this.updateCanAdd();
    if (!sameUri(document.uri, project.uri)) return;
    clearTimeout(this.textTimers.get(project));
    const timer = setTimeout(() => {
      this.textTimers.delete(project);
      this.runInBackground(this.enqueue(async () => {
        if (this.isCurrentProject(project) && !document.isClosed) await this.syncProject(project);
      }));
    }, 250);
    this.textTimers.set(project, timer);
  }

  private documentSaved(document: vscode.TextDocument): void {
    if (document.uri.scheme !== "file") return;
    const project = [this.activeProject, this.project].find((candidate) => candidate?.mode === "existing"
      && (sameUri(document.uri, candidate.uri) || document.uri.fsPath === candidate.state?.wrapperPath));
    if (!project) return;
    if (document.uri.fsPath === project.state?.wrapperPath) {
      if (project.managed?.text === document.getText() || project.originalWrapperText === document.getText()) return;
      const save = { path: document.uri.fsPath, text: document.getText() };
      project.pendingWrapperSave = save;
      project.wrapperSyncStatus = "pending";
      project.managed = undefined;
      this.updateCanAdd();
      this.runInBackground(this.enqueue(() => this.syncFromWrapper(project, save)));
      return;
    }
    clearTimeout(this.textTimers.get(project));
    this.textTimers.delete(project);
    this.runInBackground(this.enqueue(async () => {
      if (!this.isCurrentProject(project) || document.isDirty) return;
      await this.syncProject(project);
      const state = this.requireState(project);
      const managed = project.managed;
      if (managed && managed.path === state.wrapperPath && project.lossless && !blocked(state)
        && this.configuration(project.uri).get("autoGenerateWrapper", true)) {
        await this.checkWrapperTarget(project, state, project.inputPaths);
        await this.writeWrapper(project, state, managed);
      }
      if (this.activeProject === project && this.configuration(project.uri).get("autoVerilatorOnSave", false)) {
        this.runInBackground(this.runVerilator());
      }
    }));
  }

  private isCurrentProject(project: ActiveProject): boolean {
    return project === this.project || project === this.subProjects.get(project.uri.fsPath);
  }

  private async syncFromWrapper(project: ActiveProject, save: NonNullable<ActiveProject["pendingWrapperSave"]>): Promise<void> {
    const current = () => this.isCurrentProject(project) && project.pendingWrapperSave === save
      && project.state?.wrapperPath === save.path;
    try {
      if (!current() || !project.lossless) return;
      const previous = this.snapshot(project);
      const spec = await readOutput(project.backendPath);
      if (spec.text !== previous.yamlText || openDocument(project.uri)?.isDirty) {
        throw new RpcError(-32012, "The project YAML also changed. Save it and retry the RTL sync.");
      }
      const result = await project.rpc.request("project.syncFromWrapper", { ...this.doc(project), wrapperText: save.text });
      if (!current()) return;
      if (await readFile(save.path, "utf8") !== save.text) throw new RpcError(-32012, "The wrapper changed again during synchronization.");
      if (result.lossless === false) throw new Error("The saved RTL cannot be mapped losslessly.");
      await this.applyMutation(project, previous, result, false, () => {
        this.pushHistory(project.undo, { ...previous, layoutOnly: false });
        project.redo.length = 0;
      }, true);
      project.originalWrapperText = save.text;
      project.wrapperSyncStatus = undefined;
      if (this.activeProject === project && this.configuration(project.uri).get("autoVerilatorOnSave", false)) {
        this.runInBackground(this.runVerilator());
      }
    } catch (error) {
      if (!current()) return;
      project.wrapperSyncStatus = error instanceof RpcError && error.code === -32012 ? "conflict" : "failed";
      this.output.appendLine(`Could not sync ${basename(save.path)} to the canvas. ${errorMessage(error)}`);
      vscode.window.setStatusBarMessage("Check the SoC Composer output, then fix and save the wrapper again.", 8000);
    } finally {
      if (project.pendingWrapperSave === save) {
        project.pendingWrapperSave = undefined;
        if (project.wrapperSyncStatus === "pending") project.wrapperSyncStatus = undefined;
        if (this.activeProject === project) this.publishCanvas(this.activeState ?? this.requireState(project));
      }
    }
  }

  private selectionChanged(editor: vscode.TextEditor): void {
    const uri = editor.document.uri;
    const project = this.activeProject;
    const kind = (project && (sameUri(uri, project.uri) || (project.yamlPreview && sameUri(uri, project.yamlPreview)))) ? "yaml"
      : uri.fsPath === this.activeRtlPath || (project?.previewUri && sameUri(uri, project.previewUri)) ? "verilog" : undefined;
    if (!kind) {
      return;
    }
    clearTimeout(this.cursorTimer);
    const line = editor.selection.active.line + 1;
    this.cursorTimer = setTimeout(() => {
      if (project === this.activeProject) {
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
    const resource = project?.state ? await this.rtlUri(uri.fsPath, project, this.activeState ?? project.state) : uri;
    const document = await vscode.workspace.openTextDocument(resource);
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
    const request = this.requestContext(message);
    const reply = (ok: boolean, issues: Issue[], applied?: number) => {
      const ctx = this.context;
      if (!request || !ctx || request.ctx.sessionId !== ctx.sessionId) return;
      this.view.post({ type: "operationResult", ctx, requestId: request.requestId, ok, issues,
        ...(applied !== undefined && { applied }) });
    };
    void this.handleMessage(message).then((result) => {
      reply(true, result?.issues ?? [], result?.applied);
    }, (error) => {
      this.output.appendLine(errorMessage(error));
      if (request) {
        if (request.ctx.sessionId === this.context?.sessionId) {
          this.postState();
          reply(false, issueFor(error));
        }
      } else {
        void vscode.window.showErrorMessage(errorMessage(error));
      }
    });
  }

  private requestContext(message: HostMessage): RequestContext | undefined {
    if (!message || !("ctx" in message) || !message.ctx || typeof message.ctx.sessionId !== "string"
      || !Number.isInteger(message.ctx.revision) || !Array.isArray(message.ctx.instancePath)
      || !message.ctx.instancePath.every((part) => typeof part === "string")
      || typeof message.requestId !== "string" || !message.requestId) return;
    return { ctx: message.ctx, requestId: message.requestId };
  }

  private async withVersionedProject<T>(
    request: RequestContext, operation: (project: ActiveProject) => Promise<T>,
  ): Promise<T> {
    return this.enqueue(async () => {
      this.assertContext(request.ctx);
      const project = await this.syncProject(this.requireActiveProject(this.activeProject?.uri.fsPath));
      this.assertContext(request.ctx);
      this.checkEditable(project, this.requireState(project));
      return operation(project);
    });
  }

  private async planStitch(request: RequestContext, scope: Scope): Promise<{ issues: Issue[] }> {
    return this.withVersionedProject(request, async (project) => {
      const plan = await project.rpc.request("project.planStitch", { ...this.doc(project), scope });
      if (this.plans.size >= 20) this.plans.delete(this.plans.keys().next().value!);
      this.plans.set(plan.planId, { ctx: request.ctx, scope, plan });
      this.view.post({ type: "stitchPlan", ...request, plan });
      return { issues: plan.issues };
    });
  }

  private async applyStitch(request: RequestContext, planId: string, selected: Choice[]): Promise<{ applied: number; issues: Issue[] }> {
    return this.withVersionedProject(request, async (project) => {
      const stored = this.plans.get(planId);
      if (!stored || !sameContext(stored.ctx, request.ctx)) throw new RpcError(-32010, "The stitch plan is stale. Plan the connections again.");
      if (!selected.length) return { applied: 0, issues: [] };
      const previous = this.snapshot(project);
      const result = await project.rpc.request("project.applyStitch", {
        ...this.doc(project), scope: stored.scope, fingerprint: stored.plan.fingerprint, planId, selected,
      });
      if (result.applied > 0) await this.commitEdit(project, previous, result);
      return { applied: result.applied, issues: result.issues };
    });
  }

  private async previewInstance(
    request: RequestContext, instanceName: string, newName: string | undefined, params: Record<string, string>,
  ): Promise<{ issues: Issue[] }> {
    return this.withVersionedProject(request, async (project) => {
      this.instancePreview = undefined;
      const changes = { instanceName, newName, params };
      const base = await project.rpc.request("project.load", this.doc(project));
      if (!base.fingerprint) throw new Error("Instance previews require a backend with snapshot fingerprints.");
      const result = await project.rpc.request("project.previewInstance", { ...this.doc(project), ...changes });
      const node = result.state.nodes.find((item) => item.id === (newName ?? instanceName));
      this.instancePreview = { ctx: request.ctx, params: changes, baseFingerprint: base.fingerprint, result };
      this.view.post({ type: "instancePreview", ...request,
        parameters: node?.parameters ?? [], affectedConnIds: result.affectedConnIds, issues: result.issues });
      return { issues: result.issues };
    });
  }

  private async handleMessage(message: HostMessage): Promise<{ applied?: number; issues?: Issue[] } | undefined> {
    if (!message || typeof message.type !== "string") return;
    const state = this.activeState;
    const specPath = this.activeProject?.uri.fsPath;
    const request = this.requestContext(message);
    const ctx = request?.ctx;
    const versioned = !["ready", "cancelOpen", "toggleLanguage", "toggleTheme", "revealSource", "drillDown",
      "navigateBreadcrumb", "toggleBundle", "openYaml", "runVerilator", "exportDiagram", "exportReviewPack"].includes(message.type);
    if (this.viewVersions.get(this.view) === 1 && versioned && !request) throw new Error("Refresh the canvas to obtain the current session context.");
    this.assertContext(ctx);
    switch (message.type) {
      case "ready":
        this.viewVersions.set(this.view, message.api === 1 ? 1 : 0);
        this.updateCanAdd();
        this.postSnapshot();
        break;
      case "cancelOpen":
        this.cancelOpen?.(message.scanId);
        break;
      case "saveDraft":
        if (!request) throw new Error("Save As requires the active session and revision.");
        await this.saveDraft(ctx);
        break;
      case "quickAdd": {
        if (!request) throw new Error("Quick Add requires the active session and revision.");
        const moduleName = state?.ipTree.find((entry) => entry.id === message.packageId)?.topModule;
        if (!moduleName) throw new Error("This package has no selectable top in the active library.");
        return this.mutate("project.instantiateIp", { moduleName, packageId: message.packageId, position: message.position }, specPath, ctx);
      }
      case "planStitch":
        if (!request) throw new Error("Planning requires the active session and revision.");
        return this.planStitch(request, message.scope);
      case "applyStitch":
        if (!request) throw new Error("Applying a stitch plan requires the active session and revision.");
        return this.applyStitch(request, message.planId, message.selected);
      case "previewInstance":
        if (!request) throw new Error("Instance preview requires the active session and revision.");
        return this.previewInstance(request, message.instanceName, message.newName, message.params);
      case "revealSource": {
        if (!state) return;
        const path = message.file === "yaml" ? specPath
          : message.file === "rtl" && message.path ? message.path : this.activeRtlPath;
        if (path) {
          const base = dirname(state.yamlPath || this.requireProject().uri.fsPath);
          const yamlPreview = message.file === "yaml" && this.activeProject?.mode !== "existing" ? this.activeProject?.yamlPreview : undefined;
          await this.reveal(yamlPreview ?? vscode.Uri.file(resolve(base, path)), message.line, this.hierarchyPath.length > 0);
        }
        break;
      }
      case "drillDown":
        await this.enqueue(() => { this.assertContext(ctx); return this.drillInto([...this.hierarchyPath, message.instance]); });
        break;
      case "navigateBreadcrumb":
        await this.enqueue(() => { this.assertContext(ctx); return this.navigateBreadcrumb(message.depth); });
        break;
      case "promoteSubProject":
        if (!this.hierarchyPath.length && this.activeProject?.mode === "inspect" && !this.activeProject.lossless) {
          await this.saveDraft(ctx);
        } else {
          await this.enqueue(() => { this.assertContext(ctx); return this.promoteSubProject(); });
        }
        break;
      case "requestSyncDiff":
        await this.checkIpSyncDiff(request);
        break;
      case "applySyncDiff":
        return this.mutate("project.applySyncDiff", {
          ...(message.acceptRenames !== undefined && { acceptRenames: message.acceptRenames }),
        }, specPath, ctx);
      case "saveRegions":
        return this.mutate("project.saveRegions", { regions: message.regions }, specPath, ctx);
      case "connect": {
        const { type: _type, ctx: _ctx, requestId: _requestId, ...params } = message;
        if (!params.isBus && (this.isInterfaceEndpoint(state, params.source) || this.isInterfaceEndpoint(state, params.target))) {
          return this.mutate("project.connectInterface", {
            source: params.source,
            destination: params.target,
            ...(params.replaceExisting !== undefined && { replaceExisting: params.replaceExisting }),
          }, specPath, ctx);
        }
        return this.mutate("project.connect", params, specPath, ctx);
      }
      case "disconnect":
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
        const { type, ctx: _ctx, requestId: _requestId, ...params } = message;
        return this.mutate(`project.${type}`, params, specPath, ctx);
      }
      case "setTieOff":
        return this.mutate("project.setTieOff", { endpoint: message.endpoint, value: message.value }, specPath, ctx);
      case "setFloating":
        return this.mutate("project.setFloating", { endpoint: message.endpoint, floating: message.floating }, specPath, ctx);
      case "smartConnect":
        return this.mutate("project.smartConnect", {}, specPath, ctx);
      case "undo":
      case "redo":
        await this.moveHistory(message.type, ctx);
        break;
      case "exportDiagram":
        await this.exportDiagram(message);
        break;
      case "exportReviewPack":
        await this.exportReviewPack(message.payload);
        break;
      case "toggleTheme":
        if (message.theme === "light" || message.theme === "dark") await this.toggleTheme(message.theme);
        break;
      case "openYaml":
        await this.openSpecYaml();
        break;
      case "toggleBundle":
        await this.refresh(message.bundleBuses, ctx);
        break;
      case "runVerilator":
        await this.runVerilator(ctx);
        break;
      case "applyQuickFix": {
        if (!ctx && this.reportReadonly()) break;
        const finding = state?.drcFindings.find((item) => item.endpoint === message.endpoint
          && (!message.ruleId || item.ruleId === message.ruleId));
        const fix = finding && quickFixesFor(finding).find((item) => item.action === message.action);
        if (!specPath || !finding || !fix) throw new Error("The diagnostic is no longer available.");
        await this.applyQuickFix({ projectPath: specPath, finding, fix, ctx });
        break;
      }
      case "toggleLanguage":
        if (message.language === "en" || message.language === "zh") await this.switchLanguage(message.language);
        break;
    }
  }

  dispose(): void {
    this.disposed = true;
    for (const timer of this.textTimers.values()) clearTimeout(timer);
    this.textTimers.clear();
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
    this.primaryView.dispose();
    for (const view of this.smartViews.values()) view.dispose();
    this.previews.dispose();
    this.decoration.dispose();
  }
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
