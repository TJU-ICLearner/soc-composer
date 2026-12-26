# SoC Composer v2.3 + v2.4 全特性交互演练场 (`v24_showcase_demo`)

本示例为可直接在 VS Code 中打开、且通过 **Verilator 5.050 `--lint-only -Wall`** 零警告检查的真实 SystemVerilog 演练工程，集中展示了 SoC Composer v2.3 与 v2.4 的核心能力：

- **可折叠 Subsystem 分组**：`Core / DMA Subsystem`（`u_cpu`, `u_dma`）与 `Slow Peripheral Subsystem`（`u_uart`, `u_spi`）
- **SystemVerilog `interface / modport` 一等紫实线互联**：`apb_if`（`u_cpu.m_apb ↔ u_dma.s_apb`）、`axis_if`（`u_dma.m_axis ↔ u_uart.s_axis`）
- **双时钟域 CDC 跨时钟域预警**：`clk_fast` → `clk_slow` 实时跨时钟域信号 `u_cpu.data_fast -> u_uart.rx_cmd`
- **Tie 值与主动悬空（⊘ NC）**：外部绑定 `u_cpu.test_mode = 1'b0` 与主动悬空输出 `u_uart.rx_ovf`
- **团队私有总线模板与命名规范**：`.soc.yaml` 内置自定义 `RING_CMD` 总线协议模板与团队文件头/信号前缀规范
- **IEEE 1685-2014 IP-XACT XML 导入**与**一键设计评审包（Design Review Pack）导出**

## 目录结构

```text
examples/v24_showcase_demo/
├── soc_showcase_top.soc.yaml      # 顶层集成 Spec（在 VS Code 中打开此文件启动画布）
├── soc_showcase_top.sv            # 由 WrapperGenerator 生成并同步的 SystemVerilog 顶层封装
├── rtl/
│   ├── bus_interfaces.sv          # apb_if & axis_if（含 master / slave modport）
│   ├── cpu_ctrl.sv                # clk_fast 域控制器
│   ├── dma_engine.sv              # clk_fast 域 DMA 引擎
│   ├── uart_peri.sv               # clk_slow 域 UART 外设（当前为 v1）
│   ├── uart_peri_v1_backup.sv     # v1 备份（体验完 Sync Diff 后一键还原）
│   ├── uart_peri_v2_upgrade.sv    # v2 升级版（+rx_ready/tx_valid, -tx_en, rx_cmd 8->16b）
│   └── spi_peri.sv                # clk_slow 域 SPI 外设
└── ipxact/
    └── ext_timer_1685_2014.xml    # IEEE 1685-2014 外部 APB 定时器组件 XML
```

## 快速开始

在 VS Code 中直接打开 [soc_showcase_top.soc.yaml](soc_showcase_top.soc.yaml)（或右键选择 **Open with SoC Composer**），随后按下面 6 个实验逐项体验。

---

### 实验 1：Subsystem 分组折叠与缩放 LOD

1. 在画布中观察两个彩色子系统区域：**Core / DMA Subsystem**（包含 `u_cpu`、`u_dma`）和 **Slow Peripheral Subsystem**（包含 `u_uart`、`u_spi`）。
2. 点击任一区域标题栏的折叠按钮，观察跨区连线自动聚合到分组边界；再次点击即可展开。
3. 使用滚轮或缩放控件将画布缩放至 `< 55%`，观察卡片自动进入低细节（LOD）架构总览模式。

### 实验 2：SV `interface / modport` 一等紫实线互联

1. 观察 `u_cpu.m_apb → u_dma.s_apb`（`apb_if`）和 `u_dma.m_axis → u_uart.s_axis`（`axis_if`）两条紫色实线。
2. 选中接口连线后，右侧属性/代码视图会同步高亮 `soc_showcase_top.sv` 中的 `apb_if u_apb_if_0 ();` / `axis_if u_axis_if_0 ();` 实例化语句及 `.master` / `.slave` modport 绑定。
3. 同时可查看 `u_cpu.test_mode` 的 **`Tie 值 (1'b0)`** 标注与 `u_uart.rx_ovf` 的 **`⊘ NC`** 主动悬空标注。

### 实验 3：双时钟域 CDC 跨时钟域预警（`clk_fast → clk_slow`）

1. 观察节点卡片顶部自动推断出的时钟域徽标：`u_cpu` / `u_dma` 属于 `clk_fast`，`u_uart` / `u_spi` 属于 `clk_slow`。
2. 观察跨时钟域连线 `u_cpu.data_fast → u_uart.rx_cmd` 上的 CDC 预警标识，并在底部 DRC / CDC 面板中查看 `CDC_CROSSING (clk_fast -> clk_slow)` 诊断与「插入 2-FF 同步器或 Async FIFO」建议。

### 实验 4：IP 升级 Sync Diff 交互迁移（`uart_peri` v1 → v2）

在仓库根目录执行一行命令，将 v2 升级版 RTL 覆盖到 `uart_peri.sv`：

```sh
cp examples/v24_showcase_demo/rtl/uart_peri_v2_upgrade.sv examples/v24_showcase_demo/rtl/uart_peri.sv
```

1. 回到 VS Code 画布，点击顶部工具栏的 **「同步差异 / Sync Diff」** 按钮。
2. 在 Sync Diff 抽屉中查看实时检测出的端口变更：
   - **+ 新增端口**：`rx_ready`（1b）、`tx_valid`（1b）
   - **- 移除端口**：`tx_en`（1b）
   - **↔ 位宽变更**：`rx_cmd`（`[7:0]` → `[15:0]`）
   - **智能改名建议**：`u_uart.tx_en → u_uart.tx_valid`
3. 体验完成后，用一行命令一键恢复 v1 原始文件：

```sh
cp examples/v24_showcase_demo/rtl/uart_peri_v1_backup.sv examples/v24_showcase_demo/rtl/uart_peri.sv
```

### 实验 5：导入 IEEE 1685-2014 IP-XACT XML

1. 在 VS Code 左侧资源管理器中展开 `examples/v24_showcase_demo/ipxact/`。
2. 右键点击 `ext_timer_1685_2014.xml`，选择 **`SoC Composer: 导入 IP-XACT XML (IEEE 1685)`**。
3. 观察组件 `acme.soc:peri:ext_timer:1.0`（含 APB Slave `busInterface` 8 路 `portMaps` 及参数化 `CNT_WIDTH=32`）被无损解析并添加到当前工程/画布。

### 实验 6：一键导出 Design Review Pack（评审包）

1. 点击画布顶部工具栏的 **「评审包 / Review Pack」** 按钮。
2. 选择导出语言（中文 / English），一键生成：
   - GitHub-Flavored Markdown 评审报告（含执行摘要 KPI、顶层管脚表、SV 接口、**Tie 值**、`⊘ NC` 与 DRC/CDC 签核审计）
   - 离线可打印独立 HTML 文档（零外链依赖）
   - 全实线语义配色 SVG 架构图（零虚线）

---

## 本地命令行验证（可选）

```sh
verilator --lint-only -Wall --top-module soc_showcase_top \
  examples/v24_showcase_demo/rtl/bus_interfaces.sv \
  examples/v24_showcase_demo/rtl/cpu_ctrl.sv \
  examples/v24_showcase_demo/rtl/dma_engine.sv \
  examples/v24_showcase_demo/rtl/uart_peri.sv \
  examples/v24_showcase_demo/rtl/spi_peri.sv \
  examples/v24_showcase_demo/soc_showcase_top.sv
```
