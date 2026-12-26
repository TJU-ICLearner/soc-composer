import { execFile as nodeExecFile, type ChildProcess, type ExecFileException, type ExecFileOptionsWithStringEncoding } from "node:child_process";
import { renameSync } from "node:fs";
import { mkdir, mkdtemp, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { devNull } from "node:os";
import { dirname, join, resolve } from "node:path";
import type { CancellationToken, OutputChannel } from "vscode";
import { configuredBackend, executableExists, managedPythonPath, venvPythonPath, type ManagedRuntimeLocation } from "./backendResolver";
import { RpcClient } from "./rpcClient";

export { managedPythonPath } from "./backendResolver";

type Installer = "uv" | "python3";
type ExecFile = (executable: string, args: string[], options: ExecFileOptionsWithStringEncoding,
  callback: (error: ExecFileException | null, stdout: string, stderr: string) => void) => ChildProcess;

interface BootstrapOptions extends ManagedRuntimeLocation {
  extensionPath: string;
  output: OutputChannel;
  forceReinstall?: boolean;
  token?: CancellationToken;
  execFile?: ExecFile;
}

const installerMarker = ".soc-composer-installer";
const pythonVersionCheck = "import sys; raise SystemExit(not ((3, 12) <= sys.version_info[:2] < (3, 14)))";

export async function bootstrapManagedBackend(options: BootstrapOptions): Promise<{ pythonPath: string; installer: Installer }> {
  const { extensionPath, extVersion, forceReinstall, globalStoragePath, output, token, execFile = nodeExecFile } = options;
  const pythonPath = managedPythonPath(resolve(globalStoragePath), extVersion);
  const venv = dirname(dirname(pythonPath));
  const runtimeDirectory = dirname(venv);
  const controller = new AbortController();
  const { signal } = controller;
  const cancel = () => controller.abort(new Error("SoC Composer backend setup was cancelled."));
  const cancellation = token?.onCancellationRequested(cancel);
  if (token?.isCancellationRequested) cancel();

  const verify = (python: string) => RpcClient.verifyBackend(configuredBackend(python, runtimeDirectory),
    runtimeDirectory, signal, (message) => output.append(message));

  // Installer configuration must not redirect writes to user environments. Network/proxy settings still apply.
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
    !/^(?:PIP_|UV_|PYTHON|VIRTUAL_ENV$|CONDA_PREFIX$|__PYVENV_LAUNCHER__$)/i.test(key)));
  Object.assign(env, {
    PIP_CONFIG_FILE: devNull,
    UV_CACHE_DIR: join(dirname(runtimeDirectory), "cache"),
    UV_PYTHON_INSTALL_DIR: join(dirname(runtimeDirectory), "python"),
  });
  const run = (executable: string, args: string[]) => {
    signal.throwIfAborted();
    output.appendLine(`[SoC Composer] ${executable} ${args.join(" ")}`);
    return new Promise<void>((resolveCommand, reject) => {
      const stop = () => child.kill("SIGKILL");
      const child = execFile(executable, args, {
        cwd: runtimeDirectory, env, encoding: "utf8", windowsHide: true, timeout: 300_000, killSignal: "SIGKILL",
      }, (error, stdout, stderr) => {
        signal.removeEventListener("abort", stop);
        if (stdout) output.append(stdout);
        if (stderr) output.append(stderr);
        if (signal.aborted) reject(signal.reason);
        else if (error) reject(error);
        else resolveCommand();
      });
      signal.addEventListener("abort", stop, { once: true });
      if (signal.aborted) stop();
    });
  };

  let staging: string | undefined;
  let preserveBackup = false;
  try {
    signal.throwIfAborted();
    if (!forceReinstall && await executableExists(pythonPath)) {
      try {
        const installer = (await readFile(join(venv, installerMarker), "utf8")).trim();
        if (installer !== "uv" && installer !== "python3") throw new Error("Missing installer information.");
        await verify(pythonPath);
        signal.throwIfAborted();
        return { pythonPath, installer };
      } catch (error) {
        signal.throwIfAborted();
        output.appendLine(`[SoC Composer] Rebuilding the managed backend. ${String(error)}`);
      }
    }

    const bundle = resolve(extensionPath, "resources", "backend");
    const entries = await readdir(bundle, { withFileTypes: true }).catch((error: NodeJS.ErrnoException) => {
      if (error.code === "ENOENT") return [];
      throw error;
    });
    const wheels = entries.filter((entry) => entry.isFile() && /^rtl_studio-.+\.whl$/.test(entry.name));
    if (wheels.length !== 1 || !entries.some((entry) => entry.isFile() && entry.name === "requirements.txt")) {
      throw new Error("The bundled SoC Composer wheel or requirements.txt is missing. Reinstall the SoC Composer extension.");
    }
    const dependencies = [join(bundle, wheels[0].name), "-r", join(bundle, "requirements.txt")];

    await mkdir(runtimeDirectory, { recursive: true });
    staging = await mkdtemp(join(runtimeDirectory, "install-"));
    const stagedVenv = join(staging, "venv.tmp");
    const stagedPython = venvPythonPath(stagedVenv);
    let installer: Installer = "uv";
    try {
      await run("uv", ["venv", "--no-project", "--no-config", "--relocatable", "--python", ">=3.12,<3.14", stagedVenv]);
    } catch (error) {
      if ((error as ExecFileException).code !== "ENOENT") throw error;
      installer = "python3";
    }
    if (installer === "uv") {
      await run("uv", ["pip", "install", "--no-config", "--python", stagedPython, ...dependencies]);
    } else {
      const candidates = ["python3", "python3.12", "python3.13"];
      if (process.platform === "win32") candidates.push("python");
      let systemPython: string | undefined;
      for (const candidate of candidates) {
        try {
          await run(candidate, ["-I", "-c", pythonVersionCheck]);
          systemPython = candidate;
          break;
        } catch {
          signal.throwIfAborted();
        }
      }
      if (!systemPython) throw new Error("Install uv or Python 3.12 or 3.13, then run Setup / Repair Python Backend again.");
      await run(systemPython, ["-I", "-m", "venv", stagedVenv]);
      await run(stagedPython, ["-I", "-m", "pip", "--isolated", "--disable-pip-version-check", "install", ...dependencies]);
    }

    await verify(stagedPython);
    await writeFile(join(stagedVenv, installerMarker), `${installer}\n`);
    signal.throwIfAborted();

    // Keep the old runtime available until the new one is ready. Each rename stays on the same filesystem.
    const backup = join(staging, "previous");
    let backedUp = false;
    try {
      renameSync(venv, backup);
      backedUp = true;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
    }
    try {
      renameSync(stagedVenv, venv);
    } catch (error) {
      if (backedUp) {
        try {
          renameSync(backup, venv);
        } catch (restoreError) {
          preserveBackup = true;
          output.appendLine(`[SoC Composer] The previous runtime is still at ${backup}. ${String(restoreError)}`);
        }
      }
      throw error;
    }
    output.appendLine(`[SoC Composer] Managed backend installed with ${installer}.`);
    return { pythonPath, installer };
  } finally {
    cancellation?.dispose();
    if (staging && !preserveBackup) await rm(staging, { recursive: true, force: true, maxRetries: 3 });
  }
}
