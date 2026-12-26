# SoC Composer v2.1.0

SoC Composer is an RTL-first IP and SoC integration workbench for VS Code. Right-click **any folder, filelist (`.f`), or Verilog/SystemVerilog file** in the Explorer to open an interactive schematic with zero prior configuration and zero disk pollution. The Python backend elaborates RTL with `pyslang`, runs safe preview-before-apply stitching, reports integration DRC, and lints generated wrappers with Verilator.

## What's new in v2.1.0

- **Right-click any folder or RTL zero-config open**: Use **Open with SoC Composer** or **Add to Current Canvas** on folders, multi-selected RTL files, filelists, or existing specs. Automatic hierarchy discovery separates true top IPs from internal sub-modules without requiring a pre-written YAML spec.
- **Zero-pollution draft preview**: Smart-opened designs stay entirely in memory with virtual `soc-composer-preview:` RTL previews—no hidden files or modified sources on disk until you explicitly choose **Save As `.soc.yaml`** (exclusive write, never overwrites RTL inputs).
- **Safe Stitch Review & 8-protocol recognizer**: Preview candidate connections in the **Stitch Review** drawer (`Ready`, `Width Mismatch`, `Blocked / Ambiguous`) with inline width-mapping choices before committing. The unified recognizer matches **AXI, AXI-Lite, AXI-Stream, APB, AHB, Wishbone, SRAM, and FIFO** interfaces across master/slave/initiator/target roles.
- **Live parameter preview, PinFilter, and cleaner canvas**: Inspect declared parameter metadata and affected wires before applying overrides, filter high-pin-count IP cards with `PinFilter`, right-click empty canvas to quick-add IPs, and view explicit tie-off / NC stubs and solid concatenation wires.

## Feature matrix

| Priority | Area | Capabilities |
| --- | --- | --- |
| P0 | Zero-config Smart Open | Right-click any folder, `.f` filelist, or RTL file to inspect or compose IPs in memory with zero disk pollution, virtual RTL preview, and non-destructive Save As `.soc.yaml`. |
| P0 | Safe wiring and verification | Preview-before-apply Auto-Stitch review drawer; match APB, AHB, Wishbone, AXI, AXI-Lite, AXI-Stream, SRAM, and FIFO bundles in both directions; strict Verilog/SV tie-off literal validation, explicit NC isolation, DRC quick fixes, and Verilator 5.050 lint. |
| P1 | Instance, parameter, and canvas editing | Rename, duplicate, and remove instances; live parameter elaboration preview with `ParameterMeta`; per-card `PinFilter`; right-click canvas Quick Add; structured bus member net rename, signal tracing, and persistent manual layouts. |
| P1 | Glue logic | Invert directed connections and concatenate ordered source signals into a sink with solid `ConcatNode` wires and deterministic HDL emission. |
| P2 | Exchange and presentation | Import and export connection tables in CSV, YAML, and JSON. Export schematic snapshots as SVG or PNG. Search the canvas, filter signal classes, and switch between Light and Dark themes or English and Chinese UI. |

## Quickstart

Install VS Code 1.90 or newer, Python 3.12, `uv`, and Verilator. Download `soc-composer-2.1.0.vsix` and use the matching repository tag. [SoC Composer releases](https://github.com/TJU-ICLearner/soc-composer/releases)

From the repository root, install the backend and the downloaded extension. Use the VSIX path on your machine if it is in a different folder.

```sh
uv sync --frozen --python 3.12
code --install-extension ./soc-composer-2.1.0.vsix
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
