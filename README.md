# SoC Composer v2.0.0

SoC Composer is an RTL-first IP and SoC integration workbench for VS Code. Browse the design hierarchy, wire IP on an interactive schematic, and generate Verilog or SystemVerilog wrappers from a single YAML spec. The Python backend elaborates RTL with `pyslang`, reports integration design rule checks (DRC), and lints generated wrappers with Verilator.

## Feature matrix

| Priority | Area | Capabilities |
| --- | --- | --- |
| P0 | Design workspace | Import RTL or filelists into the IP library, browse and drill into hierarchy, promote a nested design to an editable subproject, and open the corresponding RTL from the canvas. |
| P0 | Wiring and verification | Connect individual pins or match APB, AXI, SRAM, and FIFO bundle signals in both directions. Set width mappings, tie-offs, and intentional floats. Generate wrappers, review DRC findings and quick fixes, and run Verilator. |
| P1 | Instance and canvas editing | Rename, duplicate, and remove instances. Edit parameter overrides, rename nets, trace signal paths, and save or reset manual layout positions. |
| P1 | Glue logic | Invert directed connections and concatenate ordered source signals into a sink. The spec stores both operations and the generator emits the corresponding HDL. |
| P2 | Exchange and presentation | Import and export connection tables in CSV, YAML, and JSON. Export schematic snapshots as SVG or PNG. Search the canvas, filter signal classes, and switch between Light and Dark themes or English and Chinese labels. |

## Quickstart

Install VS Code 1.90 or newer, Python 3.12, `uv`, and Verilator. Download `soc-composer-2.0.0.vsix` and use the matching repository tag. [SoC Composer releases](https://github.com/TJU-ICLearner/soc-composer/releases)

From the repository root, install the backend and the downloaded extension. Use the VSIX path on your machine if it is in a different folder.

```sh
uv sync --frozen --python 3.12
code --install-extension ./soc-composer-2.0.0.vsix
code .
```

Open `examples/subsys_demo/peri_subsys_top.sv` and choose **Preview Canvas**. The demo has six placed IPs and an unplaced timer in the IP library. Follow the APB interconnect, trace the DMA down to its FIFO and memory, or run **SoC Composer: Run Verilator Lint** from the Command Palette.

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
