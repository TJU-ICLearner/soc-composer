"""Translations for signal panels and connection dialogs."""

ZH_TRANSLATIONS: dict[str, str] = {
    "OUTPUT SIGNALS": "OUTPUT 信号",
    "INPUT SIGNALS": "INPUT 信号",
    "INOUT SIGNALS": "INOUT 信号",
    "Search signals for output": "搜索 Output / Top Input 信号...",
    "Search signals for input": "搜索 Input / Top Output 信号...",
    "Search signals for inout": "搜索 Inout 端点...",
    "Status filter": "Status 筛选",
    "Signal grouping": "信号分组",
    "All": "全部",
    "Connected": "已连接",
    "Unconnected": "未连接",
    "By Instance": "按 Instance 分组",
    "By Module": "按 Module 分组",
    "No Grouping": "不分组",
    "Count": "数量",
    "Connected Targets": "已连接目标",
    "Connected Source": "已连接源",
    "Net Members": "Net 成员",
    "{total} rows · {connected} connected": "共 {total} 行 · 已连接 {connected} 行",
    " · {shown} shown": " · 显示 {shown} 行",
    "Output to Top Port": "导出到 Top Port",
    "Input from Top Port": "从 Top Port 引入",
    "Output to Top Port (auto-create)": "导出到 Top Port (自动创建)",
    "Input from Top Port (auto-create)": "从 Top Port 引入 (自动创建)",
    "Click Connect is OFF — click a row to inspect it. Turn on Click Connect (top bar) to connect by clicking.":
        "Click Connect 已关闭。点击行可查看详情，在顶栏开启 Click Connect 后可点击端点连线。",
    "Click an output signal to select the source, then click a target in Input Signals.":
        "Click Connect 已开启。点击 OUTPUT 信号选择源，再在 INPUT SIGNALS 中点击目标。",
    "Select a source in Output Signals, then click an input signal to connect it.":
        "Click Connect 已开启。先在 OUTPUT SIGNALS 中选择源，再点击 INPUT 信号连线。",
    "Click an inout signal to select it, then click another inout signal to connect them.":
        "Click Connect 已开启。依次点击两个 INOUT 端点进行连线。",
    "View Details": "查看 Net 详情",
    "View Driver and Net": "查看 Driver 与 Net",
    "View All Sinks...": "查看所有 Sinks...",
    "Rename Net": "重命名 Net...",
    "Connect with Width Mapping (menu)": "使用位宽映射连接...",
    "Disconnect All ({n})": "断开全部 ({n})",
    "Disconnect": "断开连接",
    "Disconnect from Net": "从 Net 断开",
    "Set Tie-off": "设置 Tie-off...",
    "Clear Tie-off": "清除 Tie-off",
    "Select Inout Source": "设为 Inout 源",
    "Add Top Inout": "添加 Top Inout...",
    "Width Mismatch — Choose Connection Method": "位宽不匹配 — 选择连接方式",
    "Connect with Width Mapping": "位宽映射连接",
    "Source  {ref} ({width} bits)": "源  {ref} ({width} 位)",
    "Target  {ref} ({width} bits)": "目标  {ref} ({width} 位)",
    "Width delta  {delta:+d} bits": "位宽差  {delta:+d} 位",
    "Confirmed replacement: existing driver '{driver}' will be disconnected on Connect.":
        "已确认替换。点击连接将断开现有 Driver '{driver}'。",
    "Mapping mode": "映射模式",
    "Custom pad": "自定义拼接位 (Pad Bits)",
    "GENERATED EXPRESSION PREVIEW": "生成的表达式预览",
    "Connect": "连接",
    "Cancel": "取消",
    "OK": "确定",
    "Connect all bits": "连接所有位",
    "Extend with zeros": "补零扩展",
    "Extend with copies of the sign bit": "复制符号位进行扩展",
    "Extend with a custom bit pattern": "使用自定义位模式扩展",
    "Keep the least significant bits": "保留最低有效位",
    "Select a contiguous range of bits": "选择连续位范围",
    "Select a single bit": "选择单个位",
    "Invalid Width Mapping": "无效的位宽映射",
    "Invalid width mapping": "无效的位宽映射",
    "Source and destination widths must be positive integers": "源和目标位宽必须为正整数",
    "Full mapping requires equal widths ({sw} and {dw})": "FULL 要求源和目标位宽相等（{sw} 和 {dw}）",
    "Extension requires a wider destination": "扩展要求目标位宽大于源位宽",
    "Truncation requires a narrower destination": "截断要求目标位宽小于源位宽",
    "Part select bounds must satisfy 0 <= lsb <= msb < source width":
        "PART_SELECT 范围须满足 0 <= LSB <= MSB < 源位宽",
    "Part select width must match the destination width": "PART_SELECT 位宽须与目标位宽一致",
    "Bit select requires a valid index, a vector source and a one-bit destination":
        "BIT_SELECT 要求有效的 INDEX、向量源和单比特目标",
    "Custom padding cannot be empty": "Pad Bits 不能为空",
    "Custom padding must be binary and contain only 0, 1, x or z": "Pad Bits 只能包含二进制字符 0、1、x 或 z",
    "Custom padding must declare width {width}": "Pad Bits 必须声明位宽 {width}",
    "Custom padding must contain exactly {width} bits": "Pad Bits 必须恰好包含 {width} 位",
    "Already Connected": "信号已连接",
    "'{dst}' belongs to an inout net with members {members}. Connect it to '{src}'?":
        "'{dst}' 属于成员为 {members} 的 INOUT Net。要将其连接到 '{src}' 吗？",
    "'{src}' already drives '{dst}'. Reconnect these endpoints?":
        "'{src}' 已是 '{dst}' 的 Driver。要重新连接这两个端点吗？",
    "'{dst}' is already driven by '{existing}'. Replace that driver with {driver}?":
        "'{dst}' 已由 '{existing}' 驱动。要将 Driver 替换为{driver}吗？",
    "a new top input port": "新的 INPUT 方向 Top Port",
    "Set Tie-off for {ref}": "设置 Tie-off 常量 — {ref}",
    "Tie-off expression": "Tie-off 表达式",
    "Smart Wiring": "智能批量连线",
    "Exact Name Match": "同名精确匹配",
    "Clock / Reset Broadcast": "Clock / Reset 全局广播",
    "Regex / Prefix Match": "正则 / 前缀匹配",
    "Bus / Interface Bundle": "总线 / 接口打包 (APB/AHB/AXI/SRAM)",
    "Use top-level inputs as drivers": "将 INPUT 方向的 Top Port 用作 Driver",
    "Detect automatically": "自动检测",
    "Any owner": "不限 Instance / TOP",
    "Clock source": "Clock 源",
    "Reset source": "Reset 源",
    "Source pattern": "源模式",
    "Target pattern": "目标模式",
    "Source owner": "源 Instance / TOP",
    "Target owner": "目标 Instance / TOP",
    "Source prefix": "源前缀",
    "Target prefix": "目标前缀",
    "Apply": "应用",
    "Rule": "规则",
    "Status/Reason": "状态 / 说明",
    "Preview Plan": "预览方案",
    "Apply Selected ({n})": "应用已选 ({n})",
    "Wiring mode": "连线模式",
    "Choose two different bundle owners.": "请选择不同的源和目标 Instance / TOP。",
    "Ready": "就绪",
    "Skipped": "已跳过",
    "{ready} ready, {skipped} skipped": "{ready} 项就绪，{skipped} 项已跳过",
    "Connected {n}\n{errors}": "已连接 {n} 项\n{errors}",
    "Matching signal {signal}": "匹配信号 {signal}",
    "Matching bundle signal": "匹配接口信号",
    "Exact name match": "同名精确匹配",
    "Regex / prefix match": "正则 / 前缀匹配",
    "Clock broadcast": "Clock 广播",
    "Reset broadcast": "Reset 广播",
    "Bus / interface bundle": "总线 / 接口打包",
    "Ambiguous multiple drivers": "匹配到多个 Driver，无法确定连线",
    "Source must be a resolved one-bit driver": "源必须是位宽已解析的单比特 Driver",
}

_LOCAL_LANG = "en"
_REGISTERED = False


def _core():
    global _REGISTERED
    try:
        from rtl_studio.gui import i18n as core_i18n
    except ImportError:
        return None
    if not _REGISTERED:
        core_i18n.register_translations(ZH_TRANSLATIONS)
        _REGISTERED = True
    return core_i18n


def get_language() -> str:
    core = _core()
    return core.get_language() if core is not None else _LOCAL_LANG


def set_language(lang: str) -> str:
    global _LOCAL_LANG
    core = _core()
    if core is not None:
        return core.set_language(lang)
    _LOCAL_LANG = "zh" if str(lang).lower().startswith("zh") else "en"
    return _LOCAL_LANG


def tr(text: str, *, lang: str | None = None, **kwargs) -> str:
    core = _core()
    if core is not None:
        return core.tr(text, lang=lang, **kwargs)
    active = lang or _LOCAL_LANG
    template = ZH_TRANSLATIONS.get(text, text) if active == "zh" else text
    return template.format(**kwargs) if kwargs else template
