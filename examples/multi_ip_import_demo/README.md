# Multi-IP Simultaneous Import Playground（多文件 / 复杂 Filelist 一次性导入体验）

本目录用于快速体验 **SoC Composer v2.0.1** 的**同时多选导入多份 `.f` Filelist + 多份散落 `.v`/`.sv` 文件**以及复杂工业级 IP 特性：

- `ip_a_mac/`：商业风格 IP，含嵌套 `-F sub/sub.f`、`+incdir+inc`、`+define+MAC_EN=1`、`package mac_pkg`（`DATA_W=16`），2 级层次（`mac_top` → `u_core: mac_core`）。
- `ip_b_sensor/`：含 SystemVerilog `interface` / `modport`（`sensor_if.sv`），2 级层次（`sensor_hub` → `u_core: sensor_core`）。
- `loose_rtl/`：无 `filelist.f` 的 3 份独立 `.v`/`.sv` 文件（`pwm_core.v`、`pwm_top.sv`、`watchdog.v`），其中 `pwm_top` 实例化 `pwm_core`，`watchdog` 为独立叶子 IP，用于验证散文件自动层次识别与去重分组。

---

## 方式 A：从空白工程亲手体验一次性多选导入

1. 打开 `empty_soc.soc.yaml`，点击右上角 **Preview Canvas**（闪电图标）打开画布。
2. 点击左侧 **IP & Hierarchy** 标题栏的 **`+`** 按钮（或在 VS Code 资源管理器中按住 `Cmd`/`Ctrl` 多选文件后右键 **`SoC Composer: Import Selected Files as IP`**）。
3. **一次性多选**以下 5 个文件：
   - `ip_a_mac/filelist.f`
   - `ip_b_sensor/filelist.f`
   - `loose_rtl/pwm_core.v`
   - `loose_rtl/pwm_top.sv`
   - `loose_rtl/watchdog.v`
4. 观察结果：
   - 后端自动解析嵌套 filelist、SV package / interface，并自动识别 `pwm_top` 内部包含 `pwm_core`，不会把子模块 `pwm_core` 错误当成顶层 IP。
   - **4 个 IP 顶层（`mac_top`、`sensor_hub`、`pwm_top`、`watchdog`）一次性同时导入左侧树并自动摆上画布**！
   - 可立即点击画布上的 **自动排版（Auto Layout）**、连线、或右键设置 Tie-Off / Promote to Top。

---

## 方式 B：直接打开连好的完整参考版

1. 直接打开 `multi_ip_top.sv`（或 `multi_ip_top.soc.yaml`），点击右上角 **Preview Canvas**。
2. 完整参考工程已将 `u_mac`、`u_sensor`、`u_pwm`、`u_wdt` 全部连接完毕：
   - **0 DRC Errors / 0 DRC Warnings**
   - 点击 **Run Verilator** 即可验证 **Verilator 5.050 PASS (`exitCode 0`)**
   - 双击 `u_mac` / `u_sensor` / `u_pwm` 体验多级子层次下钻（Drill Down）
   - 点击工具栏导出 **SVG / PNG** 架构图
