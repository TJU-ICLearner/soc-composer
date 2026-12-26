# SoC Composer v2.4.0

SoC Composer is an RTL-first IP and SoC integration workbench for VS Code. Right-click **any folder, filelist (`.f`), Verilog/SystemVerilog file, or IEEE 1685 IP-XACT XML** in the Explorer to open an interactive schematic with zero prior configuration and zero disk pollution. The Python backend elaborates RTL with `pyslang`, runs safe preview-before-apply stitching with custom team bus templates and naming/header conventions, reports integration & CDC DRC, supports surgical AST-range RTL patching and first-class SystemVerilog interfaces, exports one-click Design Review Packs (Markdown + standalone HTML + SVG), and lints generated wrappers with Verilator.

## What's new in v2.4.0

- **Custom Bus Protocol Templates & Team Naming/Header Conventions (`project.getTeamConventions` / `project.saveTeamConventions`)**: Define team-specific private bus protocols (`bus_templates:`) and RTL naming/header rules (`naming:`) in `.soc.yaml`. Custom protocols are automatically recognized as bundled bus groups on Canvas, matched during Smart Auto-Connect / Auto-Stitch, and custom team copyright/author headers & net naming templates are emitted into lint-clean `.v`/`.sv` wrappers.
- **IEEE 1685 IP-XACT XML Import & Export (`project.importIpxact` / `project.exportIpxact`)**: Import IEEE 1685-2009 (`spirit:`) and 1685-2014 (`ipxact:`) component XML files directly from the Command Palette or Explorer context menu (right-click `.xml`), and export SoC Composer top wrappers with inferred VLNV, ports, parameters, and bus interfaces to IEEE 1685-2014 or 1685-2009 XML.
- **One-Click Design Review Pack Export (`project.exportReviewPack`)**: Export a complete sign-off Design Review Pack—GitHub-Flavored Markdown, standalone print-ready HTML, and solid-wire SVG architecture diagram (using the live Canvas SVG when triggered from the toolbar)—covering Executive KPIs, Top-Level Pinout, IP Hierarchy, SV Interfaces, Tie Values (`Tie 值`), Intentional NC (`⊘ NC`), DRC/CDC sign-off audit, and unconnected port checklist in English and Chinese.
- **Bundled Python backend & strict release gates**: Ships with an auto-bootstrapped backend wheel inside the VSIX (`soc-composer-2.4.0.vsix`) verified by strict Verilator 5.050 and VS Code Extension Host checks.

## Feature matrix

| Priority | Area | Capabilities |
| --- | --- | --- |
| P0 | Zero-config Smart Open & IP-XACT | Right-click any folder, `.f` filelist, RTL file, or IEEE 1685 IP-XACT `.xml` to inspect or compose IPs in memory with zero disk pollution, virtual RTL preview, and non-destructive Save As `.soc.yaml`. |
| P0 | Safe wiring, custom buses & verification | Preview-before-apply Auto-Stitch review drawer; match APB, AHB, Wishbone, AXI, AXI-Lite, AXI-Stream, SRAM, FIFO, and custom team `bus_templates` bundles; custom team RTL header & net `naming` rules; first-class SystemVerilog `interface` / `modport` bindings; automatic clock-domain CDC crossing detection; strict Verilog/SV tie-off validation, DRC quick fixes, and Verilator 5.050 lint. |
| P1 | Instance, parameter, and canvas editing | Rename, duplicate, and remove instances; live parameter elaboration preview with `ParameterMeta`; per-card `PinFilter`; collapsible Subsystem `RegionNode` groups & `< 0.55` LOD mode; IP Upgrade Sync Diff migration; surgical AST-range RTL patching; signal tracing and persistent manual layouts. |
| P1 | Glue logic | Invert directed connections and concatenate ordered source signals into a sink with solid `ConcatNode` wires and deterministic HDL emission. |
| P2 | Exchange, IP-XACT & Design Review Pack | One-click Design Review Pack export (Markdown, standalone HTML, solid-wire SVG in EN/ZH). Import/export IEEE 1685-2009/2014 IP-XACT XML and CSV/YAML/JSON connection tables. Export schematic snapshots as SVG or PNG. Search the canvas, filter signal classes, and switch between Light and Dark themes or English and Chinese UI. |

## Quickstart

Install VS Code 1.90 or newer, Python 3.12, `uv`, and Verilator. Download `soc-composer-2.4.0.vsix` and use the matching repository tag. [SoC Composer releases](https://github.com/TJU-ICLearner/soc-composer/releases)

From the repository root, install the backend and the downloaded extension. Use the VSIX path on your machine if it is in a different folder.

```sh
uv sync --frozen --python 3.12
code --install-extension ./soc-composer-2.4.0.vsix
code .
```

Try **Zero-Config Smart Open** by right-clicking `examples/multi_ip_import_demo/{ip_a_mac,ip_b_sensor,loose_rtl}` and choosing **Open with SoC Composer**—all 4 top IPs (`mac_top`, `sensor_hub`, `pwm_top`, `watchdog`) open in an in-memory draft without touching any source folder. Or open `examples/subsys_demo/peri_subsys_top.sv` and choose **Preview Canvas** to explore a 6-IP subsystem, drill into `u_dma -> u_fifo -> u_mem`, and run **SoC Composer: Run Verilator Lint**.

- **[v2.3 + v2.4 All-Features Showcase Demo](examples/v24_showcase_demo/README.md)**: Open `examples/v24_showcase_demo/soc_showcase_top.soc.yaml` to try collapsible Subsystem Regions, SystemVerilog `interface/modport` bindings (`apb_if`, `axis_if`), dual-clock CDC crossing (`clk_fast -> clk_slow`), interactive IP Upgrade Sync Diff (`uart_peri` v1 → v2), IEEE 1685-2014 IP-XACT XML import, custom bus templates & team header conventions, and one-click Design Review Pack export.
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
