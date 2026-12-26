import { randomUUID } from "node:crypto";
import { realpath, stat } from "node:fs/promises";
import { basename, dirname, relative, isAbsolute, sep } from "node:path";
import * as vscode from "vscode";
import { logicalDraftPath } from "./sessionStore";
import type { Candidate, Doc, Intent, ScanProgress, ScanResult, SessionContext, SmartSession, Target } from "./types";
import type { RpcClient } from "./rpcClient";
import type { LaunchCommand } from "./backendResolver";

const supported = /(?:\.(?:v|sv|vh|svh|f|rtlis|ldrit)|\.(?:soc|composer|stitch)\.yaml|^soc_top\.yaml)$/i;
const canAddFile = /\.(?:v|sv|vh|svh|f)$/i;
const limits = { files: 10_000, bytes: 256 * 1024 * 1024, depth: 64 };

export async function normalizeTargets(
  clicked?: vscode.Uri, selected?: readonly vscode.Uri[], token?: vscode.CancellationToken, adding = false,
): Promise<{ targets: Target[]; skipped: string[] }> {
  const selection = selected?.length ? [...selected] : clicked ? [clicked] : [];
  const anchor = selection.findIndex((uri) => uri.scheme === clicked?.scheme && uri.fsPath === clicked?.fsPath);
  if (anchor > 0) selection.unshift(...selection.splice(anchor, 1));
  const found = new Map<string, Target>();
  const skipped: string[] = [];
  for (const uri of selection) {
    if (token?.isCancellationRequested) break;
    if (uri.scheme !== "file") {
      skipped.push(`${uri.toString()} is outside the local filesystem`);
      continue;
    }
    try {
      const path = await realpath(uri.fsPath);
      const info = await stat(path);
      const matches = adding ? canAddFile : supported;
      if (info.isDirectory() || (info.isFile() && (matches.test(basename(path)) || matches.test(basename(uri.fsPath))))) {
        found.set(path, { path, kind: info.isDirectory() ? "folder" : "file", explicit: true });
      } else {
        skipped.push(`${uri.fsPath} is unsupported`);
      }
    } catch {
      skipped.push(`${uri.fsPath} is unavailable`);
    }
  }
  return { targets: [...found.values()], skipped };
}

export function candidateItems(candidates: Candidate[]): (vscode.QuickPickItem & { candidate: Candidate })[] {
  return candidates.map((candidate) => ({
    label: candidate.top ?? basename(candidate.path),
    description: `${candidate.children} child instances · ${candidate.unresolved} unresolved`,
    detail: `${candidate.path}${candidate.line ? `:${candidate.line}` : ""} · ${candidate.reasons.join(" · ")}`,
    candidate,
  }));
}

function directory(target: Target): string {
  return target.kind === "folder" ? target.path : dirname(target.path);
}

export interface AddTarget {
  ctx: SessionContext;
  doc: Doc;
  title: string;
  instanceCount: number;
}

interface SmartOpenHost {
  createScanClient(resource: vscode.Uri, progress: (value: ScanProgress) => void): RpcClient;
  publishOpenProgress(progress: ScanProgress): void;
  finishOpenProgress(scanId: string): void;
  getAddTarget(): AddTarget | undefined;
  acceptSmart(
    result: SmartSession, draftPath: string, add?: AddTarget, token?: vscode.CancellationToken, launch?: LaunchCommand,
  ): Promise<void>;
}

export class SmartOpen implements vscode.Disposable {
  private scan?: { id: string; cancel: () => void };

  constructor(private readonly host: SmartOpenHost) {}

  cancel(id: string): void {
    if (this.scan?.id === id) this.scan.cancel();
  }

  dispose(): void {
    this.scan?.cancel();
  }

  async open(clicked?: vscode.Uri, selected?: vscode.Uri[], adding = false): Promise<void> {
    if (vscode.workspace.isTrusted === false) throw new Error("Trust the workspace to scan RTL with SoC Composer.");
    let add = this.host.getAddTarget();
    if (adding && !add) throw new Error("Open an editable SoC Composer canvas to add targets.");
    if (!clicked && !selected?.length) {
      const uri = vscode.window.activeTextEditor?.document.uri;
      if (!adding && uri?.scheme === "file" && supported.test(basename(uri.fsPath))) {
        clicked = uri;
      } else {
        const choice = await vscode.window.showQuickPick(["Select Files", "Select Folders"], { title: "Open with SoC Composer" });
        if (!choice) return;
        selected = await this.pickTargets(choice === "Select Folders");
        if (!selected?.length) return;
      }
    }

    const capturedAdd = add;
    this.scan?.cancel();
    const id = randomUUID();
    const cancel = new vscode.CancellationTokenSource();
    this.scan = { id, cancel: () => cancel.cancel() };
    let retry: "Select .f" | "Add Search Path" | undefined;
    let baseUri: vscode.Uri | undefined;
    try {
      await vscode.window.withProgress({
        location: vscode.ProgressLocation.Notification, title: "SoC Composer", cancellable: true,
      }, async (progress, token) => {
        const bridge = token.onCancellationRequested(() => cancel.cancel());
        if (token.isCancellationRequested) cancel.cancel();
        let client: RpcClient | undefined;
        const stop = cancel.token.onCancellationRequested(() => client?.dispose());
        const current = () => this.scan?.id === id && !cancel.token.isCancellationRequested;
        const report = (value: ScanProgress) => {
          if (!current() || value.scanId !== id) return;
          const phase = { walk: "Scanning files", parse: "Parsing units", elaborate: "Building hierarchy" }[value.phase];
          progress.report({ message: `${phase} · ${value.done}${value.total === undefined ? "" : `/${value.total}`}` });
          this.host.publishOpenProgress(value);
        };
        try {
          report({ scanId: id, phase: "walk", done: 0 });
          const { targets, skipped } = await normalizeTargets(clicked, selected, cancel.token, adding);
          if (!current()) return;
          if (skipped.length) void vscode.window.showWarningMessage(skipped.join("\n"));
          if (!targets.length || !await this.confirmDiskInputs(targets, cancel.token) || !current()) return;
          baseUri = vscode.Uri.file(directory(targets[0]));
          client = this.host.createScanClient(vscode.Uri.file(targets[0].path), report);
          const scan = await client.request("workspace.inspectTargets", { scanId: id, targets, limits });
          if (!current()) return;
          if (scan.scanId !== id) throw new Error("The backend answered for a different scan. Retry Smart Open.");
          if (scan.intent === "empty") {
            const scanned = [...new Set(targets.map(directory))].join("\n");
            const detail = scan.issues.map((issue) => issue.message).join("\n");
            const choice = await vscode.window.showQuickPick(["Select .f", "Add Search Path"] as const, {
              title: "No usable design found", placeHolder: [scanned, detail].filter(Boolean).join(" · "),
            }, cancel.token);
            if (current() && (choice === "Select .f" || choice === "Add Search Path")) retry = choice;
            return;
          }
          const selection = await this.select(scan, cancel.token);
          if (!selection || !current()) return;
          add = adding ? capturedAdd : undefined;
          if (!adding && capturedAdd && selection.intent === "leaf") {
            const choice = await vscode.window.showQuickPick([
              `Add to ${capturedAdd.title}`, "Open as New Composition",
            ], { title: "Open RTL IP" }, cancel.token);
            if (!choice || !current()) return;
            if (choice === `Add to ${capturedAdd.title}`) add = capturedAdd;
          }
          const draftPath = logicalDraftPath(baseUri.fsPath);
          const result = await client.request("project.openSmart", {
            scanId: id, fingerprint: scan.fingerprint, intent: selection.intent, candidateIds: selection.ids,
            draftPath, bundleBuses: add?.doc.bundleBuses
              ?? vscode.workspace.getConfiguration("socComposer", baseUri).get<boolean>("bundleBuses", true),
            ...(add && { addTo: add.doc }),
          });
          if (!current()) return;
          if (add) {
            const added = Math.max(0, result.state.nodes.filter((node) => node.kind === "ip").length - add.instanceCount);
            const unresolved = selection.candidates.reduce((sum, candidate) => sum + candidate.unresolved, 0);
            const conflicts = result.issues.filter((issue) => issue.severity === "error").length;
            const choice = await vscode.window.showQuickPick(["Add Targets"], {
              title: `Review Add to ${add.title}`,
              placeHolder: `${added} new · ${Math.max(0, selection.ids.length - added)} reused · ${conflicts} conflicts · ${unresolved} unresolved`,
            }, cancel.token);
            if (!choice || !current()) return;
          }
          await this.host.acceptSmart(result, draftPath, add, cancel.token, client.verifiedLaunch);
        } catch (error) {
          if (current()) throw error;
        } finally {
          stop.dispose();
          bridge.dispose();
          client?.dispose();
        }
      });
    } finally {
      if (this.scan?.id === id) {
        this.scan = undefined;
        this.host.finishOpenProgress(id);
      }
      cancel.dispose();
    }
    if (retry) {
      const extra = await this.pickTargets(retry === "Add Search Path", baseUri, retry === "Select .f");
      if (extra?.length) {
        const original = selected?.length ? selected : clicked ? [clicked] : [];
        await this.open(clicked, retry === "Add Search Path" ? [...original, ...extra] : extra, adding);
      }
    }
  }

  private async select(scan: ScanResult, token: vscode.CancellationToken): Promise<{
    intent: Intent; ids: string[]; candidates: Candidate[];
  } | undefined> {
    if (scan.intent !== "choose" && scan.intent !== "empty" && !scan.truncated) {
      const candidates = scan.candidates.filter((candidate) => scan.selectedIds.includes(candidate.id));
      return { intent: scan.intent, ids: scan.selectedIds, candidates };
    }
    if (!scan.candidates.length) throw new Error("The scan did not find a complete candidate. Select a .f or a smaller folder.");
    const chosen = await vscode.window.showQuickPick(candidateItems(scan.candidates), {
      title: scan.truncated ? "Scan reached its limit · Select a candidate" : "Select a SoC Composer design",
      placeHolder: "Choose a design, or select compatible RTL candidates to combine",
      canPickMany: true, matchOnDescription: true, matchOnDetail: true,
    }, token);
    if (!chosen?.length) return;
    const candidates = chosen.map((item) => item.candidate);
    if (candidates.length > 1 && candidates.some((candidate) => candidate.kind === "project" || candidate.kind === "header")) {
      throw new Error("Choose one project or header, or select only RTL candidates to combine.");
    }
    return { intent: candidates.length === 1 ? candidates[0].kind : "composition",
      ids: candidates.map((candidate) => candidate.id), candidates };
  }

  private async confirmDiskInputs(targets: Target[], token: vscode.CancellationToken): Promise<boolean> {
    const dirty = vscode.workspace.textDocuments.filter((document) => document.isDirty && document.uri.scheme === "file"
      && supported.test(basename(document.uri.fsPath))
      && targets.some((target) => {
        if (target.path === document.uri.fsPath) return true;
        const rel = relative(directory(target), document.uri.fsPath);
        return rel !== ".." && !rel.startsWith(`..${sep}`) && !isAbsolute(rel);
      }));
    if (!dirty.length) return true;
    // Existing project text overlays are loaded separately by the host after classification.
    const choice = await vscode.window.showQuickPick(["Use Saved RTL", "Save and Scan"], {
      title: "Selected design has unsaved files", placeHolder: dirty.map((document) => basename(document.uri.fsPath)).join(", "),
    }, token);
    if (!choice || token.isCancellationRequested) return false;
    if (choice === "Save and Scan") {
      for (const document of dirty) {
        if (token.isCancellationRequested || !await document.save()) return false;
      }
    }
    return true;
  }

  private pickTargets(folders: boolean, defaultUri?: vscode.Uri, filelistOnly = false): Thenable<vscode.Uri[] | undefined> {
    return vscode.window.showOpenDialog({
      title: folders ? "Select RTL Folders" : "Select SoC Composer Inputs", defaultUri,
      canSelectFiles: !folders, canSelectFolders: folders, canSelectMany: true,
      filters: filelistOnly ? { Filelists: ["f"] } : { "RTL and Projects": ["v", "sv", "vh", "svh", "f", "yaml", "rtlis", "ldrit"] },
    });
  }
}
