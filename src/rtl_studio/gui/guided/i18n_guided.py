"""Shared Chinese translations for the Welcome view and guided workflow."""

from rtl_studio.gui.i18n import get_language, register_translations, set_language, tr

__all__ = ["get_language", "register_translations", "set_language", "tr"]

ZH_TRANSLATIONS = {
    "Mode: Guided": "模式: 引导",
    "Mode: Expert": "模式: 专家",
    "Switch workspace mode": "切换工作台模式",
    "IP & Hierarchy": "IP 与 Hierarchy",
    "Import IP Filelist (.f)...": "导入 IP Filelist (.f)...",
    "IP Filelists (*.f);;All Files (*)": "IP Filelist (*.f);;所有文件 (*)",
    "Import IP Folder...": "导入 IP 文件夹...",
    "Import IP Folder": "导入 IP 文件夹",
    "Import IP": "导入 IP",
    "Source does not exist: {path}": "源文件不存在：{path}",
    "Imported IP from {name}": "已从 {name} 导入 IP",
    "Remove {name} from the IP catalog?": "从 IP 库移除 {name}？",
    "Removed IP {name}": "已移除 IP {name}",
    "Selected {top} as the top module of {ip}": "已将 {top} 设为 {ip} 的 Top Module",
    "Reverse-Import Existing Top...": "反向导入现有 Top Module...",
    "RTL and Filelists (*.v *.sv *.vh *.svh *.h *.f);;All Files (*)": (
        "RTL 和 Filelist (*.v *.sv *.vh *.svh *.h *.f);;所有文件 (*)"
    ),
    "Imported {top}: {ports} top ports, {instances} instances, {connections} connections, "
    "{ties} tie-offs, {unmapped} unmapped expressions, {warnings} warnings": (
        "已导入 {top}：{ports} 个顶层 Port、{instances} 个 Instance、{connections} 条连接、"
        "{ties} 处 Tie-off、{unmapped} 个未映射表达式、{warnings} 条警告"
    ),
    "Unmapped RTL Expressions": "未映射的 RTL 表达式",
    "Exported schematic to {name}": "已将 Schematic 导出到 {name}",
    # Welcome
    "Import IPs via filelist.f or RTL, inspect Hierarchy, wire IP-to-IP buses on Schematic, and generate clean verified Wrappers.": (
        "通过 filelist.f 或 RTL 导入 IP，查看 Hierarchy，在 Schematic 上连接 IP 间的 Bus，生成并验证 Wrapper。"
    ),
    "Reverse-Import Existing Wrapper": "反向导入现有 Wrapper",
    "Open Project (.rtlis / .ldrit)": "打开工程（.rtlis / .ldrit）",
    "Load Acceptance Example": "加载验收示例",
    "Drop a filelist.f, RTL file, or .rtlis project here": "将 filelist.f、RTL 文件或 .rtlis 工程拖到这里",
    # Step 1
    "IP Catalog & Hierarchy": "IP 库与 Hierarchy",
    "IP LIBRARY": "IP 库",
    "+ Import filelist.f...": "+ 导入 filelist.f...",
    "+ Import IP Folder...": "+ 导入 IP 文件夹...",
    "+ Import RTL Files...": "+ 导入 RTL 文件...",
    "IP Name": "IP 名称",
    "Top Module": "Top Module",
    "Files / Internal": "文件 / 内部 Module",
    "Status": "状态",
    "Loaded Modules (Legacy / Direct RTL)": "已加载的 Module（旧版工程 / 直接导入 RTL）",
    "Import filelist.f, an IP folder, or RTL files to populate the IP library.": "导入 filelist.f、IP 文件夹或 RTL 文件以填充 IP 库。",
    "No Top Module": "无 Top Module",
    "Top Module ready": "Top Module 已就绪",
    "Review diagnostics": "查看诊断",
    "+ Add to Wrapper Canvas": "+ 添加到 Wrapper 画布",
    "Remove IP": "移除 IP",
    "DESIGN HIERARCHY": "设计 Hierarchy",
    "Hierarchy": "Hierarchy",
    "Module": "Module",
    "Parameters": "参数",
    "Ports": "Port 数量",
    "Scope": "范围",
    "Selected IP": "所选 IP",
    "Full Project": "整个工程",
    "{roots} top(s) · {inst} node(s) · depth {d}": "{roots} 个 Top Module · {inst} 个节点 · 深度 {d}",
    "Refresh Hierarchy": "刷新 Hierarchy",
    "Reverse-Import Top as Wrapper": "将 Top Module 反向导入为 Wrapper",
    "WRAPPER IP INSTANCES ({count})": "Wrapper IP Instance（{count}）",
    "{count} override(s)": "{count} 项参数覆写",
    "Edit Params...": "编辑参数...",
    "Next: IP Interconnect →": "下一步：IP 互连 →",
    # Step 2
    "IP Interconnect": "IP 互连",
    "✨ Smart IP Connect": "✨ 智能连接 IP",
    "+ Add Wrapper Top Port": "+ 添加 Wrapper Top Port",
    "Inspector": "检查器",
    "Toggle Inspector Drawer": "切换检查器",
    "Close Inspector": "关闭检查器",
    "{inst} IPs · {conn} conn · {unconn} open inputs": "{inst} 个 IP · {conn} 条连接 · {unconn} 个未连接输入",
    "TOP (Wrapper Ports)": "TOP（Wrapper Port）",
    "IP instance": "IP Instance",
    "Search ports": "搜索 Port",
    "Port": "Port 名称",
    "Dir": "方向",
    "W": "位宽",
    "Clock & Reset": "时钟与复位",
    "{protocol} Bus": "{protocol} Bus 信号",
    "Other Ports": "其他 Port",
    "→ Wrapper Top": "→ Wrapper 顶层",
    "Tie-off 0": "Tie-off 置 0",
    "Apply Tie-off": "应用 Tie-off",
    "Next: DRC & Fix →": "下一步：DRC 与修复 →",
    # Step 3
    "DRC & Fix": "DRC 与修复",
    "Errors: {count}": "错误：{count}",
    "Warnings: {count}": "警告：{count}",
    "Waived: {count}": "已 Waive：{count}",
    "Manage Waivers...": "管理 Waive...",
    "Next: Generate Wrapper →": "下一步：生成 Wrapper →",
    "Pull to Wrapper Input": "接入 Wrapper 输入",
    "Export to Wrapper Output": "导出为 Wrapper 输出",
    "Waive...": "Waive 所选问题...",
    "Locate in Step 2": "在步骤 2 中定位",
    "View RTL Source": "查看 RTL 源码",
    # Step 4
    "Generate & Verify": "生成与验证",
    "Wrapper Output & Artifacts": "Wrapper 输出与导出",
    "Top Wrapper Module": "Wrapper 的 Top Module",
    "Output Language": "输出语言",
    "ANSI-style Port Declarations": "ANSI 风格 Port 声明",
    "Save Wrapper to Output Dir": "保存 Wrapper 到输出目录",
    "Save Wrapper As...": "Wrapper 另存为...",
    "▶ Run Verilator Check": "▶ 运行 Verilator 检查",
    "Export Connection Table (CSV/YAML)...": "导出连接表（CSV/YAML）...",
    "Export Schematic (SVG/PNG)...": "导出 Schematic（SVG/PNG）...",
}

register_translations(ZH_TRANSLATIONS)
