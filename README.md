# SoC Composer

> Visual IP/SoC Integration & RTL Co-Debugging Workbench for VS Code (`TJU-ICLearner/soc-composer`)

**SoC Composer** brings RTL-first IP/SoC assembly directly into VS Code: browse multi-level Design Hierarchy on the left, edit live SystemVerilog/Verilog top wrappers in the center, and wire/inspect IPs and colored Top Boundary Ports on an interactive Light/Dark schematic canvas on the right — backed by `pyslang` and `Verilator`.

## VS Code Extension Quickstart (Recommended)

Prerequisites: Node.js/npm, Python 3.12, `uv`, `Verilator`, and VS Code (`code` CLI).

```sh
uv sync
./scripts/build_vsix.sh
code --install-extension vscode-ext/out/soc-composer-1.3.0.vsix
```

### Try the Multi-IP Subsystem Demo (`examples/subsys_demo/`)

1. Open this repository in VS Code and open **`examples/subsys_demo/peri_subsys_top.sv`** (or `peri_subsys_top.stitch.yaml`).
2. Click **⚡ Preview Canvas** in the editor title bar (or run **SoC Composer: Preview Canvas**).
3. Explore the 3-column workbench:
   - **Left (`IP & Hierarchy`)**: Full `peri_subsys_top` Design Hierarchy — Top Wrapper, `Top Ports`, all 6 placed IPs (`u_clk_rst`, `u_apb_xbar`, `u_dma` with 3-level `u_fifo -> u_mem` sub-modules, `u_uart`, `u_spi`, `u_sram`), plus the `IP Library` with unplaced `timer_ip` ready to add to the canvas.
   - **Middle (RTL-First Wrapper)**: `peri_subsys_top.sv` opens by default with live bidirectional sync. Canvas edits update the wrapper and background `.soc.yaml` / `.stitch.yaml` atomically; manual edits to `peri_subsys_top.sv` reverse-sync back to the canvas on save. Click **`</> YAML`** anytime to inspect the declarative spec directly.
   - **Right (Interactive IP Canvas)**: Dual **Light EDA Blueprint** & **Dark Obsidian** themes (follows VS Code theme automatically, or toggle live with **`☀ / ☾`**), colored Top Boundary Rails (**`▶ TOP INPUTS`** emerald, **`◀ TOP OUTPUTS`** amber, **`◆ TOP INOUTS`** violet), in-place bus folding/unfolding, one-click **`↗ Top`** promotion & drag-to-edge, width mapping popover, `EN / 中文` toggle, and one-click **Verilator** lint.

All signal wires are solid. The collapsible **Signal Legend** maps cyan to clocks, rose to resets, emerald to control buses (APB), violet to data buses (SRAM/MEM), amber to interrupts (one arrow), magenta to bidirectional signals (two arrows), and slate to general signals. Click a legend row to highlight that signal class and dim the others.

In v1.3, use **⊥ Tie** to set a constant on an input or **⊘ NC** to mark an output intentionally unconnected. Click a wire’s width-mapping badge to edit its mapping. When Smart Connect finds unequal widths, choose **Map Width** in the result banner to resolve the mismatch.

Click **↳ Enter** on an IP card with children to inspect its internal connections and open its RTL. Use the breadcrumb to jump to an ancestor, or press **Esc** or click **← Back** to go up one level. **Make Editable** creates a subproject spec for the inspected IP while preserving its source RTL.

### Supported Project Specs & Settings

- Supported spec files: `*.soc.yaml`, `*.composer.yaml`, `*.stitch.yaml`, `soc_top.yaml`, and legacy `*.rtlis` / `*.ldrit`.
- Extension settings:
  - `socComposer.pythonPath` — Custom Python path (auto-discovers `.venv` up to 4 parents, then `rtl-studio`, `uv`, `python3`).
  - `socComposer.language` — `en` or `zh` (keeps EDA/RTL terms in English).
  - `socComposer.theme` — `auto`, `light`, or `dark`.
  - `socComposer.bundleBuses` — Fold compatible protocol signals into bus bundles by default.
  - `socComposer.autoGenerateWrapper` — Regenerate wrapper when saving spec YAML.
  - `socComposer.autoVerilatorOnSave` — Automatically run Verilator lint on wrapper/spec save.

---

## Core Engine, CLI & Standalone PySide6 Workbench

Under the hood, SoC Composer is powered by the **RTL Integration Studio** (`rtl-studio`) Python engine. It parses RTL with `pyslang`, tracks endpoints, nets, tie-offs, and width mappings, runs 14 design rule checks (DRC), emits ANSI / non-ANSI Verilog-2001 or SystemVerilog wrappers, and lints them with Verilator.

### Standalone Quickstart

Install Python 3.12, `uv`, and `Verilator`. PySide6 is optional for headless/VS Code use.

```sh
uv sync --python 3.12 --extra gui
uv run rtl-studio doctor
uv run rtl-studio gui --example
```

1. **IP & Hierarchy** imports a filelist, folder, or RTL sources. Inspect the hierarchy and add the IP's top module to the wrapper.
2. **IP Interconnect** brings inputs, outputs, and inouts together in one port card alongside an always-visible, bus-bundled schematic. Select a port to open the inspector, turn on **Drag Connect** to wire pins, or preview a batch with **Smart IP Connect**.
3. **DRC & Fix** checks the project on entry. Fix findings by tying off inputs or exposing ports on the wrapper, and use **Locate in Step 2** to inspect the wiring.
4. **Generate & Verify** previews and saves Verilog or SystemVerilog, runs Verilator, and exports the connection table or schematic.

The `examples/acceptance_example/` project has six RTL modules, seven instances, and 35 connections (3 intentional floating FIFO outputs → 3 warnings, 0 errors). The `examples/subsys_demo/` project has 6 placed IPs + 1 unplaced `timer_ip`, multi-level hierarchy, APB/SRAM/CLK-RST buses, and 0 DRC errors/warnings.

### CLI Reference

Run commands with `uv run rtl-studio`. Use `rtl-studio <command> --help` for individual options.

| Command | Options and behavior |
| --- | --- |
| `doctor` | `[--json]` checks dependencies and runs a parse, connect, DRC, and generation smoke test. |
| `example` | `[--dest DIR]` prints the bundled project path or copies the example to a working directory. |
| `parse PROJECT` | `[--check-changes] [--json]` lists saved modules and instances and optionally reports changes to the RTL on disk. |
| `import-ip SOURCES...` | `[--name IP] [--top MODULE] [--project PROJECT] [--instantiate] [--save] [--json]` imports an IP from a filelist, folder, or RTL files. |
| `hierarchy TARGET` | `[--top MODULE] [--json]` inspects the hierarchy of a project, filelist, folder, or RTL file. |
| `import-top SOURCES...` | `--top MODULE -o PROJECT [--json]` reconstructs a project from a structural RTL wrapper and its sources. |
| `drc PROJECT` | `[--json]` reports design rule findings. Unwaived errors return exit code 1. |
| `generate PROJECT` | `[-o FILE] [--top NAME] [--lang verilog\|sv] [--non-ansi] [--force]` writes a wrapper. DRC errors return exit code 2 unless `--force` is used. |
| `lint PROJECT` | `[--lang verilog\|sv] [--non-ansi] [--force]` lints a temporary wrapper with the project's RTL, include directories, and defines. |
| `auto-connect PROJECT` | `--mode MODE [--dry-run] [--save] [--json]` builds a plan and applies it unless previewing. |
| `export-table PROJECT` | `-o FILE [--format csv\|json\|yaml]` writes a connection table and prints its path. |
| `import-table PROJECT TABLE` | `[--format csv\|json\|yaml] [--dry-run] [--replace] [--save] [--json]` previews or applies table rows. |
| `gui [PROJECT]` | Open a `.rtlis` or `.ldrit` project, use `--example` to load the bundled example, or omit both to start an empty workbench. |
| `serve-rpc` | Start the newline-delimited JSON-RPC 2.0 server used by the VS Code extension. |

Smart wiring modes (`auto-connect`):

- `exact` matches case-sensitive port names.
- `clk-rst` detects one-bit clock and reset drivers (`--clock REF`, `--reset REF`).
- `regex` matches `--source-pattern` / `--target-pattern` across `--source-owner` / `--target-owner`.
- `bus` matches protocol bundles across `--source-owner` / `--target-owner` with optional `--source-prefix` / `--target-prefix`.

### Architecture & Testing

- `src/rtl_studio/core` — Project persistence, undo/redo, connection validation, smart wiring, and table I/O.
- `src/rtl_studio/parser` — `pyslang`-based RTL discovery, hierarchy analysis, and reverse top-wrapper import.
- `src/rtl_studio/checker` — 14 design rule checks and scoped waivers.
- `src/rtl_studio/generator` — ANSI/non-ANSI Verilog/SystemVerilog wrapper generator and Verilator linter.
- `src/rtl_studio/server` — JSON-RPC 2.0 server, line-preserving YAML engine, and Canvas Protocol v2 builder.
- `packages/canvas-ui` — React Flow + ELK interactive Light/Dark canvas webview bundle (`@soc-composer/canvas-ui`).
- `vscode-ext` — VS Code extension (`tju-iclearner.soc-composer`).

```sh
QT_QPA_PLATFORM=offscreen uv run pytest -q
(cd packages/canvas-ui && npm test && npm run build)
(cd vscode-ext && npm run compile && npm test)
```
