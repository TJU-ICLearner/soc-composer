# SoC Composer v2.4.0 for VS Code user manual

[Quickstart](SoC_Composer_Quickstart.md) · [Spec YAML](#spec-yaml) · [Team conventions & IP-XACT](#custom-bus-templates-ip-xact-and-design-review-pack) · [Canvas wiring](#canvas-wiring) · [Design rules](#design-rules-and-quick-fixes) · [Commands and shortcuts](#commands-and-shortcuts) · [Troubleshooting](#troubleshooting)

## Workbench architecture

| Area | What you do there |
| --- | --- |
| **Left · IP & Hierarchy** | Expand the wrapper, top ports, placed IP, and nested RTL instances. Use **IP Library** to find imported IP and place its top module. Selecting a tree row reveals the associated RTL. |
| **Middle · RTL-first wrapper editor** | Read and edit the generated `.v` or `.sv` wrapper. Saving supported structural edits reverse-syncs the canvas and spec. When starting from an existing design, use **Reverse-Import Existing Top Wrapper...** and supply its RTL sources. |
| **Right · IP Canvas** | Inspect and edit wiring, promote IP pins to wrapper ports, and drill into nested modules. React Flow renders the diagram and ELK computes node placement and wire routing. **Fold Buses** switches between protocol bundles and their individual pins. |
| **Background · Spec and Python backend** | The `.soc.yaml` or `.stitch.yaml` spec is the single source of truth after synchronization. Open it with **YAML** or **Open Spec YAML**. Canvas edits update the spec and wrapper. The extension uses JSON-RPC to call the Python backend, which uses `pyslang` to elaborate RTL, runs integration DRC, generates the wrapper, and invokes Verilator for lint. |

Use the canvas or spec for changes to integration intent. To edit the wrapper directly, keep changes structural and inspect the resulting spec diff after saving. For a nested instance with no spec, **↳ Enter** opens a read-only view of its RTL. **Make Editable** creates a sub-spec after reverse import. The breadcrumb shows the active hierarchy level.

## Spec YAML

`.soc.yaml` and `.stitch.yaml` use the same line-addressable YAML dialect. Use spaces for indentation, preserve HDL spelling in parameter and literal values, and quote strings with YAML punctuation where needed. Relative source and output paths are resolved against the spec directory. Endpoint references are case-sensitive and use `instance.port` for IP pins and `TOP:port` for wrapper pins.

### Wrapper, catalog, and ports

| Key | Shape and meaning |
| --- | --- |
| `top` | Wrapper module identifier. Defaults to `top_wrapper`. |
| `language` | `verilog` (default) or `sv` (`systemverilog` is equivalent). |
| `ansi` | Boolean controlling ANSI-style port declarations. Defaults to `true`. |
| `output` | Wrapper output path. If omitted, the backend derives the filename and extension from the top name and language. |
| `sources` | Sequence of extra RTL paths. |
| `include_paths`, `defines` | Sequences of include directories and macro definitions, such as `FEATURE=1`. An imported filelist carries its own preprocessing options. |
| `packages` | Map keyed by IP package name. Each declaration uses `from` for a filelist, directory, RTL file, or list of RTL files. Set `top` to choose the package's top module. |
| `ips` | Map keyed by instance name. Use `from` to import its sources inline or `package` to reference a catalog entry. Use `top` to select the module when importing inline. You can give an inline import a reusable package name with `package`. |
| `ips.<instance>.params` | Map of HDL parameter names to override values or expressions, for example `CLKS_PER_BIT: 8`. |
| `top_ports` | Sequence of maps with `name` and `dir` (`INPUT`, `OUTPUT`, or `INOUT`). Optional fields are `width` (default `1`), `signed` (default `false`), `range`, `data_type`, and `description`. |

```yaml
top: peri_subsys_top
language: sv
output: peri_subsys_top.sv
ips:
  u_uart:
    from: ip/uart_ip/filelist.f
    top: uart_top
    params:
      CLKS_PER_BIT: 8
top_ports:
  - {name: uart_rx, dir: INPUT, width: 1}
  - {name: uart_tx, dir: OUTPUT, width: 1}
connect:
  - pin: TOP:uart_rx -> u_uart.uart_rx
  - pin: u_uart.uart_tx -> TOP:uart_tx
float:
  - u_uart.rx_overrun
```

The full [peripheral subsystem spec](../examples/subsys_demo/peri_subsys_top.stitch.yaml) includes the clock and reset fan-out, APB and memory bundles, an inout, and a tie-off.

### Connections, layout, and waivers

`connect` is a sequence of maps. Each item names one wiring rule.

| Rule | Example | Effect |
| --- | --- | --- |
| `pin` | `TOP:uart_rx -> u_uart.uart_rx` | Connects one source to one sink. The right-hand side can also be a list of sinks. |
| `clk`, `rst` (or `reset`) | `u_clk_rst.sys_clk -> [u_dma.sys_clk, u_uart.sys_clk]` | Fans a clock or reset out to individual pins. |
| `bus` | `u_apb_xbar.m0 <-> u_dma.apb` | Matches compatible members of two bundles. Top-level bundles use `TOP:<prefix>`. |
| `inout` | `TOP:gpio_io <-> u_spi.gpio_io` | Joins bidirectional endpoints in one net with equal widths. |
| `tie` | `u_sram.test_en = 1'b0` | Drives an instance input with a constant HDL literal. |

For a mapped pin, set `mapping` on the same item as the rule. Use `msb` and `lsb` for a part select, `lsb` for a bit index, or `pad` for custom extension. Use `net` to name the internal wire. Set `invert: true` on a directed connection to apply bitwise `~` to its mapped source expression. Omit `invert` to use the source as mapped.

| Key | Shape and meaning |
| --- | --- |
| `float` | Sequence of instance output refs that are intentionally open. An entry creates an endpoint-scoped `FLOATING_OUTPUT` waiver with reason `Intentional NC`. The canvas shows **⊘ NC**. |
| `concats` | Sequence of bindings with a sink endpoint (`target`), an ordered list of driver endpoints (`sources`), and an optional `comment`. Source widths must add up to the sink width, with the first source occupying its most significant bits. |
| `connect[].net` | Net name on a connection rule. The backend derives the net graph from `connect`. A normal net has one driver and its sinks, and an inout net groups peer endpoints. Instance names, top ports, and internal net names share the wrapper's HDL namespace. |
| `layout` | Map of canvas node IDs to finite numeric `{x, y}` positions. For example, `u_dma: {x: 480, y: 120}` under `layout` records that instance's position. The positions affect the diagram. |
| `waivers` | Sequence of maps with `rule` and `reason`. Optional `instance` and `port` default to `*`. Use `instance: TOP` for wrapper ports. Scope the waiver to the narrowest endpoint that justifies it. |
| `bus_templates` | Optional sequence of custom private bus protocol templates (`name`, `display_name`, `signal_class`, `color_hex`, `master_prefixes`, `slave_prefixes`, `min_match_members`, `members`). Matched ahead of built-in protocols on Canvas and during Auto-Stitch. |
| `naming` | Optional team RTL naming and header convention map (`net_template`, `header_template`, `author`, `company`, `indent_spaces`, `port_align`, `signal_prefix`). |

This fragment combines the subsystem demo's address mapping and waiver with an inverted input and a new two-bit IRQ output. The coordinate applies to the DMA card.

```yaml
top_ports:
  - {name: uart_rx, dir: INPUT, width: 1}
  - {name: irq_pair, dir: OUTPUT, width: 2}
connect:
  - pin: u_apb_xbar.m0_paddr -> u_dma.paddr
    mapping: EXTEND_ZERO
    net: dma_addr
  - pin: TOP:uart_rx -> u_uart.uart_rx
    invert: true
concats:
  - target: TOP:irq_pair
    sources: [u_uart.uart_irq, u_dma.dma_irq]
layout:
  u_dma: {x: 480, y: 120}
waivers:
  - {rule: FLOATING_OUTPUT, instance: u_uart, port: rx_overrun, reason: "Intentional NC"}
```

## Custom Bus Templates, IP-XACT, and Design Review Pack

### Custom Bus Templates & Team Naming (`bus_templates` / `naming`)

Use **SoC Composer: Configure Custom Bus Templates & Team Naming** (`socComposer.configureBusTemplates`) to insert a starter custom bus protocol and team file-header block into `.soc.yaml`, or edit the `bus_templates` and `naming` sections directly:

```yaml
bus_templates:
  - name: CUSTOM_CMD
    display_name: Custom Command Bus
    signal_class: bus_ctrl
    color_hex: "#0d9488"
    master_prefixes: [m_cmd_]
    slave_prefixes: [s_cmd_]
    min_match_members: 2
    members:
      - role: valid
        aliases: [vld]
        direction_from_master: out
        required: true
        width_hint: 1
      - role: ready
        aliases: [rdy]
        direction_from_master: in
        required: true
        width_hint: 1
naming:
  net_template: "{src_inst}_{src_port}"
  header_template: "Copyright (c) 2026 {company}\nAuthor: {author}\nModule: {top_name} ({hdl_lang})"
  author: SoC Integration Team
  company: Acme Silicon
  indent_spaces: 2
  port_align: true
```

Supported placeholders for `net_template`: `{src_inst}`, `{src_port}`, `{dst_inst}`, `{dst_port}`, `{bus}`, `{role}`, `{top}`. Supported placeholders for `header_template`: `{top_name}`, `{hdl_lang}`, `{tool_version}`, `{author}`, `{company}`, `{date}`.

### IEEE 1685 IP-XACT Import & Export

- **Import (`socComposer.importIpxact`)**: Right-click any `.xml` file in the Explorer or run **Import IEEE 1685 IP-XACT XML...** to parse IEEE 1685-2009 (`spirit:`) or 1685-2014 (`ipxact:`) components (ports, vector bounds/parameters, bus interfaces, and RTL file sets) into the project library and optionally place an instance on the Canvas.
- **Export (`socComposer.exportIpxact`)**: Run **Export IEEE 1685 IP-XACT XML...**, choose `1685-2014` or `1685-2009`, and write `<top_module>.ipxact.xml` with inferred VLNV metadata, top-level ports, parameters, and bus interfaces.

### One-Click Design Review Pack Export

Click **📋 Review** (**📋 评审包**) in the Canvas toolbar or run **Export Design Review Pack (MD / HTML / SVG)...** (`socComposer.exportReviewPack`) to generate three synchronized artifacts in `review_pack/`:

- `<top>_review_pack.md` — GitHub-Flavored Markdown report
- `<top>_review_pack.html` — Self-contained, print-ready HTML sign-off report with embedded solid-wire SVG, KPI cards, Top-Level Pinout, IP Hierarchy, SV Interfaces, Tie Values (`Tie 值`), Intentional NC (`⊘ NC`), DRC/CDC sign-off audit, and unconnected port checklist
- `<top>_architecture.svg` — Standalone solid-wire schematic SVG (captured directly from the live Canvas when exported from the toolbar)

## Canvas wiring

Drag from a source socket to a sink socket. Use **Fold Buses** to expose bundle sockets for bus-to-bus matching. Inspect proposed or skipped members of a **Smart Auto-Connect** and resolve incompatible widths individually. A top-level input drives the design and a top-level output consumes an internal signal. An inout joins peers on a shared bidirectional net.

On an unconnected input, **⊥ Tie** opens the literal editor. An existing tie appears as a stub with its value and can be reopened to edit or clear it. For an unconnected output, **⊘ NC** records intentional float. These stubs are drawn at the external sockets of the IP card. Use **↗ Top** to expose an IP pin on a wrapper port.

### Signal classes and visual encoding

All seven classes use solid strokes. Buses use a heavier line, IRQ/sideband has an arrow at the destination, and inout has arrows at both ends. DRC state can accent a wire and selecting a legend row dims the other classes.

| Legend label | Wire color | Typical use |
| --- | --- | --- |
| Clock · 时钟 | Cyan | Clock and divided clock distribution |
| Reset · 复位 | Rose | Reset distribution |
| Control Bus · 控制总线 | Emerald | APB or other control bus |
| Data / MEM Bus · 数据总线 | Violet | SRAM, FIFO, or memory data bus |
| IRQ / Sideband · 中断/边带 | Amber | Interrupts and sideband signals |
| Inout (Bi-dir) · 双向 | Magenta | Shared bidirectional ports such as GPIO |
| General Signal · 普通信号 | Slate | Other individual wires |

### Cross-width mapping and glue logic

Equal-width pins use `FULL` by default. For unequal widths, click an existing wire's mapping badge or connect the pins to open **Width Mapping**. Review the emitted expression and choose **Apply & Sync Code**. Examples use an unsigned vector named `src`.

| Mapping | Condition | Example emitted expression |
| --- | --- | --- |
| `EXTEND_ZERO` | Destination wider | 8 → 16, `{{8{1'b0}}, src}` |
| `EXTEND_SIGN` | Destination wider. Replicates the source MSB. | 8 → 16, `{{8{src[7]}}, src}` |
| `EXTEND_CUSTOM` | Destination wider. `pad` must supply exactly the missing bits using `0`, `1`, `x`, or `z`. | 4 → 8, `{4'b1010, src}` |
| `TRUNCATE` | Destination narrower. Keeps the low bits. | 8 → 4, `src[3:0]` |
| `PART_SELECT` | `0 <= lsb <= msb < source width` and slice width equals destination width | 8 → 4, `src[6:3]` |
| `BIT_SELECT` | Vector source and a one-bit destination. Choose a valid index. | 8 → 1, `src[5]` |

Use **~ Invert** on a directed wire when an active-low control needs to drive an active-high input. This emits a bitwise `~` on the mapped source expression. In **Concatenate Signals**, add driver endpoints in MSB-to-LSB order, check the total against the sink width, and review the expression before applying. The generator emits `{a, b}` at the sink, with `a` on the high bits and `b` on the low bits. Keep one driver per sink, including ties and concat bindings, and check the generated expression whenever you change the RTL widths.

## Design rules and Quick Fixes

The backend publishes DRC findings to **Problems** and annotates the related wrapper, spec, or RTL source. Use **Quick Fix...** over a diagnostic to locate it in the canvas or apply a supported action. An applicable finding can also be waived with a reason. **Run Verilator Lint** checks the emitted wrapper with the source files and preprocessing options for the design.

| Rule | Default | What to check or fix |
| --- | --- | --- |
| `INSTANCE_ERROR` | Error | Correct the selected IP top, parameter overrides, or dependencies so the instance elaborates. |
| `UNCONNECTED_INPUT` | Error | Connect a driver. For an eligible input, use **Connect from Wrapper Top Port** or **Tie-off 0** if zero is the required value. |
| `FLOATING_OUTPUT` | Warning | Connect a sink, use **Export to Wrapper Top Port**, or deliberately mark the output **⊘ NC**. |
| `UNKNOWN_WIDTH` | Error | Resolve width expressions, macro definitions, parameters, or include paths. |
| `UNRESOLVED_TYPE` | Error | Supply the interface or type declaration and required dependencies. Check whether the port type is supported. |
| `UNCONNECTED_INOUT` | Error | Join the port to a compatible inout with the same width. |
| `TOP_PORT_UNUSED` | Warning | Wire the wrapper port or remove it if it is outside the interface contract. |
| `NO_DRIVER` | Error | Restore the source endpoint or rebuild the net from a valid driver. |
| `DIRECTION_MISMATCH` | Error | Reconnect a valid source and sink. Wrapper inputs and IP outputs are sources. |
| `MULTIPLE_DRIVERS` | Error | Keep a single driver per sink. Remove conflicting wires or tie-offs and share one net for a driver's fan-out. |
| `INOUT_CONFLICT` | Error | Give the inout endpoints one shared inout net with at least two members and remove conflicting directed wiring. |
| `WIDTH_MISMATCH` | Error | Select a valid width mapping or fix the width in RTL. For inouts, match widths on both sides. |
| `TYPE_MISMATCH` | Error or warning | Match the elaborated HDL types and interface modports. Review signedness or other reported type differences even when the connection can be emitted. |
| `STALE_CONNECTION` | Error | Reconcile the connection after a port, module, or net change. Refresh and reconnect using the current endpoints. |

## Commands and shortcuts

Focus the IP Canvas for canvas keyboard shortcuts.

| Shortcut | Action |
| --- | --- |
| `⌘F` / `Ctrl+F` | Find an IP, port, or net on the current canvas. |
| `⌘Z` / `Ctrl+Z` | Undo a canvas edit. |
| `⌘⇧Z` / `Ctrl+Shift+Z` | Redo a canvas edit. |
| `Delete` or `Backspace` | Disconnect the selected wire on an editable canvas. |
| `Esc` / `Alt+←` | Return to the parent view when drilled in. `Esc` first dismisses an open editor or popover. |
| `⌘⇧P` / `Ctrl+Shift+P` | Open the VS Code Command Palette. |

Filter the Command Palette by **SoC Composer**.

| Command | Action |
| --- | --- |
| **Preview Canvas** | Open the active wrapper or spec in the workbench. |
| **Switch Project** · **Refresh IP & Hierarchy** | Select a different design or refresh the current workspace and tree. |
| **Import IP Filelist or RTL...** | Add RTL sources or a filelist to the IP library. |
| **Reverse-Import Existing Top Wrapper...** | Build a spec from an existing structural wrapper and its RTL sources. |
| **Smart Auto-Connect** | Apply compatible clock, reset, and bus matches and review skipped connections. |
| **Generate Wrapper (.v/.sv)** · **Open Spec YAML** | Regenerate the HDL or open the spec behind the canvas. |
| **Run Verilator Lint** | Lint the wrapper with the project's source and preprocessing options. |
| **Search IP / Port / Net on Canvas** · **Return to Parent Level** | Locate an item or move up in the hierarchy. |
| **Export Schematic as SVG** · **Export Schematic as PNG** | Export the diagram as a vector or raster image. |
| **Export Design Review Pack (MD / HTML / SVG)...** | Generate Markdown, standalone HTML, and solid-wire SVG sign-off documentation (also available via the Canvas toolbar). |
| **Import IEEE 1685 IP-XACT XML...** · **Export IEEE 1685 IP-XACT XML...** | Import IEEE 1685-2009/2014 IP-XACT components (also via `.xml` Explorer context menu) or export the top wrapper as IP-XACT XML. |
| **Configure Custom Bus Templates & Team Naming** | Insert a starter custom bus template and team RTL header convention into `.soc.yaml` or open the spec directly. |
| **Export Connection Table (CSV / YAML / JSON)** · **Import Connection Table (CSV / YAML / JSON)** | Exchange wiring data with a review or automation workflow. Review the spec diff after importing. |
| **Toggle Language (EN / 中文)** · **Toggle Canvas Theme (Light / Dark)** | Change the presentation of the workbench. |
| **Undo Canvas Edit** · **Redo Canvas Edit** | Revisit the current canvas's edit history. |

In the hierarchy tree, use the row actions for **Add IP Top to Canvas**, **Drill Into IP Canvas**, **Rename Instance...**, **Duplicate Instance**, and **Remove Instance from Canvas**. DRC quick fixes appear through VS Code diagnostics.

## Troubleshooting

### Backend cannot start

Run `uv sync` from the backend repository root and check the environment with `uv run rtl-studio doctor`. A VSIX installation still needs the matching Python backend. The optional `gui` extra is for the desktop workbench.

Set **SoC Composer › Python Path** (`socComposer.pythonPath`) to the Python executable inside the backend's `.venv` if the HDL workspace is separate. Use `.venv/bin/python` on macOS/Linux or `.venv\Scripts\python.exe` on Windows, with the absolute path when the virtual environment is outside the HDL workspace. The autodetector searches for `.venv` from the project directory and workspace root, up to four parents, then tries `rtl-studio`, `uv`, and `python3`. The **SoC Composer** output channel shows backend diagnostics.

### Verilator is missing or lint fails

Check `verilator --version` in the environment that launched VS Code and restart the extension host after changing its `PATH`. For missing modules or macros, check that your IP filelists carry the right RTL sources, includes, and defines. Open **Problems** to review lint output alongside the spec and wrapper.

`socComposer.autoVerilatorOnSave` enables lint on save. `socComposer.autoGenerateWrapper` controls wrapper regeneration on spec saves.

### A filelist resolves relative paths unexpectedly

The backend expands `$VAR` and `${VAR}` from its own process environment. Set required variables before starting VS Code or use paths relative to the filelist. Quote paths containing spaces. The first filelist's directory is the default invocation base.

| Form | Resolution |
| --- | --- |
| `-f nested/list.f` | Resolves the nested list and its relative entries against the original invocation base. |
| `-F nested/list.f` | Resolves the nested list against the containing list's directory and that list's relative entries against its own directory. |
| `+incdir+dir` / `-I dir` | Adds an include directory relative to the current list's resolution base. |
| `+define+NAME=VALUE` / `-DNAME=VALUE` | Supplies definitions to RTL preprocessing. |
| `-v file` / `-y dir` / `+libext+.sv+.v` | Adds explicit library files or resolves library directories with the configured extensions. |

Resolve undefined variables, missing files, and include cycles in the order reported. If a list has multiple independent modules, set the intended IP `top` explicitly in its package or instance declaration.
