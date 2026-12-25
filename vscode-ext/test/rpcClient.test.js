const assert = require("node:assert/strict");
const { chmod, mkdir, mkdtemp, rm, writeFile } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { test } = require("node:test");
const { RpcClient, RpcError, resolvePython } = require("../out/rpcClient");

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

test("resolves a configured path without shell parsing and falls back to python3", async () => {
  const root = join(__dirname, "..");
  assert.deepEqual(await resolvePython(root, "env with spaces/bin/python"), {
    executable: join(root, "env with spaces/bin/python"), args: [],
  });
  assert.deepEqual(await resolvePython(tmpdir(), "", { PATH: "" }), { executable: "python3", args: [] });
});

test("searches four parents from both the project and the workspace, before PATH tools", async (t) => {
  const root = await mkdtemp(join(tmpdir(), "soc-composer-python-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const windows = process.platform === "win32";
  const makeExecutable = async (directory, name) => {
    await mkdir(directory, { recursive: true });
    const executable = join(directory, name);
    await writeFile(executable, "");
    await chmod(executable, 0o755);
    return executable;
  };
  const projectRoot = join(root, "project");
  const project = join(projectRoot, "a", "b", "c", "d");
  const workspaceRoot = join(root, "workspace");
  const workspace = join(workspaceRoot, "a", "b", "c", "d");
  const venvBin = windows ? "Scripts" : "bin";
  const python = windows ? "python.exe" : "python";
  const projectPython = await makeExecutable(join(projectRoot, ".venv", venvBin), python);
  const workspacePython = await makeExecutable(join(workspaceRoot, ".venv", venvBin), python);
  const bin = join(root, "bin");
  const cli = await makeExecutable(bin, windows ? "rtl-studio.exe" : "rtl-studio");
  const uv = await makeExecutable(bin, windows ? "uv.exe" : "uv");
  const env = { PATH: bin };
  assert.equal((await resolvePython(workspace, "my-python", env, project)).executable, "my-python");
  assert.equal((await resolvePython(workspace, "", env, project)).executable, projectPython);
  assert.equal((await resolvePython(workspace, "", env, join(project, "too-deep"))).executable, workspacePython);
  assert.deepEqual(await resolvePython(join(workspace, "too-deep"), "", env, join(project, "too-deep")),
    { executable: cli, args: ["serve-rpc"] });
  await rm(cli);
  assert.deepEqual(await resolvePython(root, "", env), { executable: uv, args: ["run", "python"] });
});
