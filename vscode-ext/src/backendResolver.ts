import { constants } from "node:fs";
import { access, stat } from "node:fs/promises";
import { delimiter, dirname, isAbsolute, join, resolve } from "node:path";

export interface LaunchCommand {
  executable: string;
  args: string[];
}

const moduleArgs = ["-m", "rtl_studio.server.rpc_server"];

export function configuredBackend(pythonPath: string, relativeTo: string): LaunchCommand {
  const python = pythonPath.trim();
  const executable = !isAbsolute(python) && /[\\/]/.test(python) ? resolve(relativeTo, python) : python;
  return { executable, args: moduleArgs };
}

async function executableExists(path: string): Promise<boolean> {
  try {
    await access(path, constants.X_OK);
    return (await stat(path)).isFile();
  } catch {
    return false;
  }
}

export async function* backendCandidates(runtimeDirectory: string, env = process.env): AsyncGenerator<LaunchCommand> {
  const windows = process.platform === "win32";
  const venvPython = windows ? join("Scripts", "python.exe") : join("bin", "python");
  for (let directory = resolve(runtimeDirectory), depth = 0; depth <= 4; depth++) {
    const executable = join(directory, ".venv", venvPython);
    if (await executableExists(executable)) yield { executable, args: moduleArgs };
    const parent = dirname(directory);
    if (parent === directory) break;
    directory = parent;
  }
  const path = (env.PATH ?? "").split(delimiter).filter(isAbsolute);
  const names = windows ? ["rtl-studio", "python3", "python3.12", "python3.13", "python"] : ["rtl-studio", "python3", "python3.12", "python3.13"];
  for (const name of names) {
    for (const directory of new Set(path)) {
      const executable = join(directory, name + (windows ? ".exe" : ""));
      if (await executableExists(executable)) {
        yield { executable, args: name === "rtl-studio" ? ["serve-rpc"] : moduleArgs };
      }
    }
  }
}
