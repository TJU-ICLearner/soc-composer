# SoC Composer v2.3.0

SoC Composer is an RTL-first IP and SoC integration workbench for VS Code. Right-click **any folder, filelist (`.f`), or Verilog/SystemVerilog file** in the Explorer to open an interactive schematic with zero prior configuration and zero disk pollution. The Python backend elaborates RTL with `pyslang`, runs safe preview-before-apply stitching, reports integration & CDC DRC, supports surgical AST-range RTL patching and first-class SystemVerilog interfaces, and lints generated wrappers with Verilator.

## What's new in v2.3.0

- **Surgical AST-range RTL patching (`project.surgicalPatch`)**: Apply connection, tie-off, NC, parameter, wire, and top-port edits directly onto handwritten Verilog/SystemVerilog wrappers while preserving comments, formatting, and preprocessor blocks verbatim—with unified diffs, hunks, and atomic rollback on unpatchable edits.
- **First-class SystemVerilog `interface` bindings (`project.connectInterface`)**: Connect `interface` / `modport` ports natively, persist `interfaces:` in `.soc.yaml`, render solid `sv_interface` edges with `IF` badges, and emit lint-clean `.sv` interface declarations and modport bindings.
- **Clock-domain analysis (CDC) & IP Upgrade Sync Diff (`project.syncDiff` / `project.applySyncDiff`)**: Automatically infer per-instance clock domains, flag cross-domain data paths (`CDC_CROSSING` DRC warnings + solid `CDC` edge badges), and preview/apply IP port upgrades with suggested rename migrations via **Check IP Upgrade Diff** (`socComposer.syncIpDiff`).
- **Subsystem Regions, LOD zoom & incremental rerouting (`project.saveRegions`)**: Group IP instances into collapsible `RegionNode` subsystems persisted in YAML `regions:` without dirtying RTL, automatically switch to compact summary cards at `< 0.55` zoom (LOD), and incrementally reroute wires on drag.
- **Bundled Python backend & strict release gates**: Ships with an auto-bootstrapped backend wheel inside the VSIX (`soc-composer-2.3.0.vsix`) verified by strict Verilator 5.050 and VS Code Extension Host checks.

## Feature matrix

| Priority | Area | Capabilities |
| --- | --- | --- |
| P0 | Zero-config Smart Open | Right-click any folder, `.f` filelist, or RTL file to inspect or compose IPs in memory with zero disk pollution, virtual RTL preview, and non-destructive Save As `.soc.yaml`. |
| P0 | Safe wiring and verification | Preview-before-apply Auto-Stitch review drawer; match APB, AHB, Wishbone, AXI, AXI-Lite, AXI-Stream, SRAM, and FIFO bundles; first-class SystemVerilog `interface` / `modport` bindings; automatic clock-domain CDC crossing detection; strict Verilog/SV tie-off validation, DRC quick fixes, and Verilator 5.050 lint. |
| P1 | Instance, parameter, and canvas editing | Rename, duplicate, and remove instances; live parameter elaboration preview with `ParameterMeta`; per-card `PinFilter`; collapsible Subsystem `RegionNode` groups & `< 0.55` LOD mode; IP Upgrade Sync Diff migration; surgical AST-range RTL patching; signal tracing and persistent manual layouts. |
| P1 | Glue logic | Invert directed connections and concatenate ordered source signals into a sink with solid `ConcatNode` wires and deterministic HDL emission. |
| P2 | Exchange and presentation | Import and export connection tables in CSV, YAML, and JSON. Export schematic snapshots as SVG or PNG. Search the canvas, filter signal classes, and switch between Light and Dark themes or English and Chinese UI. |

## Quickstart

Install VS Code 1.90 or newer, Python 3.12, `uv`, and Verilator. Download `soc-composer-2.3.0.vsix` and use the matching repository tag. [SoC Composer releases](https://github.com/TJU-ICLearner/soc-composer/releases)

From the repository root, install the backend and the downloaded extension. Use the VSIX path on your machine if it is in a different folder.

```sh
uv sync --frozen --python 3.12
code --install-extension ./soc-composer-2.3.0.vsix
code .
```

Try **Zero-Config Smart Open** by right-clicking `examples/multi_ip_import_demo/{ip_a_mac,ip_b_sensor,loose_rtl}` and choosing **Open with SoC Composer**—all 4 top IPs (`mac_top`, `sensor_hub`, `pwm_top`, `watchdog`) open in an in-memory draft without touching any source folder. Or open `examples/subsys_demo/peri_subsys_top.sv` and choose **Preview Canvas** to explore a 6-IP subsystem, drill into `u_dma -> u_fifo -> u_mem`, and run **SoC Composer: Run Verilator Lint**.

- [Quickstart and demo walkthrough](docs/SoC_Composer_Quickstart.md)
- [User manual, YAML schema, and command reference](docs/SoC_Composer_User_Manual.md)

## Python CLI and standalone workbench

The `rtl-studio` CLI supports hierarchy inspection, DRC, wrapper generation, reverse import, and connection table exchange. Run `uv run rtl-studio --help` for commands or use `uv run rtl-studio doctor` to check your setup. The optional PySide6 app includes a bundled sample.

```sh
uv sync --frozen --extra gui
uv run rtl-studio gui --example
```

## Development and CI

GitHub Actions runs the Python, canvas, and VS Code extension suites, including real JSON-RPC integration tests with Verilator 5.050. The release workflow packages the VS Code extension as a VSIX. [CI workflow](.github/workflows/ci.yml) · [Release workflow](.github/workflows/release.yml)

```sh
uv sync --frozen --extra gui
QT_QPA_PLATFORM=offscreen uv run pytest -q
(cd packages/canvas-ui && npm ci && npm test && npm run build)
(cd vscode-ext && npm ci && npm run compile && npm test)
```

SoC Composer is available under the [MIT License](LICENSE).
