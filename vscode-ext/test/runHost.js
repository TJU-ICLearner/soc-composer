const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const extensionId = "tju-iclearner.soc-composer";
const outputDir = path.join(__dirname, "..", "out");
const macCli = "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code";
const headlessLinux = process.platform === "linux" && !process.env.DISPLAY && !process.env.WAYLAND_DISPLAY;

function executable(file) {
  try {
    fs.accessSync(file, fs.constants.X_OK);
    return fs.statSync(file).isFile() ? path.resolve(file) : undefined;
  } catch (error) {
    if (["ENOENT", "ENOTDIR", "EACCES"].includes(error.code)) return undefined;
    throw error;
  }
}

function findCli() {
  const override = process.env.VSCODE_CLI;
  const name = override || "code";
  if (path.dirname(name) !== "." || name.startsWith(".")) return executable(name);
  return (!override && process.platform === "darwin" && executable(macCli)) ||
    (process.env.PATH || "").split(path.delimiter).map((dir) => executable(path.join(dir, name))).find(Boolean);
}

function findVsix() {
  assert(fs.existsSync(outputDir), "Build the VSIX into vscode-ext/out before running the host smoke test");
  const files = fs.readdirSync(outputDir).filter((file) => /^soc-composer-.+\.vsix$/.test(file));
  const version = require("../package.json").version;
  const current = `soc-composer-${version}.vsix`;
  const filename = files.includes(current) ? current : files.length === 1 ? files[0] : undefined;
  assert(filename, "Expected a soc-composer VSIX for the current version or a single VSIX in vscode-ext/out");
  return { archive: path.join(outputDir, filename), version: filename.slice("soc-composer-".length, -".vsix".length) };
}

function run(program, args, env, timeoutMs, name) {
  return new Promise((resolve, reject) => {
    const processGroup = process.platform !== "win32";
    const child = spawn(program, args, { env, detached: processGroup, stdio: ["ignore", "pipe", "pipe"] });
    let stdout = "";
    let stderr = "";
    let timedOut = false;
    child.stdout.setEncoding("utf8").on("data", (data) => { stdout += data; });
    child.stderr.setEncoding("utf8").on("data", (data) => { stderr += data; });
    const timeout = setTimeout(() => {
      timedOut = true;
      try {
        if (processGroup) process.kill(-child.pid, "SIGKILL");
        else child.kill("SIGKILL");
      } catch (error) {
        if (error.code !== "ESRCH") reject(error);
      } finally {
        child.stdout.destroy();
        child.stderr.destroy();
      }
    }, timeoutMs);
    child.once("error", (error) => {
      clearTimeout(timeout);
      reject(error);
    });
    child.once("close", (code, signal) => {
      clearTimeout(timeout);
      const outcome = timedOut ? `timed out after ${timeoutMs / 1000}s` : `exited with ${signal || code}`;
      if (timedOut || code !== 0) reject(new Error(`${name} ${outcome}\n${stdout}${stderr}`));
      else resolve({ stdout, stderr });
    });
  });
}

function desktopExecutable(cli) {
  const resolved = fs.realpathSync(cli);
  const cliDir = path.dirname(resolved);
  if (process.platform === "darwin") return executable(path.resolve(cliDir, "../../../MacOS/Code"));
  if (process.platform === "linux") return executable(path.resolve(cliDir, "..", path.basename(resolved)));
  return undefined;
}

async function main() {
  const cli = findCli();
  if (!cli && headlessLinux && !process.env.VSCODE_CLI) {
    console.log("[SKIP] VS Code host smoke | no VS Code binary on headless Linux");
    return;
  }
  assert(cli, "VS Code CLI was not found. Set VSCODE_CLI to an executable path.");
  const { archive, version } = findVsix();
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), "soc-composer-host-"));
  try {
    const userData = path.join(temp, "user-data");
    const extensions = path.join(temp, "extensions");
    const isolated = ["--user-data-dir", userData, "--extensions-dir", extensions];
    if (process.platform === "linux" && process.getuid() === 0) isolated.push("--no-sandbox");
    const env = { ...process.env };
    delete env.VSCODE_IPC_HOOK_CLI;
    delete env.VSCODE_PORTABLE;
    delete env.ELECTRON_RUN_AS_NODE;
    await run(cli, [...isolated, "--install-extension", archive, "--force"], env, 60_000, "VSIX installation");
    const { stdout } = await run(cli, [...isolated, "--list-extensions", "--show-versions"], env, 30_000, "VSIX listing");
    assert(stdout.toLowerCase().split(/\r?\n/).includes(`${extensionId}@${version.toLowerCase()}`),
      `Expected installed ${extensionId}@${version}\n${stdout}`);
    console.log(`[PASS] VSIX install | ${extensionId}@${version}`);
    if (headlessLinux) {
      console.log("[SKIP] VS Code Extension Host | no Linux display");
      return;
    }

    // VS Code requires a development extension for CLI test mode. Use a separate
    // fixture so the actual extension under test always comes from the VSIX.
    const fixture = path.join(temp, "test-extension");
    fs.mkdirSync(fixture);
    const suite = path.join(fixture, "hostSuite.js");
    fs.copyFileSync(path.join(__dirname, "hostSuite.js"), suite);
    fs.writeFileSync(path.join(fixture, "package.json"), JSON.stringify({
      name: "soc-composer-host-tests",
      publisher: "local-test",
      version: "0.0.0",
      engines: { vscode: "^1.90.0" },
      main: "./hostSuite.js",
    }));
    const desktop = desktopExecutable(cli);
    const args = [
      ...isolated, "--new-window", "--skip-welcome", "--skip-release-notes",
      "--disable-workspace-trust", "--disable-telemetry",
      "--extensionDevelopmentPath", fixture, "--extensionTestsPath", suite,
    ];
    if (!desktop) args.push("--verbose", "--wait");
    const result = await run(desktop || cli, args, env, 90_000, "VS Code Extension Host");
    const marker = path.join(temp, "host-passed");
    assert(fs.existsSync(marker), `VS Code exited without completing the host suite\n${result.stdout}${result.stderr}`);
    console.log(`[PASS] VS Code Extension Host | ${fs.readFileSync(marker, "utf8")}`);
  } finally {
    fs.rmSync(temp, { recursive: true, force: true, maxRetries: 3 });
  }
}

main().catch((error) => {
  console.error(`[FAIL] VS Code host smoke | ${error.stack || error}`);
  process.exitCode = 1;
});
