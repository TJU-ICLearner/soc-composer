const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");
const { existsSync } = require("node:fs");
const { cp, mkdtemp, readdir, readFile, rm, stat, writeFile } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { basename, dirname, join } = require("node:path");
const { test } = require("node:test");
const { RpcClient } = require("../out/rpcClient");

const repo = join(__dirname, "../..");
const defaultVenvPython = process.platform === "win32"
  ? join(repo, ".venv", "Scripts", "python.exe")
  : join(repo, ".venv", "bin", "python");
const python = process.env.SOC_COMPOSER_TEST_PYTHON || process.env.RTL_STITCH_TEST_PYTHON
  || (existsSync(defaultVenvPython) ? defaultVenvPython : undefined);

async function subsystemProject(t) {
  const workspace = await mkdtemp(join(tmpdir(), "soc-composer-v2-rpc-"));
  const subsys = join(workspace, "subsys_demo");
  const filePath = join(subsys, "peri_subsys_top.stitch.yaml");
  const rpc = new RpcClient({ cwd: workspace, pythonPath: python, log: (line) => t.diagnostic(line) });
  t.after(async () => {
    rpc.dispose();
    await rm(workspace, { recursive: true, force: true });
  });
  await cp(join(repo, "examples", "subsys_demo"), subsys, { recursive: true });
  const request = (method, params = {}) => rpc.request(`project.${method}`, { filePath, ...params });
  return { filePath, subsys, request };
}

async function generateAndLintSubsystem(request, text) {
  const generated = await request("generateWrapper", { text });
  assert.equal(basename(generated.outputPath), "peri_subsys_top.sv");
  const code = await readFile(generated.outputPath, "utf8");
  assert.equal(code, generated.wrapperCode);
  const lint = await request("runVerilator", { text });
  assert.equal(lint.available, true);
  assert.match(lint.version, /^Verilator 5\.050\b/);
  assert.equal(lint.exitCode, 0, lint.stderr);
  assert.equal(lint.passed, true, lint.stderr);
  return code;
}

test("the real Python backend loads, fixes, connects, generates and lints the acceptance design", { timeout: 60_000 }, async (t) => {
  const workspace = await mkdtemp(join(tmpdir(), "soc-composer-rpc-"));
  const example = join(workspace, "examples", "acceptance_example");
  const filePath = join(example, "soc_top.stitch.yaml");
  await cp(join(repo, "examples", "acceptance_example"), example, { recursive: true });
  let backendLog = "";
  const rpc = new RpcClient({ cwd: workspace, pythonPath: python, log: (line) => { backendLog += line; } });
  t.after(async () => {
    rpc.dispose();
    await rm(workspace, { recursive: true, force: true });
    if (backendLog) t.diagnostic(backendLog);
  });

  const ping = await rpc.request("ping");
  assert.equal(ping.ok, true);
  assert.match(ping.version, /^\d+\.\d+\.\d+/);
  assert.match(ping.pyslang, /^\d+\.\d+/);
  assert.match(ping.verilator, /^Verilator 5\.050\b/);

  const { state, yamlText } = await rpc.request("project.load", { filePath });
  assert.equal(state.protocolVersion, 2);
  assert.equal(state.stats.ips, 7);
  assert.equal(state.nodes.filter((node) => node.kind === "ip").length, 7);
  assert.ok(state.nodes.find((node) => node.id === "u_apb").busGroups.some((group) => group.protocol === "apb"));
  assert.ok(state.ipTree.some((ip) => ip.instanceNames.includes("u_fifo64")));
  assert.equal(state.stats.drcErrors, 0);
  assert.deepEqual(state.drcFindings.map(({ ruleId, severity }) => [ruleId, severity]),
    Array(3).fill(["FLOATING_OUTPUT", "WARNING"]));
  const apb = state.edges.find((edge) => edge.targetNode === "u_apb" && edge.isBus);
  assert.ok(apb.busCount > 1);
  for (const [index, signal] of apb.signals.entries()) {
    const member = apb.members[index];
    const id = `${apb.id}/${apb.connIds[index]}`;
    assert.ok(yamlText.split("\n")[member.yamlLine - 1].includes(signal));
    assert.ok(state.lineIndex.yaml[member.yamlLine].includes(id));
    assert.ok(state.lineIndex.verilog[member.verilogLine].includes(id));
  }

  const withoutPin = (text, signal) => {
    assert.ok(text.includes(`  - pin: ${signal}\n`));
    return text.replace(`  - pin: ${signal}\n`, "");
  };
  const text = withoutPin(withoutPin(yamlText, "TOP:pwrite -> u_apb.pwrite"), "TOP:pwdata -> u_apb.pwdata");
  const update = await rpc.request("project.updateText", { filePath, text });
  const finding = update.state.drcFindings.find((item) => item.endpoint === "u_apb.pwrite");
  assert.equal(finding.ruleId, "UNCONNECTED_INPUT");
  assert.equal(finding.severity, "ERROR");
  const fix = finding.quickFixes.find((item) => item.action === "tie_off_0");
  assert.ok(fix);
  const fixed = await rpc.request("project.applyQuickFix", { filePath, text, action: fix.action, endpoint: fix.endpoint });
  assert.notEqual(fixed.yamlText, text);
  assert.equal(fixed.state.stats.drcErrors, update.state.stats.drcErrors - 1);
  assert.ok(fixed.state.drcFindings.length < update.state.drcFindings.length);

  const link = { filePath, text: fixed.yamlText, source: "TOP:paddr", target: "u_apb.pwdata" };
  const prompt = await rpc.request("project.connect", link);
  assert.deepEqual(prompt, {
    needsWidthMapping: true, source: link.source, target: link.target, sourceWidth: 8, targetWidth: 32,
    allowedMappings: ["EXTEND_ZERO", "EXTEND_SIGN", "EXTEND_CUSTOM"],
  });
  const connected = await rpc.request("project.connect", { ...link, widthMapping: "EXTEND_ZERO", bundleBuses: false });
  assert.equal(connected.needsWidthMapping, false);
  assert.notEqual(connected.yamlText, fixed.yamlText);
  assert.equal(connected.state.stats.drcErrors, 0);
  assert.ok(connected.state.edges.some((edge) => edge.targetEndpoint === link.target && edge.widthMapping === "EXTEND_ZERO"));

  const smart = await rpc.request("project.smartConnect", {
    filePath, text: withoutPin(connected.yamlText, "TOP:paddr -> u_apb.paddr"),
  });
  assert.ok(smart.connectedCount >= 1);
  assert.equal(smart.state.stats.drcErrors, 0);
  assert.match(smart.yamlText, /TOP:paddr -> u_apb\.paddr/);

  const generated = await rpc.request("project.generateWrapper", { filePath, text: yamlText });
  assert.equal(dirname(generated.outputPath), dirname(state.yamlPath));
  assert.equal(generated.outputPath, state.wrapperPath);
  assert.equal(generated.wrapperCode, state.wrapperCode);
  assert.equal(await readFile(generated.outputPath, "utf8"), generated.wrapperCode);
  const lint = await rpc.request("project.runVerilator", { filePath, text: yamlText });
  assert.equal(lint.available, true);
  assert.equal(lint.passed, true, lint.stderr);
  assert.equal(lint.exitCode, 0);
  assert.equal(lint.version, ping.verilator);
  assert.equal(await readFile(filePath, "utf8"), yamlText);
});

test("the real Python backend loads subsys_demo hierarchy, lints with Verilator 5.050, and round-trips timer_ip + top ports + wrapper sync", { timeout: 90_000 }, async (t) => {
  const workspace = await mkdtemp(join(tmpdir(), "soc-composer-subsys-"));
  const subsys = join(workspace, "examples", "subsys_demo");
  const filePath = join(subsys, "peri_subsys_top.stitch.yaml");
  await cp(join(repo, "examples", "subsys_demo"), subsys, { recursive: true });
  let backendLog = "";
  const rpc = new RpcClient({ cwd: workspace, pythonPath: python, log: (line) => { backendLog += line; } });
  t.after(async () => {
    rpc.dispose();
    await rm(workspace, { recursive: true, force: true });
    if (backendLog) t.diagnostic(backendLog);
  });

  const scan = await rpc.request("workspace.scan", { workspaceRoot: workspace });
  assert.ok(scan.projects.some((path) => path.endsWith("peri_subsys_top.stitch.yaml")));

  const { state, yamlText } = await rpc.request("project.load", { filePath });
  assert.equal(state.protocolVersion, 2);
  assert.equal(state.designHierarchy.topModule, "peri_subsys_top");
  assert.equal(state.designHierarchy.instances.length, 6);
  assert.equal(state.stats.ips, 6);
  assert.equal(state.stats.drcErrors, 0);
  assert.equal(state.stats.drcWarnings, 0);

  const dma = state.designHierarchy.instances.find((item) => item.instance === "u_dma");
  assert.ok(dma, "expected u_dma instance in designHierarchy");
  const fifo = dma.children.find((child) => child.instance === "u_fifo");
  assert.ok(fifo, "expected u_dma -> u_fifo child");
  const mem = fifo.children.find((child) => child.instance === "u_mem");
  assert.ok(mem, "expected u_dma -> u_fifo -> u_mem 3-level hierarchy");

  const lint = await rpc.request("project.runVerilator", { filePath, text: yamlText });
  assert.equal(lint.available, true);
  assert.equal(lint.passed, true, lint.stderr);
  assert.equal(lint.exitCode, 0);
  assert.match(lint.version, /^Verilator 5\.050\b/);

  // Strip the pre-declared timer_ip package so project.addIp exercises a real import from filelist.f.
  const withoutTimerPkg = yamlText.replace(/\npackages:\n  timer_ip:\n    from: ip\/timer_ip\/filelist\.f\n    top: timer_top\n/, "\n");
  assert.notEqual(withoutTimerPkg, yamlText);

  const added = await rpc.request("project.addIp", {
    filePath,
    text: withoutTimerPkg,
    sourcePath: join(subsys, "ip", "timer_ip", "filelist.f"),
  });
  assert.ok(added.state.ipTree.some((ip) => ip.topModule === "timer_top" && !ip.inCanvas));

  const instantiated = await rpc.request("project.instantiateIp", {
    filePath,
    text: added.yamlText,
    moduleName: "timer_top",
    instanceName: "u_timer",
  });
  assert.equal(instantiated.state.designHierarchy.instances.length, 7);
  const timerInst = instantiated.state.designHierarchy.instances.find((item) => item.instance === "u_timer");
  assert.ok(timerInst);
  assert.ok(timerInst.children.some((child) => child.instance === "u_cnt"));

  const promoted = await rpc.request("project.promoteToTop", {
    filePath,
    text: instantiated.yamlText,
    endpoint: "u_timer.timer_irq",
  });
  assert.equal(promoted.topPortName, "timer_irq");
  assert.ok(promoted.state.designHierarchy.topPorts.some((port) => port.name === "timer_irq"));

  const renamed = await rpc.request("project.renameTopPort", {
    filePath,
    text: promoted.yamlText,
    oldName: "timer_irq",
    newName: "timer0_irq",
  });
  assert.ok(renamed.state.designHierarchy.topPorts.some((port) => port.name === "timer0_irq"));
  assert.ok(!renamed.state.designHierarchy.topPorts.some((port) => port.name === "timer_irq"));

  const removed = await rpc.request("project.removeTopPort", {
    filePath,
    text: renamed.yamlText,
    portName: "timer0_irq",
  });
  assert.ok(!removed.state.designHierarchy.topPorts.some((port) => port.name === "timer0_irq"));

  // Round-trip syncFromWrapper on the clean peri_subsys_top wrapper by renaming dma_irq -> dma_done_irq in RTL.
  const modifiedWrapper = state.wrapperCode
    .replace(/output logic(\s+)dma_irq,/, "output logic$1dma_done_irq,")
    .replace(/\.dma_irq(\s+)\(dma_irq\)/, ".dma_irq$1(dma_done_irq)");
  assert.notEqual(modifiedWrapper, state.wrapperCode);
  const synced = await rpc.request("project.syncFromWrapper", {
    filePath,
    text: yamlText,
    wrapperText: modifiedWrapper,
  });
  assert.ok(synced.state.designHierarchy.topPorts.some((port) => port.name === "dma_done_irq"));
  assert.ok(!synced.state.designHierarchy.topPorts.some((port) => port.name === "dma_irq"));
  assert.equal(synced.state.stats.drcErrors, 0);
  assert.equal(synced.state.stats.drcWarnings, 0);
});

test("the real Python backend edits subsystem tie-offs, intentional floats, and width mappings", { timeout: 60_000 }, async (t) => {
  const workspace = await mkdtemp(join(tmpdir(), "soc-composer-wiring-"));
  const subsys = join(workspace, "subsys_demo");
  const filePath = join(subsys, "peri_subsys_top.stitch.yaml");
  const rpc = new RpcClient({ cwd: workspace, pythonPath: python, log: (line) => t.diagnostic(line) });
  t.after(async () => {
    rpc.dispose();
    await rm(workspace, { recursive: true, force: true });
  });
  await cp(join(repo, "examples", "subsys_demo"), subsys, { recursive: true });

  const pin = (state, endpoint) => state.nodes.flatMap((node) => node.busGroups)
    .flatMap((group) => group.pins).find((port) => port.endpoint === endpoint);
  const tiedInput = "u_sram.test_en";
  const floatingOutput = "u_uart.rx_overrun";
  const { state, yamlText } = await rpc.request("project.load", { filePath });
  assert.equal(pin(state, tiedInput).direction, "INPUT");
  assert.equal(pin(state, tiedInput).tieOff, "1'b0");
  assert.match(state.wrapperCode, /\.test_en\s+\(1'b0\)/);
  assert.equal(pin(state, floatingOutput).direction, "OUTPUT");
  assert.equal(pin(state, floatingOutput).isFloating, true);
  assert.match(state.wrapperCode, /\.rx_overrun\s+\(\) \/\* NC \*\//);
  const mapped = state.edges.find((edge) => edge.widthMapping !== "FULL" && edge.sourceWidth !== edge.targetWidth);
  assert.ok(mapped?.allowedMappings.length);
  assert.equal(mapped.widthMapping, "EXTEND_ZERO");
  assert.deepEqual([mapped.sourceWidth, mapped.targetWidth], [8, 16]);
  assert.ok(mapped.allowedMappings.includes("EXTEND_SIGN"));

  const changed = await rpc.request("project.setTieOff", { filePath, text: yamlText, endpoint: tiedInput, value: "1'b1" });
  assert.equal(pin(changed.state, tiedInput).tieOff, "1'b1");
  assert.match(changed.state.wrapperCode, /\.test_en\s+\(1'b1\)/);
  const cleared = await rpc.request("project.setTieOff", { filePath, text: changed.yamlText, endpoint: tiedInput, value: "" });
  assert.equal(pin(cleared.state, tiedInput).tieOff, "");
  assert.doesNotMatch(cleared.yamlText, /tie: u_sram\.test_en/);
  assert.match(cleared.state.wrapperCode, /\.test_en\s+\(\)/);
  assert.ok(cleared.state.drcFindings.some((finding) => finding.endpoint === tiedInput && finding.ruleId === "UNCONNECTED_INPUT"));

  const mismatched = cleared.yamlText.replace("top_ports:\n", "top_ports:\n  - {name: test_en, dir: INPUT, width: 8}\n");
  const smart = await rpc.request("project.smartConnect", { filePath, text: mismatched });
  assert.equal(smart.applied, 0);
  assert.ok(smart.skipped >= 1);
  assert.deepEqual(smart.widthMismatches, [{
    source: "TOP:test_en", target: tiedInput, sourceWidth: 8, targetWidth: 1,
    allowedMappings: ["TRUNCATE", "PART_SELECT", "BIT_SELECT"],
    rule: "Exact name match", reason: "Full mapping requires equal widths (8 and 1)",
  }]);
  assert.equal(smart.yamlText, mismatched);

  const floatWarning = (state) => state.drcFindings.some((finding) => finding.endpoint === floatingOutput &&
    finding.ruleId === "FLOATING_OUTPUT" && finding.severity === "WARNING" && !finding.waived);
  const unmarked = await rpc.request("project.setFloating", { filePath, text: yamlText, endpoint: floatingOutput, floating: false });
  assert.equal(pin(unmarked.state, floatingOutput).isFloating, false);
  assert.ok(floatWarning(unmarked.state));
  assert.doesNotMatch(unmarked.state.wrapperCode, /\.rx_overrun\s+\(\) \/\* NC \*\//);
  const marked = await rpc.request("project.setFloating", { filePath, text: unmarked.yamlText, endpoint: floatingOutput, floating: true });
  assert.equal(pin(marked.state, floatingOutput).isFloating, true);
  assert.equal(floatWarning(marked.state), false);
  assert.equal(marked.state.stats.drcWarnings, 0);
  assert.match(marked.state.wrapperCode, /\.rx_overrun\s+\(\) \/\* NC \*\//);

  const remapped = await rpc.request("project.connect", {
    filePath, text: marked.yamlText, source: mapped.sourceEndpoint, target: mapped.targetEndpoint,
    widthMapping: "EXTEND_SIGN", replaceExisting: true,
  });
  assert.equal(remapped.needsWidthMapping, false);
  const edges = remapped.state.edges.filter((edge) => edge.targetEndpoint === mapped.targetEndpoint);
  assert.equal(edges.length, 1);
  assert.equal(edges[0].widthMapping, "EXTEND_SIGN");
  assert.equal(edges[0].sourceEndpoint, mapped.sourceEndpoint);
  assert.deepEqual(edges[0].connIds, mapped.connIds);
  assert.equal(remapped.state.stats.connections, state.stats.connections);
  assert.equal(remapped.state.stats.drcErrors, 0);
  assert.match(remapped.state.wrapperCode, /\.paddr\s+\(\{\{8\{m0_paddr\[7\]\}\}, m0_paddr\}\)/);
  const lint = await rpc.request("project.runVerilator", { filePath, text: remapped.yamlText });
  assert.equal(lint.available, true);
  assert.match(lint.version, /^Verilator 5\.050\b/);
  assert.equal(lint.exitCode, 0, lint.stderr);
  assert.equal(await readFile(filePath, "utf8"), yamlText);
});

test("the real Python backend classifies subsystem signals and inspects and promotes nested IP", { timeout: 60_000 }, async (t) => {
  const workspace = await mkdtemp(join(tmpdir(), "soc-composer-hierarchy-"));
  const subsys = join(workspace, "subsys_demo");
  const filePath = join(subsys, "peri_subsys_top.stitch.yaml");
  const rpc = new RpcClient({ cwd: workspace, pythonPath: python, log: (line) => t.diagnostic(line) });
  t.after(async () => {
    rpc.dispose();
    await rm(workspace, { recursive: true, force: true });
  });
  await cp(join(repo, "examples", "subsys_demo"), subsys, { recursive: true });

  const { state, yamlText } = await rpc.request("project.load", { filePath });
  const kinds = new Set(["clock", "reset", "bus_ctrl", "bus_data", "irq", "inout", "signal"]);
  assert.deepEqual(new Set(state.edges.map((edge) => edge.signalKind)), kinds);
  const dmaCard = state.nodes.find((node) => node.id === "u_dma");
  assert.equal(dmaCard?.hasChildren, true);
  assert.equal(dmaCard.childCount, 2);

  const dmaParams = { filePath, text: yamlText, instancePath: ["u_dma"] };
  const dma = await rpc.request("project.inspectHierarchy", dmaParams);
  assert.equal(dma.mode, "readonly_rtl");
  assert.equal(basename(dma.rtlFile), "dma_top.sv");
  assert.deepEqual(dma.breadcrumb.map(({ instance }) => instance), ["peri_subsys_top", "u_dma"]);
  assert.equal(dma.state.hierarchyContext.mode, dma.mode);
  assert.deepEqual(dma.state.hierarchyContext.breadcrumb, dma.breadcrumb);
  assert.equal(dma.state.hierarchyContext.canPromoteEditable, true);
  assert.ok(dma.state.nodes.some((node) => node.id === "u_ctrl" && node.kind === "ip"));
  assert.equal(dma.state.nodes.find((node) => node.id === "u_fifo")?.hasChildren, true);

  const fifo = await rpc.request("project.inspectHierarchy", { ...dmaParams, instancePath: ["u_dma", "u_fifo"] });
  assert.equal(fifo.mode, "readonly_rtl");
  assert.equal(basename(fifo.rtlFile), "dma_fifo.sv");
  assert.deepEqual(fifo.breadcrumb.map(({ instance }) => instance), ["peri_subsys_top", "u_dma", "u_fifo"]);
  assert.ok(fifo.state.nodes.some((node) => node.id === "u_mem" && node.kind === "ip"));

  const originalRtl = await readFile(dma.rtlFile);
  const promoted = await rpc.request("project.promoteSubProject", dmaParams);
  assert.equal(promoted.mode, "editable");
  assert.equal(promoted.state.hierarchyContext.mode, promoted.mode);
  assert.equal(promoted.state.hierarchyContext.canPromoteEditable, false);
  assert.equal(promoted.subSpecPath, join(dirname(dma.rtlFile), "dma_top.soc.yaml"));
  assert.equal(await readFile(promoted.subSpecPath, "utf8"), promoted.yamlText);
  assert.notEqual(promoted.rtlFile, dma.rtlFile);
  assert.deepEqual(await readFile(dma.rtlFile), originalRtl);

  const inspectedAgain = await rpc.request("project.inspectHierarchy", dmaParams);
  assert.equal(inspectedAgain.mode, "editable");
  assert.equal(inspectedAgain.subSpecPath, promoted.subSpecPath);
});

test("v2 RPCs edit instances, persist layout, and generate a renamed net", { timeout: 60_000 }, async (t) => {
  const { filePath, request } = await subsystemProject(t);
  const original = await request("load", { bundleBuses: false });
  const instances = (result) => result.state.designHierarchy.instances;
  const updated = await request("updateInstance", {
    instanceName: "u_uart", newName: "u_console", params: { CLKS_PER_BIT: "12" },
  });
  assert.ok(!instances(updated).some(({ instance }) => instance === "u_uart"));
  assert.deepEqual(instances(updated).find(({ instance }) => instance === "u_console").params, { CLKS_PER_BIT: "12" });
  assert.match(updated.state.wrapperCode, /\.CLKS_PER_BIT\s*\(12\)/);
  assert.equal(updated.state.stats.drcErrors, 0);

  const duplicate = await request("duplicateInstance", { text: updated.yamlText, instanceName: "u_console" });
  assert.equal(duplicate.instanceName, "u_console_1");
  assert.deepEqual(instances(duplicate).find(({ instance }) => instance === duplicate.instanceName).params,
    { CLKS_PER_BIT: "12" });
  assert.equal(duplicate.state.stats.connections, updated.state.stats.connections);
  const removed = await request("removeInstance", { text: duplicate.yamlText, instanceName: duplicate.instanceName });
  assert.deepEqual(instances(removed), instances(updated));
  assert.equal(removed.state.wrapperCode, updated.state.wrapperCode);

  const positions = { u_console: { x: -12.5, y: 80 }, u_dma: { x: 420, y: 120 } };
  const saved = await request("saveLayout", { text: removed.yamlText, positions });
  assert.deepEqual(saved.state.savedPositions, positions);
  await writeFile(filePath, saved.yamlText);
  assert.deepEqual((await request("load")).state.savedPositions, positions);
  const cleared = await request("clearLayout");
  assert.deepEqual(cleared.state.savedPositions, {});
  assert.doesNotMatch(cleared.yamlText, /^layout:/m);
  await writeFile(filePath, cleared.yamlText);
  assert.deepEqual((await request("load")).state.savedPositions, {});

  const clock = original.state.edges.find((edge) => edge.sourceEndpoint === "u_clk_rst.sys_clk");
  assert.ok(clock);
  const renamed = await request("renameNet", { netId: clock.netId, newName: "fabric_clock", bundleBuses: false });
  assert.match(renamed.yamlText, /net: fabric_clock/);
  const fanout = renamed.state.edges.filter((edge) => edge.netId === clock.netId);
  assert.ok(fanout.length > 1 && fanout.every((edge) => edge.netName === "fabric_clock"));
  const code = await generateAndLintSubsystem(request, renamed.yamlText);
  assert.match(code, /logic fabric_clock;/);
  assert.match(code, /\.sys_clk\s+\(fabric_clock\)/);
});

test("v2 connectBus wires an unplaced timer through its APB adapter in both directions", { timeout: 60_000 }, async (t) => {
  const { subsys, request } = await subsystemProject(t);
  const original = await request("load");
  assert.ok(original.state.ipTree.some((ip) => ip.topModule === "timer_top" && !ip.inCanvas));

  // The demo's timer exposes counter controls. Add an APB front end in this temporary fixture.
  const timer = join(subsys, "ip", "timer_ip");
  await writeFile(join(timer, "apb.f"), "-f filelist.f\ntimer_apb.sv\n");
  await writeFile(join(timer, "timer_apb.sv"), `
module timer_apb (
    input logic sys_clk, sys_rst_n,
    input logic [15:0] paddr,
    input logic psel, penable, pwrite,
    input logic [31:0] pwdata,
    output logic [31:0] prdata,
    output logic pready, pslverr, timer_irq
);
    logic selected;
    assign selected = psel && penable && paddr == 16'h0000;
    assign pready = 1'b1;
    assign pslverr = psel && penable && !selected;
    timer_top u_timer (
        .sys_clk(sys_clk), .sys_rst_n(sys_rst_n), .enable(1'b1),
        .load(selected && pwrite), .reload(pwdata), .count(prdata), .timer_irq(timer_irq)
    );
endmodule
`);
  const signals = [
    ["paddr", "INPUT", 16], ["psel", "INPUT", 1], ["penable", "INPUT", 1], ["pwrite", "INPUT", 1],
    ["pwdata", "INPUT", 32], ["prdata", "OUTPUT", 32], ["pready", "OUTPUT", 1], ["pslverr", "OUTPUT", 1],
  ];
  const ports = signals.map(([name, dir, width]) => `  - {name: s3_${name}, dir: ${dir}, width: ${width}}\n`);
  const text = original.yamlText
    .replace("from: ip/timer_ip/filelist.f\n    top: timer_top", "from: ip/timer_ip/apb.f\n    top: timer_apb")
    .replace("top_ports:\n", `top_ports:\n${ports.join("")}  - {name: timer_irq, dir: OUTPUT, width: 1}\n`);
  const placed = await request("instantiateIp", { text, moduleName: "timer_apb", instanceName: "u_timer" });
  assert.ok(placed.state.designHierarchy.instances.find(({ instance }) => instance === "u_timer")
    .children.some(({ module }) => module === "timer_top"));
  const wired = await request("connectBus", {
    text: placed.yamlText, sourceGroup: "TOP_INPUTS::bus:apb:s3", targetGroup: "u_timer::bus:apb", bundleBuses: false,
  });
  assert.equal(wired.applied, signals.length);
  assert.equal(wired.skipped, 0);
  assert.deepEqual(wired.widthMismatches, []);
  const edges = new Set(wired.state.edges.flatMap((edge) => edge.signals));
  for (const [name, dir] of signals) {
    const top = `TOP:s3_${name}`;
    const pin = `u_timer.${name}`;
    assert.ok(edges.has(dir === "INPUT" ? `${top} -> ${pin}` : `${pin} -> ${top}`));
  }
  const complete = wired.yamlText.replace("connect:\n", `connect:
  - pin: u_clk_rst.sys_clk -> u_timer.sys_clk
  - pin: u_clk_rst.sys_rst_n -> u_timer.sys_rst_n
  - pin: u_timer.timer_irq -> TOP:timer_irq
`);
  assert.equal((await request("load", { text: complete })).state.stats.drcErrors, 0);
  await generateAndLintSubsystem(request, complete);
});

test("v2 glue RPCs persist inversion and ordered concatenation and emit lintable RTL", { timeout: 60_000 }, async (t) => {
  const { filePath, request } = await subsystemProject(t);
  const original = await request("load", { bundleBuses: false });
  const serial = original.state.edges.find((edge) => edge.targetEndpoint === "u_uart.uart_rx");
  assert.equal(serial.invert, false);
  const [connId] = serial.connIds;
  const inverted = await request("toggleInvert", { connId, invert: true });
  assert.match(inverted.yamlText, /uart_rx -> u_uart\.uart_rx\n    invert: true/);
  const wire = inverted.state.edges.find((edge) => edge.id === serial.id);
  assert.equal(wire.invert, true);
  assert.match(wire.mappingLabel, /~/);

  const target = "u_dma.paddr";
  const address = original.state.edges.find((edge) => edge.targetEndpoint === target);
  const open = await request("disconnect", { text: inverted.yamlText, connIds: address.connIds });
  const sources = ["u_apb_xbar.m0_paddr", "u_apb_xbar.m1_paddr"];
  const concatenated = await request("setConcat", { text: open.yamlText, target, sources });
  assert.match(concatenated.yamlText, /concats:\n  - target: u_dma\.paddr\n    sources: \[u_apb_xbar\.m0_paddr, u_apb_xbar\.m1_paddr\]/);
  await writeFile(filePath, concatenated.yamlText);
  const reloaded = await request("load");
  assert.equal(reloaded.state.stats.drcErrors, 0);
  assert.equal(reloaded.state.wrapperCode, concatenated.state.wrapperCode);
  const code = await generateAndLintSubsystem(request, reloaded.yamlText);
  assert.match(code, /\.uart_rx\s+\(~uart_rx\)/);
  assert.match(code, /\.paddr\s+\(\{m0_paddr, m1_paddr\}\)/);

  const unbound = await request("setConcat", { target, sources: [] });
  assert.doesNotMatch(unbound.yamlText, /^concats:/m);
  const reverted = await request("toggleInvert", { text: unbound.yamlText, connId, invert: false });
  assert.doesNotMatch(reverted.yamlText, /^\s+invert:/m);
  assert.match(reverted.state.wrapperCode, /\.uart_rx\s+\(uart_rx\)/);
});

test("v2 table RPCs round-trip the subsystem connections through CSV and YAML", { timeout: 60_000 }, async (t) => {
  const { filePath, request } = await subsystemProject(t);
  const original = await request("load", { bundleBuses: false });
  const graph = (result) => result.state.edges.map((edge) => (
    [edge.sourceEndpoint, edge.targetEndpoint, edge.netName, edge.widthMapping]
  )).sort();
  const blank = original.yamlText.slice(0, original.yamlText.indexOf("top_ports:")) +
    "top_ports: []\nconnect: []\n" + original.yamlText.slice(original.yamlText.indexOf("waivers:"));
  for (const format of ["csv", "yaml"]) {
    const tablePath = `connections.${format}`;
    const table = await request("exportTable", { outputPath: tablePath, format, text: original.yamlText });
    assert.equal(table.ok, true);
    assert.equal(table.outputPath, join(dirname(original.state.yamlPath), tablePath));
    assert.match(await readFile(table.outputPath, "utf8"), /u_sram\.test_en/);
    const imported = await request("importTable", { tablePath, text: blank, bundleBuses: false });
    assert.equal(imported.imported, table.rows);
    assert.equal(imported.skipped, 0);
    assert.deepEqual(imported.errors, []);
    assert.deepEqual(graph(imported), graph(original));
    assert.equal(imported.state.stats.drcErrors, 0);
    await writeFile(filePath, imported.yamlText);
    assert.deepEqual(graph(await request("load", { bundleBuses: false })), graph(original));
  }
});

async function snapshotFolders(dirs) {
  const entries = [];
  async function walk(dir) {
    const items = (await readdir(dir, { withFileTypes: true })).sort((a, b) => a.name.localeCompare(b.name));
    for (const item of items) {
      const full = join(dir, item.name);
      if (item.isDirectory()) {
        entries.push({ path: full, kind: "dir" });
        await walk(full);
      } else {
        const info = await stat(full);
        const hash = createHash("sha256").update(await readFile(full)).digest("hex");
        entries.push({ path: full, kind: "file", mtimeMs: info.mtimeMs, sha256: hash });
      }
    }
  }
  for (const dir of dirs) await walk(dir);
  return entries;
}

test("v2.1 cross-stack capabilities, zero-disk-pollution Smart Open, stitch plan/apply, previewInstance, prepareSaveAs, and multi_ip Verilator 5.050", { timeout: 90_000 }, async (t) => {
  const demo = join(repo, "examples", "multi_ip_import_demo");
  const targetDirs = ["ip_a_mac", "ip_b_sensor", "loose_rtl"].map((name) => join(demo, name));
  const beforeSnapshot = await snapshotFolders(targetDirs);
  const scratch = await mkdtemp(join(tmpdir(), "soc-composer-v21-e2e-"));
  let backendLog = "";
  const rpc = new RpcClient({ cwd: scratch, pythonPath: python, log: (line) => { backendLog += line; } });
  t.after(async () => {
    rpc.dispose();
    await rm(scratch, { recursive: true, force: true });
    if (backendLog) t.diagnostic(backendLog);
  });

  // 1. Capability handshake
  const caps = await rpc.request("backend.capabilities", {});
  assert.equal(caps.api, 1);
  assert.equal(caps.canvas, 2);
  for (const method of [
    "workspace.inspectTargets", "project.openSmart", "project.planStitch",
    "project.applyStitch", "project.previewInstance", "project.prepareSaveAs",
  ]) {
    assert.ok(caps.methods.includes(method), `missing capability method: ${method}`);
  }

  // 2. Zero-disk-pollution Smart Folder Open across multi_ip_import_demo sub-folders
  const scan = await rpc.request("workspace.inspectTargets", {
    scanId: "e2e-v21-scan",
    targets: targetDirs.map((path) => ({ path, kind: "folder", explicit: true })),
    limits: { files: 1000, bytes: 10_000_000, depth: 16 },
  });
  assert.equal(scan.intent, "composition");
  assert.equal(scan.truncated, false);
  assert.equal(scan.selectedIds.length, 4);

  const draftPath = join(scratch, "virtual_draft.soc.yaml");
  const opened = await rpc.request("project.openSmart", {
    scanId: scan.scanId,
    fingerprint: scan.fingerprint,
    intent: scan.intent,
    candidateIds: scan.selectedIds,
    draftPath,
    bundleBuses: true,
  });
  assert.equal(opened.mode, "draft");
  assert.equal(opened.lossless, true);
  assert.equal(existsSync(draftPath), false, "draftPath must never be written to disk during openSmart");

  const instances = opened.state.designHierarchy.instances;
  assert.deepEqual(
    instances.map((item) => item.module).sort(),
    ["mac_top", "pwm_top", "sensor_hub", "watchdog"],
  );
  const byModule = Object.fromEntries(instances.map((item) => [item.module, item]));
  assert.deepEqual(byModule.mac_top.children.map((c) => c.module), ["mac_core"]);
  assert.deepEqual(byModule.sensor_hub.children.map((c) => c.module), ["sensor_core"]);
  assert.deepEqual(byModule.pwm_top.children.map((c) => c.module), ["pwm_core"]);
  assert.deepEqual(byModule.watchdog.children, []);

  // Verify zero disk pollution on the real source folders
  assert.deepEqual(await snapshotFolders(targetDirs), beforeSnapshot);

  // 3. planStitch -> applyStitch round-trip in memory (promote clk & rst_n to top so broadcast drivers exist)
  const withClk = await rpc.request("project.promoteToTop", {
    filePath: draftPath, text: opened.yamlText, endpoint: `${byModule.mac_top.instance}.clk`, bundleBuses: true,
  });
  const withClkRst = await rpc.request("project.promoteToTop", {
    filePath: draftPath, text: withClk.yamlText, endpoint: `${byModule.mac_top.instance}.rst_n`, bundleBuses: true,
  });
  const scope = { mode: "auto", owners: [] };
  const plan = await rpc.request("project.planStitch", {
    filePath: draftPath, text: withClkRst.yamlText, bundleBuses: true, scope,
  });
  const readyRows = plan.rows.filter((row) => row.status === "ready");
  assert.equal(readyRows.length, 6, `expected 6 clk/rst broadcast rows, got ${JSON.stringify(plan.rows)}`);

  const applied = await rpc.request("project.applyStitch", {
    filePath: draftPath,
    text: withClkRst.yamlText,
    bundleBuses: true,
    scope,
    planId: plan.planId,
    fingerprint: plan.fingerprint,
    selected: readyRows.map((row) => ({ id: row.id })),
  });
  assert.equal(applied.applied, 6);
  assert.equal(applied.state.stats.connections, 8);

  // 4. previewInstance accepts valid override and rejects typo parameter TYPO=2 cleanly
  const sensorInst = byModule.sensor_hub.instance;
  const preview = await rpc.request("project.previewInstance", {
    filePath: draftPath,
    text: applied.yamlText,
    bundleBuses: true,
    instanceName: sensorInst,
    params: { WIDTH: "24" },
  });
  const sensorNode = preview.state.nodes.find((node) => node.id === sensorInst);
  assert.ok(sensorNode, "expected sensor node in preview");
  assert.deepEqual(
    sensorNode.parameters.map((param) => [param.name, param.effective]),
    [["WIDTH", "24"]],
  );
  const sampleDataPin = sensorNode.busGroups.flatMap((group) => group.pins).find((pin) => pin.portName === "sample_data");
  assert.equal(sampleDataPin?.width, 24);

  await assert.rejects(
    rpc.request("project.previewInstance", {
      filePath: draftPath,
      text: applied.yamlText,
      bundleBuses: true,
      instanceName: sensorInst,
      params: { TYPO: "2" },
    }),
    (error) => error.code === -32602 && /TYPO/.test(error.message),
  );

  // 5. prepareSaveAs rebases cleanly without writing files
  const destination = join(scratch, "saved_out", "my_smart_soc.soc.yaml");
  const prepared = await rpc.request("project.prepareSaveAs", {
    filePath: draftPath,
    text: applied.yamlText,
    bundleBuses: true,
    destination,
  });
  assert.equal(existsSync(destination), false, "prepareSaveAs must be pure and not write to disk");
  assert.equal(basename(prepared.outputPath), "soc_top.generated.sv");
  assert.equal(prepared.state.stats.ips, 4);
  assert.equal(prepared.state.stats.connections, 8);

  // Final zero-disk-pollution check
  assert.deepEqual(await snapshotFolders(targetDirs), beforeSnapshot);

  // 6. Strict Verilator 5.050 check on multi_ip_top.soc.yaml
  const multiIpSpec = join(demo, "multi_ip_top.soc.yaml");
  const multiIpLoaded = await rpc.request("project.load", { filePath: multiIpSpec });
  assert.equal(multiIpLoaded.state.stats.drcErrors, 0);
  const multiIpLint = await rpc.request("project.runVerilator", { filePath: multiIpSpec });
  assert.equal(multiIpLint.available, true);
  assert.match(multiIpLint.version, /^Verilator 5\.050\b/);
  assert.equal(multiIpLint.exitCode, 0, multiIpLint.stderr);
  assert.equal(multiIpLint.passed, true, multiIpLint.stderr);
});

test("v2.3.0 RPCs support SV interfaces, CDC/regions, IP sync diff migration, and surgical patch", { timeout: 90_000 }, async (t) => {
  const workspace = await mkdtemp(join(tmpdir(), "soc-composer-v23-rpc-"));
  let backendLog = "";
  const rpc = new RpcClient({ cwd: workspace, pythonPath: python, log: (line) => { backendLog += line; } });
  t.after(async () => {
    rpc.dispose();
    await rm(workspace, { recursive: true, force: true });
    if (backendLog) t.diagnostic(backendLog);
  });

  // 1. SV Interface connectInterface + Verilator lint
  const ifaceRtl = join(workspace, "iface.sv");
  await writeFile(ifaceRtl, [
    "interface apb_if;",
    "  logic [7:0] req, rsp;",
    "  modport master (output req, input rsp);",
    "  modport slave (input req, output rsp);",
    "endinterface",
    "module apb_m (input logic [7:0] a, output logic [7:0] b, apb_if.master m);",
    "  assign m.req = a; assign b = m.rsp;",
    "endmodule",
    "module apb_s (apb_if.slave s);",
    "  assign s.rsp = s.req + 8'd1;",
    "endmodule",
    "",
  ].join("\n"));
  const ifaceSpec = join(workspace, "iface_top.soc.yaml");
  await writeFile(ifaceSpec, [
    "top: iface_top",
    "language: sv",
    "ips:",
    "  u_m: {from: iface.sv, top: apb_m}",
    "  u_s: {from: iface.sv, top: apb_s}",
    "top_ports:",
    "  - {name: a, dir: INPUT, width: 8}",
    "  - {name: b, dir: OUTPUT, width: 8}",
    "connect:",
    "  - pin: TOP:a -> u_m.a",
    "  - pin: u_m.b -> TOP:b",
    "",
  ].join("\n"));
  const ifaceRes = await rpc.request("project.connectInterface", {
    filePath: ifaceSpec, source: "u_m.m", destination: "u_s.s",
  });
  assert.equal(ifaceRes.binding.interfaceType, "apb_if");
  assert.ok(ifaceRes.state.edges.some((edge) => edge.signalKind === "sv_interface" && edge.interfaceType === "apb_if"));
  const ifaceLint = await rpc.request("project.runVerilator", { filePath: ifaceSpec, text: ifaceRes.yamlText });
  assert.equal(ifaceLint.passed, true, ifaceLint.stderr);

  // 2. Dual-clock CDC edges + layout-only saveRegions
  const cdcRtl = join(workspace, "cdc.sv");
  await writeFile(cdcRtl, [
    "module fast_tx (input logic aclk, output logic data_o);",
    "  assign data_o = aclk;",
    "endmodule",
    "module slow_rx (input logic sys_clk, input logic data_i, output logic out_o);",
    "  assign out_o = sys_clk ^ data_i;",
    "endmodule",
    "",
  ].join("\n"));
  const cdcSpec = join(workspace, "cdc_top.soc.yaml");
  await writeFile(cdcSpec, [
    "top: cdc_top",
    "language: sv",
    "ips:",
    "  u_tx: {from: cdc.sv, top: fast_tx}",
    "  u_rx: {from: cdc.sv, top: slow_rx}",
    "top_ports:",
    "  - {name: clk_fast, dir: INPUT, width: 1}",
    "  - {name: clk_slow, dir: INPUT, width: 1}",
    "  - {name: out_o, dir: OUTPUT, width: 1}",
    "connect:",
    "  - clk: TOP:clk_fast -> u_tx.aclk",
    "  - clk: TOP:clk_slow -> u_rx.sys_clk",
    "  - pin: u_tx.data_o -> u_rx.data_i",
    "  - pin: u_rx.out_o -> TOP:out_o",
    "",
  ].join("\n"));
  const cdcLoaded = await rpc.request("project.load", { filePath: cdcSpec });
  assert.deepEqual(cdcLoaded.state.nodes.find((n) => n.id === "u_tx").clockDomains, ["clk_fast"]);
  assert.deepEqual(cdcLoaded.state.nodes.find((n) => n.id === "u_rx").clockDomains, ["clk_slow"]);
  const cdcEdge = cdcLoaded.state.edges.find((e) => e.sourceEndpoint === "u_tx.data_o");
  assert.equal(cdcEdge.cdcCrossing.sourceDomain, "clk_fast");
  assert.equal(cdcEdge.cdcCrossing.targetDomain, "clk_slow");

  const withRegions = await rpc.request("project.saveRegions", {
    filePath: cdcSpec,
    text: cdcLoaded.yamlText,
    regions: [{ id: "r_io", label: "CDC Cluster", nodeIds: ["u_tx", "u_rx"] }],
  });
  assert.equal(withRegions.state.wrapperCode, cdcLoaded.state.wrapperCode);
  assert.deepEqual(withRegions.state.regions, [{ id: "r_io", label: "CDC Cluster", nodeIds: ["u_tx", "u_rx"] }]);
  assert.equal(withRegions.state.nodes.find((n) => n.id === "u_tx").regionId, "r_io");

  // 3. IP syncDiff + applySyncDiff migration
  const ipRtl = join(workspace, "uart_ip.sv");
  await writeFile(ipRtl, "module uart_ip(input logic [7:0] data, output logic tx_en); assign tx_en = ^data; endmodule\n");
  const syncSpec = join(workspace, "sync_top.soc.yaml");
  await writeFile(syncSpec, [
    "top: sync_top",
    "language: sv",
    "ips:",
    "  u_uart: {from: uart_ip.sv, top: uart_ip}",
    "top_ports:",
    "  - {name: data, dir: INPUT, width: 8}",
    "  - {name: tx, dir: OUTPUT, width: 1}",
    "connect:",
    "  - pin: TOP:data -> u_uart.data",
    "  - pin: u_uart.tx_en -> TOP:tx",
    "",
  ].join("\n"));
  const syncLoaded = await rpc.request("project.load", { filePath: syncSpec });
  await writeFile(ipRtl, "module uart_ip(input logic [7:0] data, output logic tx_valid); assign tx_valid = ^data; endmodule\n");
  const diff = await rpc.request("project.syncDiff", { filePath: syncSpec, text: syncLoaded.yamlText });
  assert.equal(diff.hasChanges, true);
  assert.ok(diff.suggestedRenames.some((r) => r.oldPort === "u_uart.tx_en" && r.newPort === "u_uart.tx_valid"));
  const migrated = await rpc.request("project.applySyncDiff", {
    filePath: syncSpec,
    text: syncLoaded.yamlText,
    acceptRenames: [["u_uart.tx_en", "u_uart.tx_valid"]],
  });
  assert.equal(migrated.summary.renamed_connections, 1);
  assert.match(migrated.yamlText, /u_uart\.tx_valid -> TOP:tx/);

  // 4. Surgical patch preserves handwritten comments
  const handwritten = [
    "// Keep this custom header comment",
    "module sync_top (input logic [7:0] data, output logic tx);",
    "  // Keep instance comment",
    "  uart_ip u_uart (.data(data), .tx_valid(tx));",
    "endmodule",
    "",
  ].join("\n");
  const tiedText = migrated.yamlText.replace("  - pin: TOP:data -> u_uart.data\n", "  - tie: u_uart.data = 8'h5A\n");
  const patched = await rpc.request("project.surgicalPatch", {
    filePath: syncSpec,
    text: tiedText,
    oldText: migrated.yamlText,
    originalRtl: handwritten,
  });
  assert.equal(patched.ok, true);
  assert.match(patched.patchedText, /\/\/ Keep this custom header comment/);
  assert.match(patched.patchedText, /\.data\(8'h5A\)/);
  assert.ok(patched.hunks.length >= 1);
});

test("v2.4.0 real Python RPC supports team conventions, IP-XACT round-trip, and bilingual Design Review Pack", async (t) => {
  const { filePath, subsys, request } = await subsystemProject(t);
  const rpc = new RpcClient({ cwd: subsys, pythonPath: python, log: (line) => t.diagnostic(line) });
  t.after(() => rpc.dispose());

  // 1. Capabilities advertise all 5 v2.4.0 RPC methods
  const caps = await rpc.request("backend.capabilities", {});
  for (const method of [
    "project.getTeamConventions",
    "project.saveTeamConventions",
    "project.importIpxact",
    "project.exportIpxact",
    "project.exportReviewPack",
  ]) {
    assert.ok(caps.methods.includes(method), `Missing v2.4 RPC method: ${method}`);
  }

  // 2. getTeamConventions & saveTeamConventions round-trip
  const initial = await request("getTeamConventions");
  assert.deepEqual(initial, { busTemplates: [], naming: null });
  const saved = await request("saveTeamConventions", {
    busTemplates: [
      {
        name: "DMA_CMD",
        display_name: "DMA Cmd",
        signal_class: "bus_ctrl",
        color_hex: "#0d9488",
        master_prefixes: ["m_cmd_"],
        slave_prefixes: ["s_cmd_"],
        min_match_members: 2,
        members: [
          { role: "valid", aliases: ["vld"], direction_from_master: "out", required: true, width_hint: 1 },
          { role: "ready", aliases: ["rdy"], direction_from_master: "in", required: true, width_hint: 1 },
        ],
      },
    ],
    naming: {
      net_template: "{src_inst}_{src_port}",
      header_template: "Copyright (c) 2026 {company}\nAuthor: {author}\nTop: {top_name}",
      author: "SoC QA",
      company: "Acme Semi",
      indent_spaces: 2,
      port_align: true,
      signal_prefix: "",
    },
  });
  assert.equal(saved.teamConventions.busTemplates[0].name, "DMA_CMD");
  assert.equal(saved.state.teamConventions.naming.company, "Acme Semi");
  assert.match(await readFile(filePath, "utf8"), /bus_templates:/);

  // 3. exportIpxact -> importIpxact round-trip
  const exported = await request("exportIpxact", {
    vendor: "acme.semi",
    library: "subsys",
    version: "2.4",
    schemaVersion: "1685-2014",
  });
  assert.equal(exported.vlnv, "acme.semi:subsys:peri_subsys_top:2.4");
  assert.equal(exported.portCount, 19);
  assert.ok(exported.busInterfaceCount >= 1);

  const consumerSpec = join(subsys, "consumer_top.soc.yaml");
  await writeFile(consumerSpec, "top: consumer_top\nlanguage: sv\n");
  const imported = await rpc.request("project.importIpxact", {
    filePath: consumerSpec,
    xmlPath: exported.xmlPath,
    place: true,
  });
  assert.equal(imported.moduleName, "peri_subsys_top");
  assert.equal(imported.portCount, 19);
  assert.ok(imported.canvasState.nodes.some((n) => n.subtitle === "peri_subsys_top"));

  // 4. exportReviewPack (ZH) with custom live SVG + Tie 值 invariant
  const liveSvg = '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="160"><path d="M10 80 L310 80" stroke="#0284c7" stroke-width="2" fill="none"/></svg>';
  const pack = await request("exportReviewPack", {
    lang: "zh",
    canvasSvg: liveSvg,
    author: "QA",
    revision: "v2.4.0",
  });
  assert.equal(pack.summary.signoff_status, "PASS");
  const html = await readFile(pack.htmlPath, "utf8");
  const md = await readFile(pack.markdownPath, "utf8");
  assert.match(html, /Tie 值/);
  assert.match(md, /Tie 值/);
  assert.doesNotMatch(html, /绑值/);
  assert.doesNotMatch(md, /绑值/);
  assert.doesNotMatch(html, /stroke-dasharray/);
});
