import { constants } from "node:fs";
import { access, stat } from "node:fs/promises";
import { delimiter, dirname, isAbsolute, join, resolve } from "node:path";

export interface LaunchCommand {
  executable: string;
  args: string[];
}

export interface ManagedRuntimeLocation {
  globalStoragePath: string;
  extVersion: string;
}

const moduleArgs = ["-m", "rtl_studio.server.rpc_server"];

export function configuredBackend(pythonPath: string, relativeTo: string): LaunchCommand {
  const python = pythonPath.trim();
  const executable = !isAbsolute(python) && /[\\/]/.test(python) ? resolve(relativeTo, python) : python;
  return { executable, args: moduleArgs };
}

export function venvPythonPath(venvDirectory: string): string {
  return process.platform === "win32" ? join(venvDirectory, "Scripts", "python.exe") : join(venvDirectory, "bin", "python");
}

export function managedPythonPath(globalStoragePath: string, extVersion: string): string {
  if (!extVersion || extVersion === "." || extVersion === ".." || /[\\/:]/.test(extVersion)) {
    throw new Error("Invalid SoC Composer extension version.");
  }
  return venvPythonPath(join(globalStoragePath, "runtime", extVersion, "venv"));
}

export async function executableExists(path: string): Promise<boolean> {
  try {
    await access(path, constants.X_OK);
    return (await stat(path)).isFile();
  } catch {
    return false;
  }
}

export async function* backendCandidates(
  runtimeDirectory: string, env = process.env, managedRuntime?: ManagedRuntimeLocation,
): AsyncGenerator<LaunchCommand> {
  const windows = process.platform === "win32";
  if (managedRuntime) {
    const { globalStoragePath, extVersion } = managedRuntime;
    const executable = managedPythonPath(globalStoragePath, extVersion);
    if (await executableExists(executable)) yield configuredBackend(executable, runtimeDirectory);
  }
  for (let directory = resolve(runtimeDirectory), depth = 0; depth <= 4; depth++) {
    const executable = venvPythonPath(join(directory, ".venv"));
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
