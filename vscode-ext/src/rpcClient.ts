import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { resolve } from "node:path";
import { createInterface } from "node:readline";
import { backendCandidates, configuredBackend, type LaunchCommand, type ManagedRuntimeLocation } from "./backendResolver";
import type { RpcMethods, RpcRequest, ScanProgress } from "./types";

interface RpcClientOptions {
  cwd: string;
  configuredPathBase?: string;
  allowFallback?: (executable: string, error: string) => Promise<boolean>;
  requireMethods?: (keyof RpcMethods)[];
  onScanProgress?: (progress: ScanProgress) => void;
  env?: NodeJS.ProcessEnv;
  handshakeTimeoutMs?: number;
  pythonPath?: string;
  command?: LaunchCommand;
  timeoutMs?: number;
  log?: (message: string) => void;
  preferredLaunch?: LaunchCommand;
  readOnlyScan?: boolean;
  verificationLaunch?: LaunchCommand;
}

interface BackendRuntime extends ManagedRuntimeLocation {
  recover: (configuredPathBase: string, failed: readonly string[]) => Promise<LaunchCommand | undefined>;
}

// Canvas clients use the extension directory as their launch cwd, including when scanning external RTL.
const backendRuntimes = new Map<string, BackendRuntime>();

export function registerBackendRuntime(extensionPath: string, runtime: BackendRuntime): { dispose(): void } {
  const key = resolve(extensionPath);
  backendRuntimes.set(key, runtime);
  return { dispose() { if (backendRuntimes.get(key) === runtime) backendRuntimes.delete(key); } };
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

export class BackendSetupRequiredError extends Error {
  constructor() {
    super("SoC Composer needs a compatible Python backend. Run Setup / Repair Python Backend to continue.");
  }
}

export class RpcClient {
  private child?: ChildProcessWithoutNullStreams;
  private childClosed?: Promise<void>;
  private starting?: Promise<ChildProcessWithoutNullStreams>;
  private readonly pending = new Map<number, PendingRequest>();
  private nextId = 1;
  private disposed = false;
  private launch?: LaunchCommand;

  connect(): Promise<void> {
    return this.getChild().then(() => undefined);
  }

  static async verifyBackend(
    command: LaunchCommand, cwd: string, signal: AbortSignal, log: (message: string) => void,
  ): Promise<void> {
    const client = new RpcClient({ cwd, log, verificationLaunch: command, handshakeTimeoutMs: 10_000,
      requireMethods: ["workspace.inspectTargets", "project.openSmart", "project.prepareSaveAs"] });
    const stop = () => client.dispose();
    signal.addEventListener("abort", stop, { once: true });
    try {
      signal.throwIfAborted();
      await client.connect();
    } finally {
      signal.removeEventListener("abort", stop);
      client.dispose();
      await client.childClosed;
    }
  }

  constructor(private readonly options: RpcClientOptions) {}

  get verifiedLaunch(): LaunchCommand | undefined {
    return this.launch;
  }

  async request<M extends keyof RpcMethods>(
    method: M,
    params: RpcMethods[M]["params"],
    timeoutMs = this.options.timeoutMs ?? 30_000,
  ): Promise<RpcMethods[M]["result"]> {
    if (this.disposed) {
      throw new Error("SoC Composer RPC is disposed.");
    }
    if (this.options.readOnlyScan && method !== "workspace.inspectTargets" && method !== "project.openSmart") {
      throw new Error("This backend connection is reserved for read-only Smart Open.");
    }
    const child = await this.getChild();
    return this.send(child, method, params, timeoutMs);
  }

  private send<M extends keyof RpcMethods>(
    child: ChildProcessWithoutNullStreams, method: M, params: RpcMethods[M]["params"], timeoutMs: number,
  ): Promise<RpcMethods[M]["result"]> {
    if (this.disposed) return Promise.reject(new Error("SoC Composer RPC was disposed."));
    if (child !== this.child) {
      return Promise.reject(new Error("SoC Composer backend is disconnected."));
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
    if (this.disposed) return Promise.reject(new Error("SoC Composer RPC is disposed."));
    if (this.starting) return this.starting;
    if (this.child) return Promise.resolve(this.child);
    this.starting ??= this.start().finally(() => {
      this.starting = undefined;
    });
    return this.starting;
  }

  private async start(): Promise<ChildProcessWithoutNullStreams> {
    const { command, cwd, configuredPathBase = cwd, log, pythonPath, requireMethods, verificationLaunch } = this.options;
    if (command) return this.spawn(command);
    const runtime = verificationLaunch ? undefined : backendRuntimes.get(resolve(cwd));
    const failed: string[] = [];
    const tryLaunch = async (launch: LaunchCommand): Promise<ChildProcessWithoutNullStreams | undefined> => {
      let stderr = "";
      const child = this.spawn(launch, (chunk) => { stderr = (stderr + chunk).slice(-2000); });
      const timeout = this.options.handshakeTimeoutMs ?? 3_000;
      try {
        let methods: string[] | undefined;
        try {
          const info = await this.send(child, "backend.capabilities", {}, timeout);
          if (info?.api !== 1 || info.canvas !== 2 || !info.pyslang || !info.backendVersion
            || !Array.isArray(info.methods) || info.methods.some((method) => typeof method !== "string")
            || !info.methods.includes("project.load")) {
            throw new Error("Incompatible SoC Composer backend capabilities.");
          }
          methods = info.methods;
        } catch (error) {
          if (runtime || verificationLaunch || !(error instanceof RpcError) || error.code !== -32601) throw error;
          const ping = await this.send(child, "ping", undefined, timeout);
          if (!ping?.ok || !ping.pyslang || !ping.version) throw new Error("Incompatible legacy backend.");
        }
        if (requireMethods?.some((method) => !methods?.includes(method))) {
          throw new Error("Backend lacks the required Smart Open methods.");
        }
        if (child !== this.child || this.disposed) throw new Error("SoC Composer RPC was disposed.");
        this.launch = launch;
        log?.(`[SoC Composer] Backend ready: ${launch.executable}\n`);
        return child;
      } catch (error) {
        const detail = stderr.trim() || (error instanceof Error ? error.message : String(error));
        failed.push(`${launch.executable}: ${detail}`);
        this.stopChild(child, new Error(detail));
      }
    };

    if (verificationLaunch) {
      const child = await tryLaunch(verificationLaunch);
      if (child) return child;
      throw new Error(`Managed backend capabilities check failed. ${failed.at(-1)}`);
    }

    const attempted = new Set<string>();
    const attempt = (launch: LaunchCommand) => {
      attempted.add(launch.executable);
      return tryLaunch(launch);
    };
    if (pythonPath?.trim()) {
      const configured = configuredBackend(pythonPath, configuredPathBase);
      const child = await attempt(configured);
      if (child) return child;
      if (this.disposed || (!runtime && !await this.options.allowFallback?.(configured.executable, failed.at(-1) ?? ""))) {
        throw new Error(`The configured SoC Composer Python failed: ${failed.at(-1)}`);
      }
    }
    for await (const launch of backendCandidates(cwd, this.options.env, runtime)) {
      if (this.disposed) break;
      if (attempted.has(launch.executable)) continue;
      const child = await attempt(launch);
      if (child) return child;
    }
    if (this.disposed) throw new Error("SoC Composer RPC was disposed.");
    const preferred = this.launch ?? this.options.preferredLaunch;
    if (preferred && !attempted.has(preferred.executable)) {
      const child = await attempt(preferred);
      if (child) return child;
    }
    if (runtime && !this.disposed) {
      const recovered = await runtime.recover(configuredPathBase, failed);
      if (this.disposed || !recovered) throw new BackendSetupRequiredError();
      const child = await tryLaunch(recovered);
      if (child) return child;
      throw new Error(`SoC Composer could not start the selected backend. ${failed.at(-1)}`);
    }
    throw new Error(["No compatible SoC Composer backend found. Install rtl-studio or set socComposer.pythonPath.",
      ...failed].join("\n"));
  }

  private spawn(launch: LaunchCommand, captureStderr?: (chunk: string) => void): ChildProcessWithoutNullStreams {
    if (this.disposed) throw new Error("SoC Composer RPC was disposed.");
    const { PYTHONPATH, PYTHONHOME, ...env } = this.options.env ?? process.env;
    const child = spawn(launch.executable, launch.args, {
      cwd: this.options.cwd, env: { ...env, PYTHONUNBUFFERED: "1", PYTHONSAFEPATH: "1", PYTHONDONTWRITEBYTECODE: "1" },
      stdio: "pipe", windowsHide: true,
    });
    this.child = child;
    this.childClosed = new Promise((closed) => child.once("close", () => closed()));
    const lines = createInterface({ input: child.stdout, crlfDelay: Infinity });
    lines.on("line", (line) => {
      if (child === this.child) {
        this.receive(line);
      }
    });
    child.stderr.setEncoding("utf8").on("data", (chunk: string) => {
      captureStderr?.(chunk);
      this.options.log?.(chunk);
    });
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
    if (!response || typeof response !== "object") return;
    if ("jsonrpc" in response && response.jsonrpc === "2.0" && "method" in response
      && response.method === "workspace.scanProgress" && "params" in response) {
      this.options.onScanProgress?.(response.params as ScanProgress);
      return;
    }
    if (!("id" in response) || typeof response.id !== "number") {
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
      child.kill("SIGKILL");
    }
  }
}
