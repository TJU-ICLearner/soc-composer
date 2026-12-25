"""Translation and persistence for the workbench UI language."""

from PySide6.QtCore import QSettings


DEFAULT_LANGUAGE = "en"
SUPPORTED_LANGUAGES = ("en", "zh")
_LANGUAGE_KEY = "appearance/language"
_language = DEFAULT_LANGUAGE

_ZH_TRANSLATIONS = {
    # Workbench menus, toolbar, and tabs.
    "File": "文件",
    "Project": "工程",
    "Import RTL": "导入 RTL",
    "Generate": "生成",
    "Help": "帮助",
    "New": "新建",
    "Open...": "打开工程...",
    "Save": "保存",
    "Save As...": "另存为...",
    "Export Connection Table...": "导出连接表...",
    "Import Connection Table...": "导入连接表...",
    "Exit": "退出",
    "Add Instance...": "添加 Instance...",
    "Project Settings...": "工程设置...",
    "Smart Batch Connect...": "智能批量连线...",
    "Undo": "撤销",
    "Redo": "重做",
    "Import RTL Files...": "导入 RTL 文件...",
    "Import RTL Folder...": "导入 RTL 目录...",
    "Re-parse RTL": "重新解析 RTL",
    "Check Source Changes": "检查源码变更",
    "Generate Wrapper": "生成 Wrapper",
    "Refresh Preview": "刷新预览",
    "Open Schematic Preview": "打开 Schematic 预览",
    "Run Verilator Check": "运行 Verilator Check",
    "Run DRC": "运行 DRC",
    "Waivers...": "管理 Waivers...",
    "Open Example Project": "打开示例工程",
    "Quick Guide": "快速指南",
    "About": "关于",
    "Workbench": "工作台",
    "New Project": "新建工程",
    "Open Project": "打开工程",
    "Save Project": "保存工程",
    "Open": "打开",
    "Toggle Theme": "切换主题",
    "Theme: Dark": "主题: 深色",
    "Theme: Light": "主题: 浅色",
    "Theme set to Dark": "已切换为深色主题",
    "Theme set to Light": "已切换为浅色主题",
    "Lang: EN": "语言: 中文",
    "Switch UI language (Ctrl+Shift+L)": "切换界面语言 (Ctrl+Shift+L)",
    "Language switched to English": "界面语言已切换为中文",
    "Click Connect: OFF": "Click Connect: 关",
    "Click Connect: ON": "Click Connect: 开",
    "Connection Detail": "Connection 详情",
    "Top Port Manager": "Top Port 管理",
    "DRC": "DRC",
    "DRC Check": "DRC 检查",
    "Wrapper Preview": "Wrapper 预览",
    "Message Log": "消息日志",
    "{modules} mod · {instances} inst · {connections} conn": (
        "{modules} Module · {instances} Instance · {connections} 条连接"
    ),
    "{stats} · {ports} top": "{stats} · {ports} Top Port",
    "DRC: {count} ERROR": "DRC: {count} 个错误",
    "DRC: {count} ERRORS": "DRC: {count} 个错误",
    "DRC: {count} WARN": "DRC: {count} 个警告",
    "DRC: PASS": "DRC: 通过",
    # Workbench prompts and status messages.
    "Operation Failed": "操作失败",
    "Unsaved Changes": "未保存的更改",
    "Save your changes before continuing?": "继续前是否保存更改？",
    "Opened {name}": "已打开 {name}",
    "New project": "已新建工程",
    "Saved {name}": "已保存 {name}",
    "Save Project As": "工程另存为",
    "RTL Studio Projects (*.rtlis *.ldrit)": "RTL Studio 工程 (*.rtlis *.ldrit)",
    "RTL Sources (*.v *.sv *.vh *.svh *.h)": "RTL 源文件 (*.v *.sv *.vh *.svh *.h)",
    "Added instance {name}": "已添加 Instance {name}",
    "Updated parameters for {name}": "已更新 {name} 的参数",
    "Rename Instance": "重命名 Instance",
    "Renamed instance {name} to {new_name}": "已将 Instance {name} 重命名为 {new_name}",
    "Remove {name} and its connections?": "是否删除 {name} 及其连接？",
    "Removed instance {name}": "已删除 Instance {name}",
    "Updated project settings": "已更新工程设置",
    "Import RTL Files": "导入 RTL 文件",
    "No RTL files found": "未找到 RTL 文件",
    "Import RTL Folder": "导入 RTL 目录",
    "Remove RTL File": "移除 RTL 文件",
    "Remove {name} from the project?": "是否将 {name} 从工程中移除？",
    "Re-parsed RTL sources": "已重新解析 RTL 源码",
    "No RTL source changes": "RTL 源码无变更",
    "Added modules: {names}": "新增的 Module: {names}",
    "Removed modules: {names}": "移除的 Module: {names}",
    "Changed modules: {names}": "变更的 Module: {names}",
    "Apply RTL Source Changes": "应用 RTL 源码变更",
    "Apply the detected changes?": "是否应用检测到的变更？",
    "Applied RTL source changes": "已应用 RTL 源码变更",
    "Selection cleared": "已清除选择",
    "Source selected: {ref}": "已选择源: {ref}",
    "Already Connected": "信号已连接",
    "Connected {src} to {dst}": "已将 {src} 连接到 {dst}",
    "Connect with Width Mapping": "位宽映射连接",
    "There are no resolved source ports.": "没有已解析的源 Port。",
    "Source endpoint": "源端点",
    "Disconnected {src} from {dst}": "已断开 {src} 与 {dst} 的连接",
    "Disconnected {refs}": "已断开 {refs} 的连接",
    "Rename Net": "重命名 Net...",
    "Net name": "Net 名称",
    "Renamed net to {name}": "已将 Net 重命名为 {name}",
    "Updated connection width mapping": "已更新连接的位宽映射",
    "Set tie-off on {ref} to {value}": "已将 {ref} 的 Tie-off 设为 {value}",
    "Cleared tie-off on {ref}": "已清除 {ref} 的 Tie-off",
    "Exported {ref} to a top port": "已将 {ref} 导出为 Top Port",
    "Connected {ref} from a top input": "已将顶层 Input 连接到 {ref}",
    "Added top port {name}": "已添加 Top Port {name}",
    "Updated top port {name}": "已更新 Top Port {name}",
    "Remove Top Port": "删除 Top Port",
    "Removed top port {name}": "已删除 Top Port {name}",
    "Moved top port {name}": "已移动 Top Port {name}",
    "DRC found {errors} error(s), {warnings} warning(s), {waived} waived": (
        "DRC 检测到 {errors} 个错误、{warnings} 个警告、{waived} 个已 Waive 的问题"
    ),
    "Waived {rule}": "已 Waive {rule}",
    "Updated DRC waivers": "已更新 DRC Waivers",
    "Save Wrapper As": "Wrapper 另存为",
    "DRC Errors Block Generation": "DRC 错误阻止生成",
    "Open Preview": "打开预览",
    "Force Generate & Save...": "强制生成并保存...",
    "Save Wrapper": "保存 Wrapper",
    "Generated wrapper {name}": "已生成 Wrapper {name}",
    "Verilator Check": "Verilator 检查",
    "Generate a wrapper preview before running Verilator.": "运行 Verilator 前请先生成 Wrapper 预览。",
    "Smart Batch Connect added {count} connection(s)": "智能批量连线添加了 {count} 条连接",
    "Exported connection table to {name}": "已将连接表导出到 {name}",
    "Export Connection Table": "导出连接表",
    "Imported connection table. {summary}": "已导入连接表。{summary}",
    "Import Connection Table": "导入连接表",
    "Connection Tables (*.csv *.json *.yaml *.yml)": "连接表 (*.csv *.json *.yaml *.yml)",
    "Apply the valid changes?": "是否应用有效的更改？",
    "No connection table changes applied. {summary}": "未应用连接表更改。{summary}",
    (
        "Import RTL and add instances in Project Explorer.\n\n"
        "Turn on Click Connect, select an output, then click input ports to connect them. "
        "Click two inout ports to join them. Press Esc to clear the active source.\n\n"
        "Run DRC with F7 and generate the wrapper with Ctrl+G."
    ): (
        "导入 RTL 后，在工程浏览器中添加 Instance。\n\n"
        "开启 Click Connect，先选择一个 Output，再点击要连接的 Input Port。"
        "依次点击两个 Inout Port 可将它们连接。按 Esc 清除当前选中的源。\n\n"
        "按 F7 运行 DRC，按 Ctrl+G 生成 Wrapper。"
    ),
    "About RTL Integration Studio": "关于 RTL Integration Studio",
    # Edit history labels.
    "Connect endpoints": "连接端点",
    "Disconnect": "断开连接",
    "Disconnect endpoint": "断开端点",
    "Disconnect endpoints": "断开端点",
    "Update connection mapping": "更新连接映射",
    "Rename net": "重命名 Net",
    "Set tie-off": "设置 Tie-off",
    "Clear tie-off": "清除 Tie-off",
    "Export output to top port": "将 Output 导出为 Top Port",
    "Connect input from top port": "从 Top Port 连接 Input",
    "Add instance": "添加 Instance",
    "Update instance parameters": "更新 Instance 参数",
    "Rename instance": "重命名 Instance",
    "Remove instance": "删除 Instance",
    "Add top port": "添加 Top Port",
    "Edit top port": "编辑 Top Port",
    "Remove top port": "删除 Top Port",
    "Move top port": "移动 Top Port",
    "Add waiver": "添加 Waiver",
    "Remove waiver": "删除 Waiver",
    "Smart batch connect": "智能批量连线",
    "Import connection table": "导入连接表",
    # Project Explorer.
    "PROJECT EXPLORER": "工程浏览器",
    "Name": "名称",
    "Summary": "摘要",
    "+ Instance": "+ 添加 Instance",
    "Remove": "删除",
    "Settings": "设置",
    "RTL FILES": "RTL 文件",
    "(no RTL imported)": "（尚未导入 RTL）",
    "(no modules parsed)": "（尚未解析 Module）",
    "(no instances)": "（无 Instance）",
    "{count} inst": "{count} 个 Instance",
    "Copy File Path": "复制文件路径",
    "Remove File From Project": "从工程移除文件",
    "Instantiate Module...": "实例化 Module...",
    "Copy Module Name": "复制 Module 名称",
    "Locate in Signals": "在信号表中定位",
    "Rename Instance...": "重命名 Instance...",
    "Edit Parameters...": "编辑参数...",
    "Remove Instance": "删除 Instance",
    # Instance dialog.
    "Add Instance": "添加 Instance",
    "Edit Instance Parameters": "编辑 Instance 参数",
    "Instance name": "Instance 名称",
    "Parameter overrides": "参数覆写",
    "Default": "默认值",
    "Override": "覆写值",
    "Leave Override empty to keep the default value. Expressions such as 64 or 8*2 are allowed.": (
        "覆写值留空时使用默认值。支持 64 或 8*2 等表达式。"
    ),
    "{ports} ports · {inputs} input · {outputs} output · {inouts} inout · {parameters} parameter": (
        "{ports} Port · {inputs} Input · {outputs} Output · {inouts} Inout · {parameters} 个参数"
    ),
    "{ports} ports · {inputs} input · {outputs} output · {inouts} inout · {parameters} parameters": (
        "{ports} Port · {inputs} Input · {outputs} Output · {inouts} Inout · {parameters} 个参数"
    ),
    "Apply Parameters": "应用参数",
    "Create Instance": "创建 Instance",
    "Invalid instance": "无效的 Instance",
    "Select a module to instantiate.": "请选择要实例化的 Module。",
    "Invalid instance name": "无效的 Instance 名称",
    "Enter a valid Verilog identifier.": "请输入有效的 Verilog 标识符。",
    "Instance name in use": "Instance 名称已被使用",
    "Choose a name that is unique in the wrapper scope.": "请选择在 Wrapper 作用域内唯一的名称。",
    # Project Settings.
    "Project Settings": "工程设置",
    "General": "常规",
    "RTL && Preprocessor": "RTL 与预处理器",
    "File Order": "文件顺序",
    "Top module name": "Top Module 名称",
    "Output directory": "输出目录",
    "Browse...": "浏览...",
    "Wrapper language": "Wrapper 输出语言",
    "Use ANSI-style port declarations": "ANSI 风格 Port 声明",
    "Emit wrapper header": "生成文件头注释",
    "Include DRC status": "文件头包含 DRC 状态",
    "Include directories": "Include 路径",
    "Defines": "预处理器 Defines",
    "Add Directory...": "添加目录...",
    "Remove Selected": "移除选中",
    "Add Define": "添加 Define",
    "{count} RTL files": "{count} 个 RTL 文件",
    "Move Up": "上移",
    "Move Down": "下移",
    "Select Output Directory": "选择输出目录",
    "Select Include Directory": "选择 Include 目录",
    "Invalid top module name": "无效的 Top Module 名称",
    "Enter a valid Verilog identifier for the top module name.": (
        "请为 Top Module 输入有效的 Verilog 标识符。"
    ),
    "OK": "确定",
    "Cancel": "取消",
    "Yes": "是",
    "No": "否",
}


def normalize_language(lang: str | None) -> str:
    normalized = (lang or "").strip().lower().replace("-", "_")
    return "zh" if normalized in ("zh", "zh_cn", "cn") else DEFAULT_LANGUAGE


def get_language() -> str:
    return _language


def set_language(lang: str) -> str:
    global _language
    _language = normalize_language(lang)
    return _language


def load_saved_language() -> str:
    settings = QSettings("RTLStudio", "RTL Integration Studio")
    return normalize_language(settings.value(_LANGUAGE_KEY, DEFAULT_LANGUAGE, type=str))


def save_language(lang: str) -> None:
    settings = QSettings("RTLStudio", "RTL Integration Studio")
    settings.setValue(_LANGUAGE_KEY, normalize_language(lang))
    settings.sync()


def register_translations(zh_map: dict[str, str]) -> None:
    _ZH_TRANSLATIONS.update(zh_map)


def tr(text: str, *, lang: str | None = None, **kwargs) -> str:
    if (lang or get_language()) == "zh":
        text = _ZH_TRANSLATIONS.get(text, text)
    return text.format(**kwargs) if kwargs else text
