import { randomBytes } from "node:crypto";
import * as vscode from "vscode";
import type { CanvasMessage, HostMessage } from "./types";

export const CANVAS_VIEW_TYPE = "socComposer.canvas";

type PendingMessage = Extract<CanvasMessage, { type: "smartConnectResult" | "requestExportDiagram" | "openSearch" }>;

export class CanvasView implements vscode.Disposable {
  private panel?: vscode.WebviewPanel;
  private ready = false;
  private yamlPath?: string;
  private sessionId?: string;
  private progress?: Extract<CanvasMessage, { type: "openProgress" }>;
  private readonly pendingMessages: PendingMessage[] = [];
  private title = "SoC Composer";
  private subscriptions: vscode.Disposable[] = [];

  constructor(
    private readonly extensionUri: vscode.Uri,
    private readonly receive: (message: HostMessage) => void,
    private readonly onShow: () => void,
    private readonly onVisibilityChange: () => void,
    private readonly onClose: () => void,
  ) {}

  get isOpen(): boolean {
    return Boolean(this.panel?.visible ?? this.panel);
  }

  get isActive(): boolean {
    return this.panel?.active ?? false;
  }

  async open(preserveFocus = true): Promise<void> {
    if (this.panel) {
      this.panel.reveal(vscode.ViewColumn.Two, preserveFocus);
      return;
    }

    const assets = vscode.Uri.joinPath(this.extensionUri, "media", "canvas-ui", "assets");
    const panel = vscode.window.createWebviewPanel(
      CANVAS_VIEW_TYPE,
      this.title,
      { viewColumn: vscode.ViewColumn.Two, preserveFocus },
      { enableScripts: true, retainContextWhenHidden: true, localResourceRoots: [assets] },
    );
    this.panel = panel;
    this.subscriptions = [
      panel.onDidDispose(() => {
        this.panel = undefined;
        this.ready = false;
        this.pendingMessages.length = 0;
        this.disposeListeners();
        this.onClose();
      }),
      panel.onDidChangeViewState(({ webviewPanel }) => {
        if (webviewPanel.visible) {
          this.onShow();
        }
        this.onVisibilityChange();
      }),
      panel.webview.onDidReceiveMessage((message: HostMessage) => {
        const isReadyMessage = message?.type === "ready";
        if (isReadyMessage) this.ready = true;
        this.receive(message);
        if (isReadyMessage) {
          if (this.progress) this.post(this.progress);
          for (const pending of this.pendingMessages.splice(0)) this.post(pending);
        }
      }),
    ];
    const html = await this.renderHtml(panel.webview, assets);
    if (this.panel === panel) {
      panel.webview.html = html;
      this.onVisibilityChange();
    }
  }

  setTitle(title: string): void {
    this.title = title;
    if (this.panel) {
      this.panel.title = title;
    }
  }

  post(message: CanvasMessage): void {
    if (message.type === "state" && (message.state.yamlPath !== this.yamlPath || message.ctx.sessionId !== this.sessionId)) {
      this.yamlPath = message.state.yamlPath;
      this.sessionId = message.ctx.sessionId;
      this.pendingMessages.length = 0;
    }
    if (message.type === "openProgress") this.progress = message;
    if (!this.panel) return;
    if (this.ready) {
      void this.panel.webview.postMessage(message);
    } else if (message.type === "smartConnectResult" || message.type === "requestExportDiagram" || message.type === "openSearch") {
      this.pendingMessages.push(message);
    }
  }

  clearOpenProgress(scanId: string): void {
    if (this.progress?.scanId === scanId) this.progress = undefined;
  }

  private async renderHtml(webview: vscode.Webview, assets: vscode.Uri): Promise<string> {
    const script = vscode.Uri.joinPath(assets, "index.js");
    const style = vscode.Uri.joinPath(assets, "index.css");
    const assetStats = await Promise.allSettled([vscode.workspace.fs.stat(script), vscode.workspace.fs.stat(style)]);
    if (assetStats.some((result) => result.status === "rejected" || result.value.type !== vscode.FileType.File)) {
      return `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'">
<title>SoC Composer Canvas</title></head><body><main><h1>IP Canvas</h1>
<p>This extension build does not include the canvas assets.</p></main></body></html>`;
    }
    const nonce = randomBytes(24).toString("base64");
    return `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; script-src 'nonce-${nonce}'; style-src ${webview.cspSource}; style-src-attr 'unsafe-inline'; img-src ${webview.cspSource} data:; font-src ${webview.cspSource}">
<title>SoC Composer Canvas</title><link rel="stylesheet" href="${webview.asWebviewUri(style)}">
</head><body><div id="root"></div><script nonce="${nonce}" type="module" src="${webview.asWebviewUri(script)}"></script></body></html>`;
  }

  private disposeListeners(): void {
    for (const subscription of this.subscriptions.splice(0)) {
      subscription.dispose();
    }
  }

  dispose(): void {
    this.panel?.dispose();
    this.disposeListeners();
  }
}
