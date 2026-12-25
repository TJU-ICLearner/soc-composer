import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { access, stat } from "node:fs/promises";
import { constants } from "node:fs";
import { delimiter, dirname, isAbsolute, join, resolve } from "node:path";
import { createInterface } from "node:readline";
import type { RpcMethods, RpcRequest } from "./types";

export interface LaunchCommand {
  executable: string;
  args: string[];
}

interface RpcClientOptions {
  cwd: string;
  projectDirectory?: string;
  pythonPath?: string;
  command?: LaunchCommand;
  timeoutMs?: number;
  log?: (message: string) => void;
}

interface PendingRequest {
  method: string;
  resolve: (result: unknown) => void;
  reject: (error: Error) => void;
  timer: NodeJS.Timeout;
}

export class RpcError extends Error {
  constructor(readonly code: number, message: string, readonly data?: unknown) {
    super(message);
    this.name = "RpcError";
  }
}

async function executableExists(path: string): Promise<boolean> {
  try {
    await access(path, constants.X_OK);
    return (await stat(path)).isFile();
  } catch {
    return false;
  }
}

export async function resolvePython(
  cwd: string,
  pythonPath = "",
  env = process.env,
  projectDirectory = cwd,
): Promise<LaunchCommand> {
  const configured = pythonPath.trim();
  if (configured) {
    const executable = !isAbsolute(configured) && /[\\/]/.test(configured)
      ? resolve(cwd, configured)
      : configured;
    return { executable, args: [] };
  }

  const windows = process.platform === "win32";
  const python = windows ? join("Scripts", "python.exe") : join("bin", "python");
  const searched = new Set<string>();
  for (const start of [projectDirectory, cwd]) {
    let directory = resolve(start);
    for (let depth = 0; depth <= 4; depth++) {
      const venv = join(directory, ".venv", python);
      if (!searched.has(venv) && await executableExists(venv)) {
        return { executable: venv, args: [] };
      }
      searched.add(venv);
      const parent = dirname(directory);
      if (parent === directory) break;
      directory = parent;
    }
  }
  const candidates = (env.PATH ?? "").split(delimiter).filter(Boolean);
  for (const name of ["rtl-studio", "uv"]) {
    for (const directory of candidates) {
      const executable = join(directory, name + (windows ? ".exe" : ""));
      if (await executableExists(executable)) {
        return { executable, args: name === "rtl-studio" ? ["serve-rpc"] : ["run", "python"] };
      }
    }
  }
  return { executable: "python3", args: [] };
}

export class RpcClient {
  private child?: ChildProcessWithoutNullStreams;
  private starting?: Promise<ChildProcessWithoutNullStreams>;
  private readonly pending = new Map<number, PendingRequest>();
  private nextId = 1;
  private disposed = false;

  constructor(private readonly options: RpcClientOptions) {}

  async request<M extends keyof RpcMethods>(
    method: M,
    params: RpcMethods[M]["params"],
    timeoutMs = this.options.timeoutMs ?? 30_000,
  ): Promise<RpcMethods[M]["result"]> {
    if (this.disposed) {
      throw new Error("SoC Composer RPC is disposed.");
    }
    const child = await this.getChild();
    if (this.disposed || child !== this.child) {
      throw new Error("SoC Composer backend is disconnected.");
    }
    const id = this.nextId++;
    const request: RpcRequest<M> = { jsonrpc: "2.0", id, method, params };
    const line = JSON.stringify(request) + "\n";
    return new Promise<RpcMethods[M]["result"]>((resolveRequest, rejectRequest) => {
      const timer = setTimeout(() => {
        this.stopChild(child, new Error(`SoC Composer backend timed out during ${method}.`));
      }, timeoutMs);
      this.pending.set(id, {
        method,
        resolve: (result) => resolveRequest(result as RpcMethods[M]["result"]),
        reject: rejectRequest,
        timer,
      });
      child.stdin.write(line, "utf8", (error) => {
        if (error) {
          this.stopChild(child, error);
        }
      });
    });
  }

  dispose(): void {
    this.disposed = true;
    if (this.child) {
      this.stopChild(this.child, new Error("SoC Composer RPC was disposed."));
    }
  }

  private getChild(): Promise<ChildProcessWithoutNullStreams> {
    if (this.child) {
      return Promise.resolve(this.child);
    }
    this.starting ??= this.start().finally(() => {
      this.starting = undefined;
    });
    return this.starting;
  }

  private async start(): Promise<ChildProcessWithoutNullStreams> {
    const { cwd, projectDirectory, pythonPath, command, log } = this.options;
    const launch = command ?? await resolvePython(cwd, pythonPath, process.env, projectDirectory);
    const args = command || launch.args[0] === "serve-rpc"
      ? launch.args : [...launch.args, "-m", "rtl_studio.server.rpc_server"];
    const env: NodeJS.ProcessEnv = { ...process.env, PYTHONUNBUFFERED: "1" };
    const sourceDirectory = join(cwd, "src");
    const source = await stat(sourceDirectory).catch(() => undefined);
    if (source?.isDirectory()) {
      env.PYTHONPATH = [sourceDirectory, env.PYTHONPATH].filter(Boolean).join(delimiter);
    }
    if (this.disposed) {
      throw new Error("SoC Composer RPC was disposed.");
    }

    const child = spawn(launch.executable, args, { cwd, env, stdio: "pipe", windowsHide: true });
    this.child = child;
    const lines = createInterface({ input: child.stdout, crlfDelay: Infinity });
    lines.on("line", (line) => {
      if (child === this.child) {
        this.receive(line);
      }
    });
    child.stderr.setEncoding("utf8").on("data", (chunk: string) => log?.(chunk));
    child.stdin.on("error", (error) => this.stopChild(child, error));
    child.on("error", (error) => this.stopChild(child, error));
    child.once("close", (code, signal) => {
      lines.close();
      this.stopChild(child, new Error(`SoC Composer backend exited (${signal ?? code ?? "unknown status"}).`));
    });
    return child;
  }

  private receive(line: string): void {
    if (!line.trim()) {
      return;
    }
    let response: unknown;
    try {
      response = JSON.parse(line);
    } catch {
      this.options.log?.("SoC Composer backend sent an invalid JSON line.\n");
      return;
    }
    if (!response || typeof response !== "object" || !("id" in response) || typeof response.id !== "number") {
      return;
    }
    const pending = this.pending.get(response.id);
    if (!pending) {
      return;
    }
    this.pending.delete(response.id);
    clearTimeout(pending.timer);

    if ("jsonrpc" in response && response.jsonrpc === "2.0") {
      if ("error" in response && response.error && typeof response.error === "object") {
        const { code, message, data } = response.error as Record<string, unknown>;
        if (typeof code === "number" && typeof message === "string") {
          pending.reject(new RpcError(code, message, data));
          return;
        }
      } else if ("result" in response) {
        pending.resolve(response.result);
        return;
      }
    }
    pending.reject(new Error(`Invalid SoC Composer RPC response for ${pending.method}.`));
  }

  private stopChild(child: ChildProcessWithoutNullStreams, error: Error): void {
    if (this.child !== child) {
      return;
    }
    this.child = undefined;
    if (!this.disposed) {
      this.options.log?.(`${error.message}\n`);
    }
    for (const pending of this.pending.values()) {
      clearTimeout(pending.timer);
      pending.reject(error);
    }
    this.pending.clear();
    child.stdin.end();
    if (child.exitCode === null && child.signalCode === null) {
      const timer = setTimeout(() => child.kill(), 1_000);
      timer.unref();
      child.once("close", () => clearTimeout(timer));
    }
  }
}
