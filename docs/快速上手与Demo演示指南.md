# RTL Integration Studio 快速上手与 Demo 演示指南

> **一句话定位**：面向 IC/FPGA 前端工程师的**结构级 RTL 顶层集成工作台**——基于 Slang 编译器前端精确解析参数化 SystemVerilog/Verilog，以防误触信号工作台、交互式可拖拽 Schematic、智能批量连线、14 条 DRC 与 Verilator 秒级闭环校验，替代易错的手工 Top Wrapper 拼接。
>
> 本文面向**新用户 5 分钟跑通**与**团队/客户/领导 10 分钟现场 Demo 演示**；如需完整字段 Schema、14 条 DRC 规则明细与高级配置，请参阅同目录 [《用户使用说明书_完整版.md》](./用户使用说明书_完整版.md)。

---

## 核心亮点速览：为什么选择 RTL Integration Studio？

| 维度 | 传统手工连线 / 常规脚本 | RTL Integration Studio 差异化亮点 |
| --- | --- | --- |
| **前端解析精度** | 正则脚本易被宏、`localparam`、`$clog2`、实例参数覆写击穿 | 内置 **pyslang (Slang 12.2)** 编译器级求值，同模块多实例独立解析位宽（如 `u_fifo` 32-bit 与 `u_fifo64` 64-bit） |
| **连线防误触** | 点错即改线或静默覆盖既有 Driver，排错耗时 | **五区工作台**默认 `Click Connect: OFF` 仅检视；开 `ON` 后覆盖既有连接必弹二次确认且默认按钮为 **`No`**，全操作支持多步 `Ctrl+Z` 撤销 |
| **跨位宽映射** | 手写拼接/截断极易算错 MSB/LSB 或漏位宽 | 支持 **7 种位宽映射**（`FULL` / `EXTEND_ZERO` / `EXTEND_SIGN` / `EXTEND_CUSTOM` / `TRUNCATE` / `PART_SELECT` / `BIT_SELECT`），表达式实时预览、非法位串即时拦截 |
| **可视化原理图** | 只读静态网表图或需切外部工具查看 | **交互式 Schematic**：点 Pin 追扇出 + `淡化无关项`、`折叠总线` 一键降噪、开启 `拖拽连线` 画布直连并入撤销栈、一键导出矢量 **SVG / PNG** |
| **批量与团队协作** | 几十上百根时钟/复位/总线逐根手连，评审靠口述 | **智能批量连线**（同名 / 时钟复位广播 / 正则 / APB·AHB·AXI·SRAM 总线）均带 Dry-Run 勾选预览；**CSV / JSON / YAML 连接表**一键双向同步与 CI 接入 |
| **交付质量与体验** | 生成代码冗余 `wire` 多、脱离 Lint、英文界面门槛高 | 双语言 **Verilog-2001 (`.v`) / SystemVerilog (`.sv`)** 零冗余列对齐 Wrapper + 透传 `-I`/`+define+` **Verilator 秒级 Lint** + **零重启中英文/深浅主题实时切换** |

---

## 第 1 节｜30 秒环境就绪与启动

### 前置依赖
- **Python 3.12+**、**[uv](https://docs.astral.sh/uv/)**（推荐环境管理工具）
- **Verilator**（可选，用于秒级 Lint；未安装时其余全部功能照常工作）

### 三条命令跑通全环境

```bash
# 1. 在项目根目录安装核心引擎与 Qt (PySide6) 图形工作台依赖
uv sync --python 3.12 --extra gui

# 2. 运行环境自检 + 端到端冒烟测试（解析 → 连线 → DRC → 生成）
uv run rtl-studio doctor

# 3. 一键启动图形工作台并自动加载内置 acceptance_example 工程
uv run rtl-studio gui --example
```

**`rtl-studio doctor` 预期输出**：

```text
OK       Python                   3.12.13
OK       pyslang                  12.2.0
OK       jinja2                   3.1.6
OK       PySide6                  6.12.1
OK       Verilator                Verilator 5.050 ...
OK       Temporary directory      Write and read-back passed
OK       Integration smoke check  Parse, connect, DRC and generation passed
Doctor passed
```

> **提示**：
> - 若仅在 CI / 远端服务器使用 Headless CLI，可省略 `--extra gui`（`PySide6` 显示 `OPTIONAL` 不影响 `Doctor passed`）。
> - 如需全局直接输入 `rtl-studio` 而无需 `uv run` 前缀，可在项目根目录执行：
>   ```bash
>   uv tool install --python 3.12 ".[gui]"
>   ```

---

## 第 2 节｜内置 Demo 工程（`acceptance_example`）拓扑全景

运行 `uv run rtl-studio gui --example` 后加载的 `acceptance_example.rtlis`（顶层名 `acceptance_top`）是一个涵盖**时钟/复位扇出、参数化多实例、APB/SRAM/FIFO 总线、双向三态 GPIO、常量 Tie-off 与故意留白 DRC 告警**的完整微型 SoC 子系统：

- **规模总览**：**6 个 `.sv` 模块** · **7 个 Instance** · **23 个 Top Port**（14 Input / 8 Output / 1 Inout）· **35 条连接**（25 条 Net）· **3 个 Tie-off** · **0 Error / 3 Warning**。

```mermaid
flowchart LR
    TOP_IN["Top Inputs (14 ports)\nclk_in, arst_n, paddr/pwrite/pwdata,\nsram_*, fifo64_*, gpio_oe/out"]
    TOP_IO["Top Inouts (1 port)\ngpio[7:0]"]
    TOP_OUT["Top Outputs (8 ports)\nprdata/pslverr, sram_rdata/ready,\nfifo64_dout/empty/full, gpio_in[7:0]"]

    CLK["u_clk_gen (clk_gen)\nDIV=2"]
    RST["u_rst_ctrl (rst_ctrl)"]
    APB["u_apb (apb_slave)\nADDR=8, DATA=32"]
    SRAM["u_sram_ctrl (sram_ctrl)\naddr[7:0], data[31:0]"]
    F32["u_fifo (fifo)\nDATA_WIDTH=32 (默认)\nTie-off: wr_en/rd_en/din\n⚠ 3x FLOATING_OUTPUT"]
    F64["u_fifo64 (fifo)\nDATA_WIDTH=64, ADDR_WIDTH=6\n(参数覆写 64-bit)"]
    GPIO["u_gpio (gpio_ctrl)\ngpio[7:0] inout"]

    TOP_IN -->|"clk_in, arst_n"| CLK
    TOP_IN -->|"arst_n"| RST
    CLK -->|"clk_out (6 扇出)"| RST & APB & SRAM & F32 & F64 & GPIO
    RST -->|"srst_n (5 扇出)"| APB & SRAM & F32 & F64 & GPIO

    TOP_IN -->|"APB (3)"| APB -->|"APB (2)"| TOP_OUT
    TOP_IN -->|"SRAM (4)"| SRAM -->|"SRAM (2)"| TOP_OUT
    TOP_IN -->|"FIFO64 (3)"| F64 -->|"FIFO64 (3)"| TOP_OUT
    TOP_IN -->|"oe/out (2)"| GPIO -->|"in_data"| TOP_OUT
    TOP_IO <-->|"gpio[7:0]"| GPIO
```

### 模块与实例清单（重点看 `u_fifo` vs `u_fifo64` 参数覆写）

| 源文件 | Module | Instance | 参数覆写 / 关键特征 | Demo 演示亮点 |
| --- | --- | --- | --- | --- |
| `clk_gen.sv` | `clk_gen` | `u_clk_gen` | 默认 `DIV=2`（内部含 `$clog2(DIV)`） | `clk_out` 驱动 **6 个**下游时钟，Schematic 追线高亮最佳靶点 |
| `rst_ctrl.sv` | `rst_ctrl` | `u_rst_ctrl` | 异步复位同步释放 | `srst_n` 驱动 **5 个**下游复位端点 |
| `apb_slave.sv` | `apb_slave` | `u_apb` | 默认 `ADDR_WIDTH=8, DATA_WIDTH=32` | 典型 APB 接口，折叠总线时自动归并 `apb (3)` / `apb (2)` |
| `sram_ctrl.sv` | `sram_ctrl` | `u_sram_ctrl` | `addr[7:0]`, `wdata/rdata[31:0]` | 典型 SRAM 接口，折叠总线时自动归并 `sram (4)` / `sram (2)` |
| `fifo.sv` | `fifo` | **`u_fifo`** | 默认 **`DATA_WIDTH=32, ADDR_WIDTH=4`** | `wr_en=1'b0`、`rd_en=1'b0`、`din=32'b0` 三个 **Tie-off**；`dout/empty/full` 故意悬空产生 **3 条 `FLOATING_OUTPUT`** 警告 |
| `fifo.sv` | `fifo` | **`u_fifo64`** | 覆写 **`DATA_WIDTH=64, ADDR_WIDTH=6`** | 与 `u_fifo` 同源码文件，Slang 独立求值出 `din[63:0]` / `dout[63:0]`，零串位 |
| `gpio_ctrl.sv` | `gpio_ctrl` | `u_gpio` | `inout wire [7:0] gpio` | 展示专用 **INOUT 信号面板**与双向 `wire` 透传生成 |

---

## 第 3 节｜10 分钟现场 Demo 标准演示剧本（8 个高光 Scene）

> **演示开场准备**：终端执行 `uv run rtl-studio gui --example` 打开示例工程，窗口自动聚焦五区工作台（默认英文界面时可直接从 Scene 1 演示秒切中文；若已为中文则先按 `Ctrl+Shift+L` 切回英文开场）。

### Scene 1（0:00–1:00）五区工作台导览 + 零重启中英文与双主题切换

**现场操作步骤**：
1. 停留在英文主界面，按 **①→②→③→④→⑤** 顺序快速扫视五区布局。
2. 点击右上角 **`Lang: EN`** 按钮（或按快捷键 **`Ctrl+Shift+L`**），整套界面零重启秒切为简体中文（按钮同步变为 `语言: 中文`）。
3. 按 **`Ctrl+Shift+T`**（或点击 **`主题: 深色`**）演示深/浅双主题实时切换，再切回深色主题便于投影观看。

![英文五区工作台导览](assets/01_workbench_dark_en.png)

**截图关注点与演示指点话术（英文态）**：
- **① 统计与 DRC 胶囊**：指点顶栏 `6 mod · 7 inst · 35 conn · 23 top` 与橙色 `DRC: 3 WARN`——工程规模与健康度一秒尽收眼底，右下角状态栏同步显示 `Slang (12.2.0)` 编译器版本。
- **② 核心控制组**：指点 `Click Connect: OFF` / `Schematic` / `Theme: Dark` / `Lang: EN` 四枚快捷开关，强调高频操作全部一键直达。
- **③ `Project Explorer`**：展开 `RTL FILES (6)`、`MODULES (6)`、`INSTANCES (7)`，点出 `u_fifo64` 旁标注 `fifo #(2)`（代表覆写了 2 个参数）。
- **④ `OUTPUT / INPUT / INOUT SIGNALS`**：中栏集中列出所有驱动源（含 `TOP` 输入），右栏上下分列 `INPUT` 与 `INOUT` 端点，连线天然符合“从左到右”数据流直觉。
- **⑤ 底部 5-Tab**：`Connection Detail` / `Top Port Manager` / `DRC` / `Wrapper Preview` / `Message Log`，当前点击 `u_clk_gen.clk_out` 即可在 `Connection Detail` 查看全部 6 个 Sink。

![中文五区工作台切换](assets/02_workbench_dark_zh.png)

**截图关注点与演示指点话术（中文态）**：
- **① 中文菜单（保留 EDA 术语）**：菜单栏与工具栏即时切换为 `文件 / 工程 / 导入 RTL / 生成 / DRC / 帮助`，而 `Module`、`Instance`、`Port`、`Net`、`Top Port`、`Tie-off`、`Waive`、`Wrapper`、`DRC` 等硬件工程师高频专有名词原汁原味保留，零翻译违和感。
- **② `Click Connect: 关` + `语言: 中文`**：无需重启、不丢失当前选中行与滚动位置，设置自动持久化（下次启动记住上次语言与主题）。
- **③ `导出到 Top Port`**：中栏右上按钮清晰中文化，为下一幕“一键升降 Top Port”埋好伏笔。
- **④ 底部中文 5-Tab**：切换为 `Connection 详情 / Top Port 管理 / DRC 检查 / Wrapper 预览 / 消息日志`，所有子表格、弹窗与 Schematic 同步跟随语言切换。

---

### Scene 2（1:00–2:30）防误触 `Click Connect`、语义排序与一键升降 Top Port

**现场操作步骤**：
1. **默认 `OFF` 零误连**：保持顶栏 **`Click Connect: 关`**，依次点击中栏 `OUTPUT 信号` 与右栏 `INPUT 信号` 的任意行。
   - **预期画面**：底部提示条提示 *"Click Connect 已关闭。点击行可查看详情..."*，仅在底部 `Connection 详情` 展示 Net 信息，绝不会意外改线。
2. **语义排序**：点击信号表头 **`Width`** 与 **`Status`** 列。
   - **预期画面**：`Width` 按**数值升序**排列（`1 → 8 → 32 → 64`，非字典序）；`Status` 按**异常优先**排序（`UNCONNECTED` 置顶，`TIED` / `CONNECTED` 沉底），大工程找漏连口零负担。
3. **开 `ON` 防覆盖二次确认**：点击顶栏切换为 **`Click Connect: 开`**（按钮高亮为绿色），先点 `u_fifo.empty`（1-bit），再点已连接的 `u_apb.pwrite`（1-bit）。
   - **预期画面**：立即弹出 **`信号已连接`** 对话框告知既有 Driver 为 `TOP:pwrite`，且默认焦点按钮为 **`否`（No）**——防止连按回车误覆盖。点击 **`否`** 取消，按 **`Esc`** 清除当前选中源。
4. **一键升降 Top Port + 幂等与单步撤销**：
   - 在 `OUTPUT 信号` 选中 `u_fifo.dout`，点击右上角 **`导出到 Top Port`**（`Output to Top Port`）→ 自动创建顶层端口并连线，底部自动切到 `Top Port 管理` 选中新端口；**再次点击同一按钮**，工程保持幂等不会重复建口。
   - 选中一个 Input 端点可演示 **`从 Top Port 引入`**（`Input from Top Port`）。
   - 最后按 **`Ctrl+Z`**（观察顶栏 `撤销` 按钮明确提示具体动作名），一键还原到原始状态，关闭 `Click Connect`。

> **演示解说要点**：“传统工具最怕评审时多点了一下就把别人的连线改了；这里默认只读检视、改线必确认且默认 `No`、升降 Top Port 幂等且每一步都能 `Ctrl+Z` 无损回退。”

---

### Scene 3（2:30–3:30）位宽不匹配自动弹窗与 `EXTEND_CUSTOM` 实时预览

**现场操作步骤**：
1. 开启 `Click Connect: 开` 后用不同位宽源/目标直连（如 1-bit `u_fifo.empty` → 8-bit `u_apb.paddr`），或在 `INPUT 信号` 右键任意端口选择 **`使用位宽映射连接...`**，弹出 **`位宽不匹配 — 选择连接方式`** 窗口。
2. 切换 **`映射模式`** 下拉框展示智能过滤后的合法策略（目标更宽时自动给出 `EXTEND_ZERO` / `EXTEND_SIGN` / `EXTEND_CUSTOM`；目标更窄时给出 `TRUNCATE` / `PART_SELECT` / `BIT_SELECT`）。
3. 选中 **`EXTEND_CUSTOM`**，输入合法拼接常量（如图中 2-bit→4-bit 输入 `2'b10`），随后故意多敲一位或输入非法字符（如 `2'b12`）。
   - **预期画面**：合法时下方等宽预览框实时渲染 `{2'b10, src}`；输入非法位串瞬间文字变红并直接拦截提交，绝不把错误位宽带入网表。演示完点击 **`取消`** 退出。

![位宽不匹配映射与实时表达式预览](assets/07_width_mapping_dark_zh.png)

**截图关注点与演示指点话术**：
- **① `EXTEND_CUSTOM` + `Pad Bits (2'b10)`**：顶部自动核算 `源 (2 位)`、`目标 (4 位)` 与 `位宽差 +2 位`，仅开放当前方向合法的扩展策略。
- **② `{2'b10, src}` 实时预览区**：所见即所得，所填即未来 Wrapper 里生成的精确 Verilog 表达式；非法位宽或非二进制字符当场红字拦截，杜绝“生成后编译才报错”。

---

### Scene 4（3:30–5:30）交互式 Schematic：追线高亮 + 总线折叠 + 拖拽直连 + 导出 SVG/PNG

**现场操作步骤**：
1. 按 **`Ctrl+Shift+P`**（或点击顶栏 **`Schematic`** 按钮）打开独立原理图窗口。
   - **预期画面**：自动布局出 `10 block(s) · 66 pins · 35 wire(s) · 25 net(s)`，可见 `u_fifo` 上的黄色菱形 **Tie-off**（`1'b0` / `32'b0`）以及 `u_fifo64` 的 64-bit 端口 `din[63:0]` / `dout[63:0]`。
2. **追线高亮**：点击 `u_clk_gen` 右侧的 **`clk_out`** 引脚，配合默认开启的 **`☑ 淡化无关项`**（`Dim unrelated`）。
   - **预期画面**：6 条时钟扇出线瞬间高亮，其余连线淡化退居背景，底部完整列出 6 个对端引脚；可演示 **`聚焦 Net`** 与 **`Ctrl+0`** 一键适应画布。
3. **总线折叠降噪**：勾选 **`☑ 折叠总线`**（`Bundle buses`）。
   - **预期画面**：顶部统计由 **`35 wire(s)`** 秒降为 **`23 wire(s)`**，`apb (3)`、`apb (2)`、`sram (4)`、`sram (2)`、两侧 `fifo64 (3)` 自动折叠成粗线束，走线瞬间清爽。
4. **画布拖拽直连 + 导出**：勾选 **`☑ 拖拽连线`**（`Drag Connect`），从任意输出 Pin 拖拽至输入 Pin 发起交互式连线（同样受防覆盖确认、位宽弹窗与主窗口 **`Ctrl+Z`** 撤销栈保护）；最后点击 **`导出 SVG...`** / **`导出 PNG...`** 展示矢量图一键进设计文档。

![交互式 Schematic 追线高亮](assets/05_schematic_dark_zh.png)

**截图关注点与演示指点话术（展开态追线）**：
- **① 缩放 / 聚焦 / 清高亮**：`放大 +` / `缩小 −` / `适应画布 (Ctrl+0)` / `聚焦 Net` / `清除高亮` / `刷新` 一字排开，滚轮缩放 + 拖拽空白平移丝滑流畅。
- **② `淡化无关项` / `折叠总线` / `拖拽连线`**：三大交互开关——审图、降噪、直接画布连线一站配齐。
- **③ `导出 SVG...` / `导出 PNG...`**：直接导出无损矢量 SVG 放进架构评审 PPT 或 Wiki，彻底告别手画 Visio/Draw.io 框图。
- **④ 底部 `对端 (6)` 详情与图例**：即时给出 `Net: clk_out（6 条连线）` 与完整 6 个对端列表，图例清晰区分 Input/Output/Inout/Unconnected/Tie-off/Stale/Bundle。

![交互式 Schematic 总线折叠态](assets/06_schematic_bundled_dark_zh.png)

**截图关注点与演示指点话术（总线折叠态）**：
- **① `23 wire(s)` 压缩统计**：逻辑 Net 仍为 `25 net(s)`，视觉连线从 `35 wire(s)` 立减 **34%** 至 `23 wire(s)`，规模越大降噪收益越显著。
- **② `☑ 折叠总线`**：一键开关，在“看整体接口束”与“查单根信号”间无缝切换。
- **③ 总线折叠走线区**：APB / SRAM / FIFO64 同组信号自动成束并标注线束计数，顶层数据通路一目了然。

---

### Scene 5（5:30–7:00）智能批量连线向导（告别逐根手工连线）

**现场操作步骤**：
1. 关闭 Schematic 回到主窗口，按 **`Ctrl+Shift+W`**（或菜单 **`工程 → 智能批量连线...`**）打开向导。
2. 展开 **`连线模式`** 下拉框向听众展示内置的 **4 大批量策略**：`同名精确匹配`、`Clock / Reset 全局广播`、`正则 / 前缀匹配`、`总线 / 接口打包 (APB/AHB/AXI/SRAM)`。
3. 在当前完整工程中点击 **`预览方案`**，演示其**防重复与 Dry-Run 安全检查**（已有连线均标黄 `已跳过`）；若想现场演示一键连多线，可先在工作台右键断开 `u_apb` 的 3 根输入，再选 `同名精确匹配` 或 `总线 / 接口打包` 预览 → 勾选 → 点击 **`应用已选 (N)`** → 最后按 **`Ctrl+Z`** 单步整批撤销。

![智能批量连线向导与 Dry-Run 预览](assets/08_smart_wiring_dark_zh.png)

**截图关注点与演示指点话术**：
- **① 4 大策略选择**：覆盖 90% SoC 顶层重复体力活——尤其 `Clock / Reset 全局广播` 与 `APB/AHB/AXI/SRAM 总线打包`，一次搞定几十根信号。
- **② `预览方案`**：所有策略强制**先 Dry-Run 预览、绝不盲写**，已连线/冲突项自动识别并标明原因。
- **③ 可勾选候选表**：每条候选明确列出 `Source → Destination`、`Mapping` 与规则来源，支持逐行取消勾选微调。
- **④ `应用已选` 按钮**：动态统计当前勾选数量，整批提交打包为**单个撤销事务**，一键 `Ctrl+Z` 即可全部回退。

---

### Scene 6（7:00–8:00）14 条 DRC 实时检查、直达只读源码与三档 Waiver

**现场操作步骤**：
1. 按 **`F7`**（或点击工具栏 **`运行 DRC`**）切至底部 **`DRC 检查`** 页签。
   - **预期画面**：汇总显示 `0 ERROR · 3 WARNING · 0 INFO · 0 已 Waive`，表内精准列出 `u_fifo` 的 3 条 `FLOATING_OUTPUT` 警告及源文件与行号（`fifo.sv` 第 10、11、12 行）。
2. **单击定位信号**：单击 `u_fifo.dout` 行，中栏 `OUTPUT 信号` 自动滚屏定位并高亮该端口。
3. **右键直达只读源码**：右键该行 → 点击 **`查看 RTL 源码...`**，弹出带语法高亮与行号的 **`RTL 源码查看器（只读） · fifo.sv`**，光标自动居中停在第 10 行 `output logic [DATA_WIDTH-1:0] dout`（只读保护，绝不误改原始 IP 源码）。
4. **三档 Waiver 留痕**：选中条目点击 **`Waive 选中项...`**，展示**端口级 / 实例级 / 规则级**三档作用域与必填 **`豁免理由`**（如填 `"Unused debug FIFO outputs"`），确认后顶部胶囊立刻转为绿色 **`DRC: 通过`**；点击 **`管理 Waivers...`** 展示统一审计台账，随后按 **`Ctrl+Z`** 恢复。

![DRC 规则检查面板与源码定位](assets/04_drc_panel_dark_zh.png)

**截图关注点与演示指点话术**：
- **① `▶ 运行 DRC` 与严重级别过滤条**：14 条规则毫秒级全检（涵盖悬空输入、多驱动、位宽/类型/方向冲突、Stale 失效连线等），一键过滤 `ERROR / WARNING / INFO / 已 Waive`。
- **② `Waive 选中项...` / `管理 Waivers...`**：支持按单端口、整实例或整条规则三档豁免，强制记录理由并随 `.rtlis` 工程入库审计。
- **③ 3 条 `FLOATING_OUTPUT` 告警行**：精确绑定 `fifo.sv` 第 10/11/12 行，单击定位端口、右键只读看源码，排错无需切回外部编辑器。

---

### Scene 7（8:00–9:00）语法高亮 / Diff Wrapper 预览 + 真实 Verilator 秒级 Lint

**现场操作步骤**：
1. 切到底部 **`Wrapper 预览`** 页签，将左上 **`输出格式`** 在 **`Verilog-2001 (.v)`** 与 **`SystemVerilog (.sv)`** 之间实时切换。
   - **预期画面**：代码区零延迟切换 `wire` / `logic` 声明，自动消除直连 Top Port 时的冗余中间 `wire`，所有端口列表与实例绑定严格列对齐，`u_fifo64` 精确生成 `#(.DATA_WIDTH(64), .ADDR_WIDTH(6))`。
2. 点击 **`▶ Verilator Check`** 按钮。
   - **预期画面**：后台自动打包全部 RTL 源文件并透传工程中的 `-I` Include 路径与 `+define+` 宏，**约 0.01~0.03 秒**内完成编译检查，底部状态变为 **`Verilator 状态: PASSED`**。
3. 点击 **`Diff`** 按钮（需先保存一次 Wrapper 文件），可直观查看预览代码相对磁盘已保存文件的红/绿统一差异；并指点左侧 **`强制生成`** 复选框——默认有 DRC Error 会强拦截，勾选强制生成则会在生成文件头部自动写入 `// WARNING: DRC NOT PASSED - THIS WRAPPER WAS FORCE GENERATED...` 审计留痕。

![Wrapper 预览与 Verilator 校验](assets/03_wrapper_preview_dark_zh.png)

**截图关注点与演示指点话术**：
- **① `.v`/`.sv` 与 Top Module**：一键切换双语言标准并支持实时改写顶层模块名，工程内即时联动更新。
- **② `▶ Verilator Check` + `Diff`**：把编译器级静态校验与版本差异比对直接做到集成工作台里，不等流片前夕才爆语法/位宽雷。
- **③ `强制生成` + DRC 横幅**：橙色横幅 `DRC PASSED · 3 个 WARNING` 与强制生成审计机制，兼顾工程门禁严谨性与调试期灵活性。
- **④ 行号与语法高亮代码区**：即看即用、列对齐零冗余 `wire`，生成即达到可直接提交 Git 评审的代码规范。

---

### Scene 8（9:00–10:00）Headless CLI 自动化与 CSV/YAML 连接表团队协作

切回终端，连续运行 4 条无头命令展示**“GUI 交互设计 + CLI 无人值守 CI + 表格评审协作”**完整闭环：

```bash
PROJ=examples/acceptance_example/acceptance_example.rtlis

# 1. CI 门禁检查 DRC（存在未豁免 Error 返回退出码 1，可加 --json 供脚本解析）
uv run rtl-studio drc "$PROJ"

# 2. 一键生成 SystemVerilog 顶层 Wrapper（含 DRC Error 时返回退出码 2 阻断，除非加 --force）
uv run rtl-studio generate "$PROJ" --lang sv -o /tmp/acceptance_top.sv

# 3. 调用真实 Verilator 跑全量 Lint（自动透传工程 RTL、-I 与 +define+）
uv run rtl-studio lint "$PROJ" --lang sv

# 4. 导出 CSV/YAML 连接表供架构评审或 Excel 批量维护，并用 --dry-run 预演导入
uv run rtl-studio export-table "$PROJ" -o /tmp/wiring.csv
uv run rtl-studio import-table "$PROJ" /tmp/wiring.csv --dry-run
```

**预期效果与收尾话术**：
- `export-table` 支持 `.csv` / `.yaml` / `.json`（GUI 端同样位于 **`文件 → 导出连接表... / 导入连接表...`**），架构师在 Excel/YAML 中维护连线清单，提交 Git 后 CI 自动跑 `import-table --dry-run` → `drc` → `generate` → `lint`，实现从顶层规划到签核交付的全链路自动化。

---

## 第 4 节｜Demo 演示前 60 秒自检清单 & 一页速查卡

### 演示前必查 5 项（上场前 1 分钟过一遍）

- [ ] **环境绿灯**：运行 `uv run rtl-studio doctor`，确认 `Python`、`pyslang`、`PySide6`、`Verilator` 与 `Integration smoke check` 全部显示 **`OK`**。
- [ ] **示例工程干净**：若此前修改过内置示例，优先用 `uv run rtl-studio example --dest /tmp/demo-run` 拷贝独立副本演示，或确保演示结束不覆盖保存原 `acceptance_example.rtlis`。
- [ ] **初始外观就位**：按 **`Ctrl+Shift+T`** 切至**深色主题**（投影对比度最佳），确认首屏为英文界面以便 Scene 1 现场秒切中文。
- [ ] **窗口分辨率适配**：将主窗口最大化（建议 ≥ 1440×900），提前点开一次 `Ctrl+Shift+P` 确认 Schematic 缩放清晰。
- [ ] **终端就绪**：预留一个分屏终端窗口，已 `cd` 至仓库根目录，便于 Scene 8 直接粘贴执行 4 条 CLI 命令。

### 核心快捷键速查表

| 快捷键 | 功能说明 | 适用位置 |
| --- | --- | --- |
| **`Ctrl+Shift+L`** | 零重启切换中 / 英文界面 | 主工作台（同步联动 Schematic） |
| **`Ctrl+Shift+T`** | 切换深色 / 浅色主题 | 主工作台（同步联动 Schematic） |
| **`Ctrl+Shift+P`** | 打开交互式 Schematic 预览 | 主工作台 |
| **`Ctrl+Shift+W`** | 打开智能批量连线向导 | 主工作台 |
| **`F7`** | 运行 14 条 DRC 规则检查 | 主工作台 |
| **`Ctrl+G`** | 校验 DRC 并生成 Wrapper | 主工作台 |
| **`Ctrl+I`** | 添加 / 实例化 Module | 主工作台 |
| **`F5`** | 重新解析 RTL 源文件 | 主工作台 |
| **`Ctrl+Z` / `Ctrl+Y`** | 多步撤销 / 重做（含批量连线与画布拖拽） | 主工作台 |
| **`Esc`** | 清除已选源端点（主界面）/ 关闭弹窗（Schematic） | 主工作台 / Schematic |
| **`Ctrl+0`** | Schematic 适应全画布（`Fit All`） | Schematic 窗口 |
| **`Ctrl+N` / `O` / `S` / `Shift+S`** | 新建 / 打开 / 保存 / 另存为 `.rtlis` 工程 | 主工作台 |

### 10 条 CLI 命令一页速查表（`uv run rtl-studio <command>`）

| 命令 | 核心选项 | 一句话用途 |
| --- | --- | --- |
| `doctor` | `[--json]` | 检查 Python / pyslang / PySide6 / Verilator 依赖并跑端到端冒烟测试 |
| `example` | `[--dest DIR]` | 打印内置示例工程路径，或拷贝完整独立副本到指定目录 |
| `gui` | `[PROJECT \| --example]` | 启动五区图形工作台（空工程、指定 `.rtlis`/`.ldrit` 或内置示例） |
| `parse` | `PROJECT [--check-changes] [--json]` | 查看已解析 Module/Instance 清单，并可对比磁盘 RTL 源码变更 |
| `drc` | `PROJECT [--json]` | 运行 14 条 DRC 检查（存在未豁免 Error 返回退出码 `1`） |
| `generate` | `PROJECT [-o FILE] [--top NAME] [--lang verilog\|sv] [--non-ansi] [--force]` | 生成 `.v`/`.sv` Wrapper（DRC Error 返回退出码 `2`，`--force` 留痕强制生成） |
| `lint` | `PROJECT [--lang verilog\|sv] [--non-ansi] [--force]` | 透传工程 RTL、`-I` 与 `+define+` 调用 Verilator 校验临时 Wrapper |
| `auto-connect` | `PROJECT --mode exact\|clk-rst\|regex\|bus [--dry-run] [--save] [--json]` | 无头执行 4 大智能批量连线策略并支持 Dry-Run 预览 |
| `export-table` | `PROJECT -o FILE [--format csv\|json\|yaml]` | 导出 Top Port、连接、位宽映射与 Tie-off 到 CSV / JSON / YAML |
| `import-table` | `PROJECT TABLE [--format ...] [--dry-run] [--replace] [--save] [--json]` | 预览或批量导入连接表（`--replace` 允许覆盖既有驱动与 Tie-off） |

---

### 延伸阅读

需要深入了解 `.rtlis` 工程与连接表完整 Schema、14 条 DRC 规则逐条判定条件、7 种位宽映射边界校验、源码变更同步机制以及多实例参数覆写细节，请继续阅读同目录下的 **[《用户使用说明书_完整版.md》](./用户使用说明书_完整版.md)**。
