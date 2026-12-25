"""Translations for the bottom workbench and schematic preview."""

from importlib import import_module


ZH_TRANSLATIONS: dict[str, str] = {
    "CONNECTION DETAIL": "CONNECTION 详情",
    "Click any signal row to inspect...": "点击任意信号行查看其 Net 与连接",
    "Rename": "重命名",
    "Apply Mapping": "应用映射",
    "Disconnect": "断开连接",
    "Endpoint": "端点 (Endpoint)",
    "Net Name": "Net 名称",
    "Net Width": "Net 位宽",
    "Net Type": "Net 类型",
    "Sinks / Members": "Sinks / 成员",
    "Net Status": "Net 状态",
    "Connection": "连接 (Connection)",
    "Type": "类型",
    "Mapping": "映射 (Mapping)",
    "WIDTH MAPPING": "位宽映射",
    "PAD": "填充",
    "INOUT (bidirectional)": "INOUT（双向）",
    "INOUT net · {members} member(s)": "INOUT Net · {members} 个成员",
    "Normal net · {sinks} sink(s) · {count} connection(s)": "普通 Net · {sinks} 个 Sink · {count} 条连接",
    "No net connected to {ref}": "{ref} 未连接 Net",
    " · Tie-off {value}": " · Tie-off {value}",
    "{width} bit": "{width} 位",
    "TOP PORT MANAGER": "TOP PORT 管理",
    "+ Add Top Port...": "+ 添加 Top Port...",
    "+ Top Inout...": "+ 添加 Top Inout...",
    "Edit...": "编辑...",
    "Remove": "删除",
    "Move Up": "上移",
    "Move Down": "下移",
    "Name": "名称",
    "Direction": "方向",
    "Width": "位宽",
    "Connections": "连接数",
    "Description": "描述",
    "Yes": "是",
    "No": "否",
    "{total} ports · {inputs} input · {outputs} output · {inouts} inout":
        "{total} 个 Port · {inputs} Input · {outputs} Output · {inouts} Inout",
    "Add Top Port": "添加 Top Port",
    "Edit Top Port": "编辑 Top Port",
    "Port Name": "Port 名称",
    "Data Type": "数据类型",
    "Enter a valid Verilog identifier. Keywords and TOP are reserved.": "请输入有效的 Verilog 标识符。关键字和 TOP 为保留名称。",
    "This name is already used in the wrapper scope.": "此名称已在 Wrapper 作用域中使用。",
    "OK": "确定",
    "Cancel": "取消",
    "DESIGN RULE CHECK": "DRC 规则检查",
    "▶ Run DRC": "▶ 运行 DRC",
    "Waive Selected...": "Waive 选中项...",
    "Waivers...": "管理 Waivers...",
    "Severity": "级别",
    "Source File": "源文件",
    "Source Line": "行号",
    "Locate Affected Port": "定位受影响 Port",
    "View RTL Source...": "查看 RTL 源码...",
    "Waive This Finding...": "Waive 此条目...",
    "Copy Description": "复制描述",
    "{errors} error(s) · {warnings} warning(s) · {info} info · {waived} waived":
        "{errors} ERROR · {warnings} WARNING · {info} INFO · {waived} 已 Waive",
    "Error {count}": "ERROR {count}",
    "Warning {count}": "WARNING {count}",
    "Info {count}": "INFO {count}",
    "Waived {count}": "已 Waive {count}",
    "Waive Finding": "Waive DRC 条目",
    "Only instance '{inst}', port '{port}'": "仅当前 Instance '{inst}' 的 Port '{port}'",
    "Whole instance '{inst}' (all ports)": "整个 Instance '{inst}'（所有 Port）",
    "Whole rule '{rule}' (all instances / ports)": "整条规则 '{rule}'（所有 Instance / Port）",
    "&Reason": "豁免理由（必填）",
    "Confirm Waive": "确认 Waive",
    "Enter a reason for this waiver.": "请输入此 Waiver 的理由。",
    "DRC Waivers": "管理 DRC Waivers",
    "Reason": "理由",
    "Remove Selected Waiver": "移除选中 Waiver",
    "Close": "关闭",
    "Refresh": "刷新",
    "Schematic Preview": "Schematic 预览",
    "Copy": "复制",
    "Save As...": "另存为...",
    "Save to Output Dir": "保存到输出目录",
    "Output": "输出格式",
    "Top module": "Top Module",
    "Force generate (allow saving with DRC errors)": "强制生成（允许含 DRC Error 保存）",
    "DRC found {errors} error(s) and {warnings} warning(s).":
        "DRC NOT PASSED · {errors} 个 ERROR，{warnings} 个 WARNING。",
    "DRC passed with {warnings} warning(s).": "DRC PASSED · {warnings} 个 WARNING。",
    "DRC passed.": "DRC PASSED。",
    "Verilator: {status}": "Verilator 状态: {status}",
    "not run": "未运行",
    "not installed": "未安装",
    "No saved wrapper found at {name}.": "未找到已保存的 Wrapper {name}。",
    "Could not read {name}\n{error}": "无法读取 {name}\n{error}",
    "No differences from the saved wrapper.": "与已保存的 Wrapper 相同。",
    "RTL Source · {name}": "RTL 源码查看器（只读） · {name}",
    "Choose a .v or .sv RTL source file.": "请选择 .v 或 .sv RTL 源文件。",
    "Could not open {name}\n{error}": "无法打开 {name}\n{error}",
    "MESSAGE LOG": "消息日志",
    "All": "全部",
    "Clear": "清空",
    "Level": "级别",
    "Timestamp": "时间",
    "Message": "消息",
    "PIN CONNECTION PREVIEW": "PIN CONNECTION 预览",
    "Zoom In +": "放大 +",
    "Zoom Out −": "缩小 −",
    "Fit All": "适应画布",
    "Focus Net": "聚焦 Net",
    "Clear Highlight": "清除高亮",
    "Export SVG...": "导出 SVG...",
    "Export PNG...": "导出 PNG...",
    "Export {format_name}": "导出 {format_name}",
    "Dim unrelated": "淡化无关项",
    "Bundle buses": "折叠总线",
    "Drag Connect": "拖拽连线",
    "Drag from one pin to another to request a connection.": "从一个 Pin 拖至另一个 Pin 发起连接。",
    "Zoom: {pct}%": "缩放: {pct}%",
    "Unconnected": "未连接",
    "Selected": "已选中",
    "Peer": "对端",
    "Wheel to zoom · Drag background or middle button to pan · Double-click pin to focus · Ctrl+0 to fit":
        "滚轮缩放 · 拖拽空白/中键平移 · 点击 Pin 高亮 Net 与对端 · 双击 Pin 聚焦 · Ctrl+0 适应画布",
    " · Esc to close": " · Esc 关闭",
    "No modules or top-level ports to preview. Add instances / top ports first.":
        "没有可预览的 Module 或 Top Port。请先添加 Instance 或 Top Port。",
    "Select a pin or wire to inspect its connections.": "选择 Pin 或连线查看连接。",
    "Peers ({count}): {peers}": "对端 ({count}): {peers}",
    "No connection": "无连接",
    "Net: {names} ({count} wire)": "Net: {names}（{count} 条连线）",
    "Net: {names} ({count} wires)": "Net: {names}（{count} 条连线）",
}

_LOCAL_LANG = "en"
_REGISTERED_CORE = None


def _core():
    global _REGISTERED_CORE
    try:
        core = import_module("rtl_studio.gui.i18n")
    except ModuleNotFoundError as error:
        if error.name != "rtl_studio.gui.i18n":
            raise
        return None
    if core is not _REGISTERED_CORE:
        core.register_translations(ZH_TRANSLATIONS)
        _REGISTERED_CORE = core
    return core


def get_language() -> str:
    core = _core()
    return core.get_language() if core is not None else _LOCAL_LANG


def set_language(lang: str) -> str:
    global _LOCAL_LANG
    core = _core()
    if core is not None:
        return core.set_language(lang)
    _LOCAL_LANG = "zh" if lang and lang.strip().lower().replace("-", "_") in ("zh", "zh_cn", "cn") else "en"
    return _LOCAL_LANG


def tr(text: str, *, lang: str | None = None, **kwargs) -> str:
    core = _core()
    if core is not None:
        return core.tr(text, lang=lang, **kwargs)
    if (lang or _LOCAL_LANG) == "zh":
        text = ZH_TRANSLATIONS.get(text, text)
    return text.format(**kwargs) if kwargs else text
