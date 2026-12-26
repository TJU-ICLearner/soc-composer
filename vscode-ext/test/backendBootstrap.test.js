const assert = require("node:assert/strict");
const { chmod, mkdir, mkdtemp, readFile, readdir, rm, writeFile } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { dirname, join } = require("node:path");
const { test } = require("node:test");
const { bootstrapManagedBackend, managedPythonPath } = require("../out/backendBootstrap");
const { backendCandidates, venvPythonPath } = require("../out/backendResolver");
const { vscode } = require("./vscodeStub");

const version = "2.2.0";
const windows = process.platform === "win32";

async function fixture(t) {
  const root = await mkdtemp(join(tmpdir(), "soc-composer-bootstrap-"));
  t.after(() => rm(root, { force: true, recursive: true }));
  const extensionPath = join(root, "extension with spaces");
  const globalStoragePath = join(root, "storage");
  const bundle = join(extensionPath, "resources", "backend");
  const wheel = join(bundle, "rtl_studio-0.1.0-py3-none-any.whl");
  const requirements = join(bundle, "requirements.txt");
  const pythonPath = managedPythonPath(globalStoragePath, version);
  const venv = dirname(dirname(pythonPath));
  const runtime = dirname(venv);
  await mkdir(bundle, { recursive: true });
  await writeFile(wheel, "fixture");
  await writeFile(requirements, "pyslang==12.2.0\n");
  const logs = [];
  const output = { append: (message) => logs.push(message), appendLine: (message) => logs.push(message) };
  return { root, bundle, wheel, requirements, pythonPath, venv, runtime, logs,
    options: { extensionPath, globalStoragePath, extVersion: version, output } };
}

async function executable(path, contents = "") {
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, contents);
  await chmod(path, 0o755);
}

async function mockBackend(path, { valid = true, beforeHandshake = "" } = {}) {
  await executable(path, `#!${process.execPath}
const fs = require("node:fs");
const lines = require("node:readline").createInterface({ input: process.stdin });
lines.on("line", (line) => {
  const req = JSON.parse(line);
  ${beforeHandshake}
  if (req.method !== "backend.capabilities") process.exit(1);
  const result = { api: ${valid ? 1 : 0}, canvas: 2, pyslang: "12.2.0", backendVersion: "0.1.0",
    methods: ["project.load", "workspace.inspectTargets", "project.openSmart", "project.prepareSaveAs"] };
  console.log(JSON.stringify({ jsonrpc: "2.0", id: req.id, result }));
});
`);
}

function fakeInstaller({ uvMissing = false, valid = true, beforeHandshake, install } = {}) {
  const calls = [];
  let killed = 0;
  const execFile = (program, args, options, callback) => {
    calls.push({ program, args, cwd: options.cwd });
    let cancelled = false;
    const child = {
      kill(signal) {
        assert.equal(signal, "SIGKILL");
        cancelled = true;
        killed++;
        queueMicrotask(() => callback(new Error("killed"), "", ""));
      },
    };
    queueMicrotask(async () => {
      try {
        if (uvMissing && program === "uv") throw Object.assign(new Error("uv is missing"), { code: "ENOENT" });
        if ((program === "uv" && args[0] === "venv") || args.includes("venv")) {
          await mockBackend(venvPythonPath(args.at(-1)), { valid, beforeHandshake });
        }
        if (args.includes("install")) await install?.();
        if (!cancelled) callback(null, "", "");
      } catch (error) {
        if (!cancelled) callback(error, "", "");
      }
    });
    return child;
  };
  return { execFile, calls, get killed() { return killed; } };
}

test("sets up with uv, verifies capabilities before replacing the existing venv, and reuses the result", { skip: windows }, async (t) => {
  const { options, pythonPath, venv, runtime, wheel, requirements } = await fixture(t);
  const oldMarker = join(venv, "old-runtime");
  await mkdir(venv, { recursive: true });
  await writeFile(oldMarker, "previous version");
  const confirmed = join(options.globalStoragePath, "verified-before-promotion");
  const installer = fakeInstaller({
    beforeHandshake: `if (fs.existsSync(${JSON.stringify(oldMarker)})) fs.writeFileSync(${JSON.stringify(confirmed)}, "yes");`,
  });
  const result = await bootstrapManagedBackend({ ...options, execFile: installer.execFile, forceReinstall: true });
  assert.deepEqual(result, { pythonPath, installer: "uv" });
  assert.equal(await readFile(confirmed, "utf8"), "yes");
  const [create, install] = installer.calls;
  const stagedVenv = create.args.at(-1);
  assert.equal(create.program, "uv");
  assert.equal(create.args[0], "venv");
  assert.notEqual(stagedVenv, venv);
  assert.equal(dirname(dirname(stagedVenv)), runtime);
  assert.deepEqual(install.args, ["pip", "install", "--no-config", "--python", venvPythonPath(stagedVenv), wheel, "-r", requirements]);
  assert.deepEqual(installer.calls.map(({ cwd }) => cwd), [runtime, runtime]);
  await assert.rejects(readFile(oldMarker), { code: "ENOENT" });
  assert.deepEqual(await readdir(runtime), ["venv"]);
  assert.deepEqual(await bootstrapManagedBackend({ ...options, execFile: installer.execFile }), result);
  assert.equal(installer.calls.length, 2);
});

test("uses a compatible system Python and isolated pip when uv is absent", { skip: windows }, async (t) => {
  const { options, pythonPath, wheel, requirements } = await fixture(t);
  const installer = fakeInstaller({ uvMissing: true });
  assert.deepEqual(await bootstrapManagedBackend({ ...options, execFile: installer.execFile }), { pythonPath, installer: "python3" });
  assert.deepEqual(installer.calls.map(({ program }) => program).slice(0, 3), ["uv", "python3", "python3"]);
  assert.deepEqual(installer.calls[1].args.slice(0, 2), ["-I", "-c"]);
  const create = installer.calls[2].args;
  assert.deepEqual(create.slice(0, -1), ["-I", "-m", "venv"]);
  assert.deepEqual(installer.calls[3], {
    program: venvPythonPath(create.at(-1)), cwd: dirname(dirname(dirname(pythonPath))),
    args: ["-I", "-m", "pip", "--isolated", "--disable-pip-version-check", "install", wheel, "-r", requirements],
  });
});

test("kills the active installer on cancellation and keeps the previous venv", { skip: windows }, async (t) => {
  const { options, venv, runtime } = await fixture(t);
  const previous = join(venv, "previous");
  await mkdir(venv, { recursive: true });
  await writeFile(previous, "keep");
  const cancellation = new vscode.CancellationTokenSource();
  t.after(() => cancellation.dispose());
  const installer = fakeInstaller({ install: () => cancellation.cancel() });
  await assert.rejects(bootstrapManagedBackend({ ...options, execFile: installer.execFile,
    token: cancellation.token, forceReinstall: true }), /cancelled/);
  assert.equal(installer.killed, 1);
  assert.equal(await readFile(previous, "utf8"), "keep");
  assert.deepEqual(await readdir(runtime), ["venv"]);
});

test("repairs an existing managed Python that fails its capabilities check", { skip: windows }, async (t) => {
  const { options, pythonPath, venv } = await fixture(t);
  await mockBackend(pythonPath, { valid: false });
  await writeFile(join(venv, ".soc-composer-installer"), "python3\n");
  const installer = fakeInstaller();
  assert.deepEqual(await bootstrapManagedBackend({ ...options, execFile: installer.execFile }), { pythonPath, installer: "uv" });
  assert.equal(await readFile(join(venv, ".soc-composer-installer"), "utf8"), "uv\n");
});

test("an incompatible replacement is cleaned up without replacing the existing venv", { skip: windows }, async (t) => {
  const { options, venv, runtime } = await fixture(t);
  const previous = join(venv, "previous");
  await mkdir(venv, { recursive: true });
  await writeFile(previous, "keep");
  const installer = fakeInstaller({ valid: false });
  await assert.rejects(bootstrapManagedBackend({ ...options, execFile: installer.execFile, forceReinstall: true }), /capabilities check failed/);
  assert.equal(await readFile(previous, "utf8"), "keep");
  assert.deepEqual(await readdir(runtime), ["venv"]);
});

test("resolver tries the versioned managed runtime before the repository and PATH", async (t) => {
  const { root, options, pythonPath } = await fixture(t);
  const repo = join(root, "repo");
  const repoPython = venvPythonPath(join(repo, ".venv"));
  const bin = join(root, "bin");
  const cli = join(bin, windows ? "rtl-studio.exe" : "rtl-studio");
  await Promise.all([executable(pythonPath), executable(repoPython), executable(cli)]);
  const collect = async (location) => {
    const commands = [];
    for await (const candidate of backendCandidates(join(repo, "vscode-ext"), { PATH: bin }, location)) commands.push(candidate.executable);
    return commands;
  };
  assert.deepEqual(await collect(options), [pythonPath, repoPython, cli]);
  assert.deepEqual(await collect({ ...options, extVersion: "2.2.1" }), [repoPython, cli]);
});
