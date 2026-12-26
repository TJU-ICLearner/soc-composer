import { randomUUID } from "node:crypto";
import { lstat, readFile, realpath } from "node:fs/promises";
import { basename, dirname, isAbsolute, resolve } from "node:path";
import * as vscode from "vscode";
import { isMissing, writeTextAtomically } from "./projectPaths";
import type { Doc, SessionContext, Snapshot } from "./types";

export const PREVIEW_SCHEME = "soc-composer-preview";

export function sameContext(left: SessionContext | undefined, right: SessionContext | undefined): boolean {
  return Boolean(left && right && left.sessionId === right.sessionId && left.revision === right.revision
    && Array.isArray(left.instancePath) && left.instancePath.length === right.instancePath.length
    && left.instancePath.every((part, index) => part === right.instancePath[index]));
}

export function logicalDraftPath(directory: string): string {
  // This path is only the base for backend relative references.
  return resolve(directory, `.soc-composer-${randomUUID()}.soc.yaml`);
}

export class PreviewStore implements vscode.TextDocumentContentProvider, vscode.Disposable {
  private readonly change = new vscode.EventEmitter<vscode.Uri>();
  readonly onDidChange = this.change.event;
  private readonly content = new Map<string, string>();

  update(sessionId: string, path: string, text: string): vscode.Uri {
    const uri = vscode.Uri.from({ scheme: PREVIEW_SCHEME, path: `/${sessionId}/${basename(path)}` });
    const key = uri.toString();
    if (this.content.get(key) !== text) {
      this.content.set(key, text);
      this.change.fire(uri);
    }
    return uri;
  }

  provideTextDocumentContent(uri: vscode.Uri): string {
    return this.content.get(uri.toString()) ?? "";
  }

  dispose(): void {
    this.change.dispose();
    this.content.clear();
  }
}

export async function rejectExisting(path: string): Promise<void> {
  const present = await lstat(path).then(() => true, (error: unknown) => {
    if (!isMissing(error)) throw error;
    return false;
  });
  if (present) throw new Error(`Choose a new filename. ${basename(path)} already exists.`);
}

export async function saveDraftAs(
  uri: vscode.Uri,
  doc: Doc,
  prepare: (destination: string) => Promise<Snapshot & { outputPath: string }>,
): Promise<{ result: Snapshot & { outputPath: string }; destination: string }> {
  if (uri.scheme !== "file" || !/\.soc\.yaml$/i.test(uri.fsPath)) {
    throw new Error("Choose a new local filename ending in .soc.yaml.");
  }
  const directory = await realpath(dirname(uri.fsPath));
  const destination = resolve(directory, basename(uri.fsPath));
  await rejectExisting(destination);
  const result = await prepare(destination);
  if (!result.yamlText || result.state.protocolVersion !== 2 || resolve(result.state.yamlPath) !== destination
    || !Array.isArray(result.inputPaths) || !result.outputPath || !isAbsolute(result.outputPath)
    || resolve(directory, result.state.wrapperPath) !== resolve(result.outputPath)) {
    throw new Error("The backend returned an invalid Save As snapshot.");
  }
  const outputDir = await realpath(dirname(result.outputPath)).catch((error: unknown) => {
    if (isMissing(error)) return dirname(result.outputPath);
    throw error;
  });
  const output = resolve(outputDir, basename(result.outputPath));
  const inputs = await Promise.all(result.inputPaths.map((path) => realpath(resolve(directory, path))
    .catch((error: unknown) => { if (isMissing(error)) return resolve(directory, path); throw error; })));
  if (output === destination || inputs.includes(destination) || inputs.includes(output)
    || destination === doc.filePath || output === doc.filePath || !/\.(?:v|sv)$/i.test(output)) {
    throw new Error("Save As would overlap a project input or its RTL output.");
  }
  await rejectExisting(output);
  await writeTextAtomically(destination, result.yamlText);
  return { result, destination };
}

export interface ManagedOutput {
  path: string;
  device: number;
  inode: number;
  text: string;
}

export async function readOutput(path: string): Promise<ManagedOutput> {
  const info = await lstat(path);
  if (!info.isFile() || info.nlink !== 1 || await realpath(path) !== path) {
    throw new Error("The RTL output must be a local file with no aliases.");
  }
  return { path, device: info.dev, inode: info.ino, text: await readFile(path, "utf8") };
}

export async function assertManagedOutput(expected: ManagedOutput): Promise<void> {
  const actual = await readOutput(expected.path);
  if (actual.device !== expected.device || actual.inode !== expected.inode || actual.text !== expected.text) {
    throw new Error("The RTL output changed outside SoC Composer. Review the preview before publishing.");
  }
}
