# SoC Composer for VS Code in five minutes

## 1. Install and open the demo

Use VS Code 1.90 or newer and install `uv`. Download the SoC Composer v2.0 `soc-composer-*.vsix` and check out the corresponding tag so the extension and Python backend match. [SoC Composer releases](https://github.com/TJU-ICLearner/soc-composer/releases)

In VS Code, run **Extensions: Install from VSIX...** and select the downloaded file. Run the following command in a terminal at the repository root.

```sh
uv sync
```

This creates the Python 3.12 environment in `.venv`. For the lint step, install Verilator and confirm `verilator --version` works in the environment that launches VS Code. The extension runs in a trusted workspace.

Open the repository as a folder in VS Code. Open [`examples/subsys_demo/peri_subsys_top.sv`](../examples/subsys_demo/peri_subsys_top.sv) and click **⚡ Preview Canvas** in the editor title bar. The same action is available as **SoC Composer: Preview Canvas** in the Command Palette.

## 2. Trace the subsystem

1. In **IP & Hierarchy** on the left, expand three levels of the Design Hierarchy tree through `u_dma : dma_top` → `u_fifo : dma_fifo` → `u_mem : dma_fifo_mem`. Select an instance to jump to its RTL. The middle editor shows the wrapper, and the canvas opens to its right.
2. Click **☀ / ☾** to switch between Light and Dark. Switch **EN / 中文** to see labels such as **信号图例**, **位宽映射**, and **Tie 值**. Signal names and HDL identifiers retain their spelling.
3. In the **Signal Legend**, select **Clock** or **Control Bus**. Matching wires stay prominent and the rest dim. The seven signal classes use solid lines. Select **All** to clear the filter.
4. On the `u_dma` card, click **↳ Enter** to inspect its internal canvas. Drill into `u_fifo` the same way. Press **Esc** or use the breadcrumb to return to the parent.

## 3. Inspect a tie-off, a float, and a width mapping

1. Back at the top level, find `u_sram.test_en`. Its socket shows a **⊥ 1'b0** stub. Click it to see the **Tie-Off Value** editor (**Tie 值**). On a disconnected input, **⊥ Tie** opens the same editor. The `u_uart.rx_overrun` socket shows **⊘ NC** because that unused output is intentionally left open. Clicking an existing NC stub clears the marker, so use **Undo Canvas Edit** if you want to restore it.
2. With **Fold Buses** on, locate the APB bundle between `u_apb_xbar` and `u_dma`. Dragging a compatible bus socket to another bus socket matches individual members by role. Unfold the buses to inspect the 8-bit `u_apb_xbar.m0_paddr` → 16-bit `u_dma.paddr` connection. Click its width-mapping badge and inspect the **EXTEND_ZERO** expression. For a new cross-width wire, select a mode and use **Apply & Sync Code** to write it to the spec and wrapper.

## 4. Find, share, and lint

1. Focus the canvas and press **⌘F** (**Ctrl+F** on Windows/Linux). Search for `u_dma`, `paddr`, or a net name and select a result to locate it on the canvas.
2. In the Command Palette, choose **SoC Composer: Export Schematic as SVG** (vector) or **SoC Composer: Export Schematic as PNG** (raster) and select an output file.
3. Click **Verilator** in the toolbar or run **SoC Composer: Run Verilator Lint**. The unmodified demo should show **Verilator PASS**. Open **Problems** or the **SoC Composer** output channel if lint reports a problem.

See the [User Manual](SoC_Composer_User_Manual.md) for schema fields, DRC fixes, shortcuts, and backend setup.
