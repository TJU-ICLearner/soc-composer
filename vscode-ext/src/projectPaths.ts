import { randomUUID } from "node:crypto";
import { link, mkdir, open, readFile, rename, rm, stat } from "node:fs/promises";
import { basename, dirname, join } from "node:path";
import * as vscode from "vscode";

export const PROJECT_GLOB = "**/{*.soc.yaml,*.composer.yaml,*.stitch.yaml,soc_top.yaml,*.rtlis,*.ldrit}";
export const FILELIST_GLOB = "**/*.f";

export function isProjectUri(uri?: vscode.Uri): boolean {
  return uri?.scheme === "file" && /(?:\.(?:soc|composer|stitch)\.yaml|^soc_top\.yaml|\.rtlis|\.ldrit)$/i.test(basename(uri.fsPath));
}

export function workspaceRoot(uri?: vscode.Uri): string | undefined {
  if (uri) {
    return vscode.workspace.getWorkspaceFolder(uri)?.uri.fsPath;
  }
  return vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
}

export function isRtlWrapperUri(uri?: vscode.Uri): uri is vscode.Uri {
  return uri?.scheme === "file" && /\.(?:v|sv)$/i.test(uri.fsPath);
}

export function isMissing(error: unknown): boolean {
  return (error as NodeJS.ErrnoException)?.code === "ENOENT";
}

export async function writeTextAtomically(
  path: string,
  text: string | Uint8Array,
  expectedText?: string,
  beforePublish?: () => void | Promise<void>,
): Promise<void> {
  const mode = await stat(path).then((info) => info.mode, (error) => {
    if (!isMissing(error)) throw error;
    return undefined;
  });
  const directory = dirname(path);
  await mkdir(directory, { recursive: true });
  const temporary = join(directory, `.${basename(path)}.${randomUUID()}.tmp`);
  const file = await open(temporary, "wx", mode);
  try {
    try {
      if (mode !== undefined) await file.chmod(mode & 0o777);
      await file.writeFile(text, "utf8");
      await file.sync();
    } finally {
      await file.close();
    }
    if (expectedText === undefined) {
      // Publish a complete file only if the destination is still missing.
      await beforePublish?.();
      await link(temporary, path);
    } else {
      if (await readFile(path, "utf8") !== expectedText) {
        throw new Error(`${basename(path)} changed on disk. Retry the canvas action.`);
      }
      await beforePublish?.();
      await rename(temporary, path);
    }
  } finally {
    await rm(temporary, { force: true });
  }
}
