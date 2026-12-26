const assert = require("node:assert/strict");
const { join } = require("node:path");
const { test } = require("node:test");
const { requireWithVscode, vscode } = require("./vscodeStub");
const { IpTreeProvider, OPEN_TREE_FILE, REVEAL_RTL_SOURCE } = requireWithVscode("../out/ipTreeProvider");

const root = join(__dirname, "workspace");

test("groups the top wrapper and library and reveals exact top ports and nested RTL", () => {
  const provider = new IpTreeProvider();
  const entries = [
    { kind: "ip_package", id: "ip:dma", label: "dma.f", topModule: "dma_top", sourcePath: "dma.f",
      inCanvas: true, instanceNames: ["u_dma"], hierarchy: [] },
    { kind: "ip_package", id: "ip:timer", label: "timer.f", topModule: "timer_top", sourcePath: "timer.f",
      inCanvas: false, instanceNames: [], hierarchy: [] },
  ];
  const design = {
    topModule: "peri_subsys_top", wrapperFile: "peri_subsys_top.sv", wrapperLine: 5,
    topPorts: [
      { endpoint: "TOP:clk_in", name: "clk_in", direction: "INPUT", width: 1, range: "", verilogLine: 7, yamlLine: 3 },
      { endpoint: "TOP:prdata", name: "prdata", direction: "OUTPUT", width: 32, range: "[31:0]", verilogLine: 8, yamlLine: 4 },
      { endpoint: "TOP:gpio", name: "gpio", direction: "INOUT", width: 8, range: "[7:0]", verilogLine: 9, yamlLine: 5 },
    ],
    instances: [
      {
        instance: "u_dma", module: "dma_top", ipPackage: "dma", ports: 12, params: { DEPTH: "64" },
        wrapperLine: 20, yamlLine: 12, sourceFile: "rtl/dma.sv", sourceLine: 3,
        children: [{
          instance: "u_fifo", module: "dma_fifo", ports: 8, params: {}, sourceFile: "rtl/fifo.sv", sourceLine: 10,
          isBlackbox: false, children: [{
            instance: "u_mem", module: "dma_fifo_mem", ports: 4, params: {}, sourceFile: "rtl/mem.sv", sourceLine: 17,
            isBlackbox: true, children: [],
          }],
        }],
      },
      {
        instance: "u_dma2", module: "dma_top", ipPackage: "dma", ports: 12, params: {},
        wrapperLine: 30, yamlLine: 13, sourceFile: "", sourceLine: 0, children: [],
      },
    ],
  };
  provider.setProject(entries, join(root, "peri_subsys_top.stitch.yaml"), design);

  const wrapperPath = join(root, "peri_subsys_top.sv");
  const [top, library] = provider.getChildren();
  assert.deepEqual(provider.getChildren().map((item) => item.label), ["peri_subsys_top", "IP Library"]);
  assert.equal(top.collapsibleState, vscode.TreeItemCollapsibleState.Expanded);
  assert.equal(top.description, "Top Wrapper · 2 IPs");
  assert.deepEqual(top.command.arguments, [wrapperPath, 5]);
  const [ports, dma, dma2] = provider.getChildren(top);
  assert.equal(ports.label, "Top Ports (3)");
  assert.equal(ports.collapsibleState, vscode.TreeItemCollapsibleState.Collapsed);
  assert.deepEqual(provider.getChildren(ports).map((item) => [item.label, ...item.command.arguments]), [
    ["▶ clk_in", wrapperPath, 7],
    ["◀ prdata [31:0]", wrapperPath, 8],
    ["◆ gpio [7:0]", wrapperPath, 9],
  ]);
  assert.equal(dma.label, "u_dma : dma_top");
  assert.equal(dma.description, "DEPTH=64");
  assert.equal(dma.collapsibleState, vscode.TreeItemCollapsibleState.Collapsed);
  assert.equal(dma.contextValue, "hierarchyContainer");
  assert.deepEqual(dma.instancePath, ["u_dma"]);
  assert.equal(dma.instanceName, "u_dma");
  assert.deepEqual(dma.command.arguments, [join(root, "rtl/dma.sv"), 3, 20]);
  assert.equal(dma2.description, "dma");
  assert.equal(dma2.contextValue, "hierarchyNode");
  assert.equal(dma2.instanceName, "u_dma2");
  assert.deepEqual(dma2.command.arguments, [wrapperPath, 30, 30]);

  const [fifo] = provider.getChildren(dma);
  const [mem] = provider.getChildren(fifo);
  assert.equal(fifo.label, "u_fifo : dma_fifo");
  assert.equal(fifo.contextValue, "rtlHierarchyContainer");
  assert.equal(fifo.instanceName, undefined);
  assert.deepEqual(fifo.instancePath, ["u_dma", "u_fifo"]);
  assert.deepEqual(fifo.command.arguments, [join(root, "rtl/fifo.sv"), 10]);
  assert.equal(mem.label, "u_mem : dma_fifo_mem");
  assert.equal(mem.description, "Blackbox");
  assert.equal(mem.collapsibleState, vscode.TreeItemCollapsibleState.None);
  assert.equal(mem.contextValue, "rtlHierarchyNode");
  assert.equal(mem.instanceName, undefined);
  assert.deepEqual(mem.command.arguments, [join(root, "rtl/mem.sv"), 17]);

  assert.equal(library.collapsibleState, vscode.TreeItemCollapsibleState.Expanded);
  const [placed, timer] = provider.getChildren(library);
  assert.match(placed.description, /IN CANVAS/);
  assert.match(timer.description, /Unplaced/);
  assert.equal(timer.topModule, "timer_top");
  assert.equal(timer.contextValue, "ipPackage");
  assert.equal(timer.instanceName, undefined);

  provider.setLanguage("zh");
  const [localizedTop, localizedLibrary] = provider.getChildren();
  assert.equal(localizedTop.id, top.id);
  assert.equal(localizedTop.description, "顶层封装 · 2 IPs");
  assert.equal(localizedLibrary.label, "IP 库");
  assert.equal(provider.getChildren(localizedTop)[0].label, "顶层端口 (3)");
  provider.setProject([entries[0]], join(root, "peri_subsys_top.stitch.yaml"), design);
  assert.equal(provider.getChildren()[1].collapsibleState, vscode.TreeItemCollapsibleState.Collapsed);
});

test("renders one IP package with recursively expandable hierarchy and exact source targets", () => {
  const provider = new IpTreeProvider();
  provider.setProject([{
    kind: "ip_package", id: "ip:dma", label: "dma.f", topModule: "dma_top", sourcePath: "dma.f",
    inCanvas: true, instanceNames: ["u_dma"],
    hierarchy: [{
      instance: "u_ctrl", module: "dma_ctrl", sourceFile: "rtl/dma.sv", sourceLine: 21,
      ports: 12, params: {}, isBlackbox: false,
      children: [{
        instance: "u_timer", module: "timer", sourceFile: "rtl/timer.sv", sourceLine: 5,
        ports: 2, params: {}, isBlackbox: false, children: [],
      }],
    }],
  }], join(root, "soc_top.yaml"));

  const [ip] = provider.getChildren();
  assert.equal(ip.label, "dma.f");
  assert.equal(ip.description, "IP Top: dma_top · IN CANVAS");
  assert.equal(ip.topModule, "dma_top");
  assert.equal(ip.contextValue, "ipPackage");
  assert.equal(ip.collapsibleState, vscode.TreeItemCollapsibleState.Collapsed);
  const [ctrl] = provider.getChildren(ip);
  assert.equal(ctrl.label, "u_ctrl : dma_ctrl");
  assert.equal(ctrl.contextValue, "rtlHierarchyNode");
  assert.equal(ctrl.instancePath, undefined);
  assert.equal(ctrl.command.command, REVEAL_RTL_SOURCE);
  assert.deepEqual(ctrl.command.arguments, [join(root, "rtl/dma.sv"), 21]);
  const [timer] = provider.getChildren(ctrl);
  assert.equal(timer.id, "ip:dma/u_ctrl/u_timer");
  assert.deepEqual(timer.command.arguments, [join(root, "rtl/timer.sv"), 5]);
  assert.equal(timer.collapsibleState, vscode.TreeItemCollapsibleState.None);

  provider.setLanguage("zh");
  const [localized] = provider.getChildren();
  assert.equal(localized.id, ip.id);
  assert.equal(localized.description, "IP 顶层: dma_top · 已加入画布");
  assert.equal(localized.children[0].command.title, "跳转到 RTL 源码");
  assert.deepEqual(localized.children[0].command.arguments, ctrl.command.arguments);
});

test("contributes the drill-down command inline for hierarchy containers", () => {
  const { commands, menus } = require("../package.json").contributes;
  assert.ok(commands.some((command) => command.command === "socComposer.popHierarchy"));
  assert.deepEqual(menus["view/item/context"].find((entry) => entry.command === "socComposer.drillIntoInstance"), {
    command: "socComposer.drillIntoInstance",
    when: "view == socComposer.ipHierarchy && viewItem =~ /^(hierarchyContainer|rtlHierarchyContainer)$/",
    group: "inline",
  });
});

test("contributes the placed instance lifecycle commands to the hierarchy context menu", () => {
  const { commands, menus } = require("../package.json").contributes;
  for (const [id, title] of [
    ["socComposer.renameInstance", "Rename Instance..."],
    ["socComposer.duplicateInstance", "Duplicate Instance"],
    ["socComposer.removeInstance", "Remove Instance from Canvas"],
  ]) {
    assert.equal(commands.find((item) => item.command === id).title, title);
    const entry = menus["view/item/context"].find((item) => item.command === id);
    assert.equal(entry.when, "view == socComposer.ipHierarchy && viewItem =~ /^hierarchy/ && socComposer.canAdd");
    assert.notEqual(entry.group, "inline");
  }
});

test("lists unique workspace project and filelist entries before loading a project", () => {
  const provider = new IpTreeProvider();
  provider.setWorkspace({ projects: ["soc_top.yaml", "soc_top.yaml"], filelists: ["rtl/dma.f"] }, root);
  const items = provider.getChildren();
  assert.deepEqual(items.map((item) => item.label), ["soc_top.yaml", "dma.f"]);
  assert.equal(items[0].command.command, OPEN_TREE_FILE);
  assert.equal(items[0].command.arguments[0].fsPath, join(root, "soc_top.yaml"));
  assert.equal(items[1].contextValue, "workspaceFile");
  assert.equal(items[1].description, "rtl");
});

test("propagates session context, packageId, unresolved issues, and workspace section", () => {
  const provider = new IpTreeProvider();
  provider.setWorkspace({ projects: ["other.soc.yaml"], filelists: [] }, root);
  const ctx = { sessionId: "sess-1", revision: 4, instancePath: ["u_sub"] };
  const entries = [
    { kind: "ip_package", id: "pkg:uart", label: "uart.sv", topModule: "uart_top", sourcePath: "rtl/uart.sv",
      inCanvas: false, instanceNames: [], hierarchy: [] },
  ];
  const design = {
    topModule: "sub_top", wrapperFile: "sub_top.sv", wrapperLine: 1,
    topPorts: [],
    instances: [{
      instance: "u_core", module: "core", ipPackage: "core", ports: 2, params: {},
      wrapperLine: 10, yamlLine: 4, sourceFile: "rtl/core.sv", sourceLine: 2, children: [],
    }],
  };
  const issues = [{ code: "UNRESOLVED", severity: "error", message: "Missing module foo", path: "rtl/sub_top.sv", line: 12 }];
  provider.setProject(entries, join(root, "sub.soc.yaml"), design, ctx, { issues, editable: false });

  const roots = provider.getChildren();
  assert.deepEqual(roots.map((item) => item.label), ["sub_top", "IP Library", "Unresolved Issues", "Workspace"]);
  const [, inst] = provider.getChildren(roots[0]);
  assert.deepEqual(inst.instancePath, ["u_sub", "u_core"]);
  assert.deepEqual(inst.ctx, ctx);
  assert.equal(inst.contextValue, "rtlHierarchyNode");
  const [pkg] = provider.getChildren(roots[1]);
  assert.equal(pkg.packageId, "pkg:uart");
  assert.deepEqual(pkg.ctx, ctx);
  assert.equal(pkg.contextValue, "ipPackageReadonly");
  const [issueItem] = provider.getChildren(roots[2]);
  assert.equal(issueItem.label, "Missing module foo");
  assert.deepEqual(issueItem.command.arguments, [join(root, "rtl/sub_top.sv"), 12]);
});
