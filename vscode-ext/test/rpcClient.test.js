const assert = require("node:assert/strict");
const { chmod, mkdir, mkdtemp, rm, writeFile } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { dirname, join } = require("node:path");
const { test } = require("node:test");
const { backendCandidates, configuredBackend, managedPythonPath } = require("../out/backendResolver");
const { registerBackendRuntime, RpcClient, RpcError } = require("../out/rpcClient");

const responder = String.raw`
  const readline = require("node:readline");
  let first;
  const answer = (request, result) => JSON.stringify({ jsonrpc: "2.0", id: request.id, result });
  readline.createInterface({ input: process.stdin }).on("line", (line) => {
    const request = JSON.parse(line);
    switch (request.method) {
      case "first":
        first = request;
        return;
      case "second": {
        process.stderr.write("backend status\n");
        const result = Buffer.from(answer(request, "模块") + "\r\n" + answer(first, first.params) + "\n");
        const split = result.indexOf(Buffer.from("模")) + 1;
        process.stdout.write(result.subarray(0, split));
        setTimeout(() => process.stdout.write(result.subarray(split)), 15);
        return;
      }
      case "error":
        process.stdout.write(JSON.stringify({
          jsonrpc: "2.0", id: request.id, error: { code: -32602, message: "Invalid port", data: { reason: "PORT" } },
        }) + "\n");
        return;
      case "exit":
        process.exit(7);
      case "ping":
        process.stdout.write(answer(request, { ok: true }) + "\n");
    }
  });
`;

function createClient(t, options = {}) {
  const rpc = new RpcClient({
    cwd: join(__dirname, ".."),
    command: { executable: process.execPath, args: ["-e", responder] },
    ...options,
  });
  t.after(() => rpc.dispose());
  return rpc;
}

test("correlates out-of-order replies across split UTF-8 and multiple frames", async (t) => {
  let stderr = "";
  const rpc = createClient(t, { log: (chunk) => { stderr += chunk; } });
  const params = { filePath: "soc_top.yaml", text: "top: soc_top\n# comment\n" };
  const first = rpc.request("first", params);
  const second = rpc.request("second");
  assert.deepEqual(await Promise.all([first, second]), [params, "模块"]);
  assert.match(stderr, /backend status/);
});

test("surfaces JSON-RPC errors and keeps the transport usable", async (t) => {
  const rpc = createClient(t);
  await assert.rejects(rpc.request("error"), (error) => {
    assert.ok(error instanceof RpcError);
    assert.equal(error.code, -32602);
    assert.equal(error.message, "Invalid port");
    assert.deepEqual(error.data, { reason: "PORT" });
    return true;
  });
  assert.deepEqual(await rpc.request("ping"), { ok: true });
});

test("rejects timed-out requests and restarts on the next call", async (t) => {
  const rpc = createClient(t);
  await assert.rejects(rpc.request("first", undefined, 25), /timed out during first/);
  assert.deepEqual(await rpc.request("ping"), { ok: true });
});

test("rejects requests on child exit and on disposal", async (t) => {
  const rpc = createClient(t);
  await assert.rejects(rpc.request("exit"), /exited \(7\)/);
  const request = rpc.request("first");
  rpc.dispose();
  await assert.rejects(request, /disposed/);
  await assert.rejects(rpc.request("ping"), /disposed/);
});

test("resolves a configured path without shell parsing and enumerates candidates in priority order", async (t) => {
  const root = await mkdtemp(join(tmpdir(), "soc-composer-python-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  assert.deepEqual(configuredBackend("env with spaces/bin/python", root), {
    executable: join(root, "env with spaces/bin/python"), args: ["-m", "rtl_studio.server.rpc_server"],
  });
  assert.deepEqual(configuredBackend("python3", root), {
    executable: "python3", args: ["-m", "rtl_studio.server.rpc_server"],
  });

  const windows = process.platform === "win32";
  const makeExecutable = async (directory, name, body = "") => {
    await mkdir(directory, { recursive: true });
    const executable = join(directory, name);
    await writeFile(executable, body);
    await chmod(executable, 0o755);
    return executable;
  };
  const repoRoot = join(root, "repo");
  const runtimeDir = join(repoRoot, "a", "b", "c", "d");
  const venvBin = windows ? "Scripts" : "bin";
  const venvPython = await makeExecutable(join(repoRoot, ".venv", venvBin), windows ? "python.exe" : "python");
  const bin = join(root, "bin");
  const cli = await makeExecutable(bin, windows ? "rtl-studio.exe" : "rtl-studio");
  const py3 = await makeExecutable(bin, windows ? "python3.exe" : "python3");
  const py312 = await makeExecutable(bin, windows ? "python3.12.exe" : "python3.12");

  const collected = [];
  for await (const candidate of backendCandidates(runtimeDir, { PATH: bin })) collected.push(candidate);
  assert.deepEqual(collected, [
    { executable: venvPython, args: ["-m", "rtl_studio.server.rpc_server"] },
    { executable: cli, args: ["serve-rpc"] },
    { executable: py3, args: ["-m", "rtl_studio.server.rpc_server"] },
    { executable: py312, args: ["-m", "rtl_studio.server.rpc_server"] },
  ]);

  const empty = [];
  for await (const candidate of backendCandidates(join(runtimeDir, "too-deep"), { PATH: "" })) empty.push(candidate);
  assert.deepEqual(empty, []);
});

test("extension RPC chooses explicit Python before the managed runtime and retries the same request after setup", async (t) => {
  if (process.platform === "win32") return;
  const root = await mkdtemp(join(tmpdir(), "soc-composer-recover-rpc-"));
  t.after(() => rm(root, { force: true, recursive: true }));
  const location = { globalStoragePath: join(root, "storage"), extVersion: "2.2.0" };
  const managedPython = managedPythonPath(location.globalStoragePath, location.extVersion);
  const explicitPython = join(root, "explicit-python");
  const writeBackend = async (executable, name) => {
    await mkdir(dirname(executable), { recursive: true });
    await writeFile(executable, `#!${process.execPath}
const lines = require("node:readline").createInterface({ input: process.stdin });
lines.on("line", (line) => {
  const request = JSON.parse(line);
  const result = request.method === "backend.capabilities"
    ? { api: 1, canvas: 2, pyslang: "12.2.0", backendVersion: "2.2.0", methods: ["project.load"] }
    : { backend: ${JSON.stringify(name)} };
  console.log(JSON.stringify({ jsonrpc: "2.0", id: request.id, result }));
});
`);
    await chmod(executable, 0o755);
  };
  await writeBackend(explicitPython, "explicit");
  const recover = t.mock.fn(async () => {
    await writeBackend(managedPython, "managed");
    return configuredBackend(managedPython, root);
  });
  const registration = registerBackendRuntime(root, { ...location, recover });
  t.after(() => registration.dispose());
  const client = (pythonPath) => {
    const rpc = new RpcClient({ cwd: root, pythonPath, env: { PATH: "" } });
    t.after(() => rpc.dispose());
    return rpc;
  };

  assert.deepEqual(await client().request("ping"), { backend: "managed" });
  assert.equal(recover.mock.callCount(), 1);
  assert.deepEqual(await client(explicitPython).request("ping"), { backend: "explicit" });
  assert.deepEqual(await client(join(root, "broken-python")).request("ping"), { backend: "managed" });
  assert.equal(recover.mock.callCount(), 1);
});

test("capability handshake skips broken Python candidates, falls back to legacy ping, and enforces readOnlyScan", async (t) => {
  if (process.platform === "win32") return;
  const root = await mkdtemp(join(tmpdir(), "soc-composer-handshake-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const bin = join(root, "bin");
  await mkdir(bin, { recursive: true });

  const makeScript = async (name, jsBody) => {
    const file = join(bin, name);
    await writeFile(file, `#!/bin/sh\nexec "${process.execPath}" -e '${jsBody}' -- "$@"\n`);
    await chmod(file, 0o755);
    return file;
  };

  // First candidate (rtl-studio) fails to import / exits non-zero
  await makeScript("rtl-studio", `process.stderr.write("No module named rtl_studio\\n"); process.exit(1);`);
  // Second candidate (python3) is a legacy backend (no backend.capabilities, only ping)
  const legacyPy = await makeScript("python3", [
    `const rl = require("node:readline").createInterface({ input: process.stdin });`,
    `rl.on("line", (line) => {`,
    `  const req = JSON.parse(line);`,
    `  if (req.method === "backend.capabilities") process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: req.id, error: { code: -32601, message: "Method not found" } }) + "\\n");`,
    `  else if (req.method === "ping") process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: req.id, result: { ok: true, version: "2.0.1", pyslang: "12.2.0" } }) + "\\n");`,
    `});`,
  ].join(" "));
  // Third candidate (python3.12) is a v2.1 backend supporting capabilities + scanProgress + env verification
  const v21Py = await makeScript("python3.12", [
    `const rl = require("node:readline").createInterface({ input: process.stdin });`,
    `rl.on("line", (line) => {`,
    `  const req = JSON.parse(line);`,
    `  if (req.method === "backend.capabilities") process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: req.id, result: { api: 1, canvas: 2, pyslang: "12.2.0", backendVersion: "2.1.0", methods: ["project.load", "workspace.inspectTargets", "project.openSmart"] } }) + "\\n");`,
    `  else if (req.method === "workspace.inspectTargets") {`,
    `    process.stdout.write(JSON.stringify({ jsonrpc: "2.0", method: "workspace.scanProgress", params: { scanId: req.params.scanId, phase: "walk", done: 3, total: 5 } }) + "\\n");`,
    `    process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: req.id, result: { scanId: req.params.scanId, envClean: !process.env.PYTHONPATH && process.env.PYTHONSAFEPATH === "1" } }) + "\\n");`,
    `  }`,
    `});`,
  ].join(" "));

  // Without requireMethods, skips broken rtl-studio and accepts legacy python3 via ping fallback
  const legacyClient = new RpcClient({ cwd: root, env: { PATH: bin, PYTHONPATH: "/evil/path" } });
  t.after(() => legacyClient.dispose());
  await legacyClient.connect();
  assert.equal(legacyClient.verifiedLaunch.executable, legacyPy);

  // With requireMethods for Smart Open, skips broken rtl-studio AND legacy python3, accepts python3.12
  const progressEvents = [];
  const scanClient = new RpcClient({
    cwd: root,
    env: { PATH: bin, PYTHONPATH: "/evil/path" },
    requireMethods: ["workspace.inspectTargets", "project.openSmart"],
    readOnlyScan: true,
    onScanProgress: (event) => progressEvents.push(event),
  });
  t.after(() => scanClient.dispose());
  await assert.rejects(scanClient.request("project.load", { filePath: "x" }), /reserved for read-only Smart Open/);
  const scanRes = await scanClient.request("workspace.inspectTargets", { scanId: "s1", targets: [], limits: { files: 10, bytes: 100, depth: 4 } });
  assert.equal(scanClient.verifiedLaunch.executable, v21Py);
  assert.equal(scanRes.envClean, true);
  assert.deepEqual(progressEvents, [{ scanId: "s1", phase: "walk", done: 3, total: 5 }]);
});
