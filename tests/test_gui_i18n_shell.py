"""Offscreen coverage of the workbench's live language selection."""

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QMessageBox

from rtl_studio.core.models import InstanceDefinition
from rtl_studio.core.project import Project
from rtl_studio.gui import i18n
from rtl_studio.gui.dialogs.instance_dialog import InstanceDialog
from rtl_studio.gui.dialogs.settings_dialog import ProjectSettingsDialog
from rtl_studio.gui.main_window import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app):
    workbench = MainWindow(theme_mode="dark")
    yield workbench
    workbench.project.dirty = False
    workbench.close()
    workbench.deleteLater()
    app.processEvents()


def test_default_language_and_translation_registration(monkeypatch):
    assert i18n.DEFAULT_LANGUAGE == i18n.get_language() == "en"
    assert i18n.SUPPORTED_LANGUAGES == ("en", "zh")
    assert i18n.tr("Generate Wrapper") == "Generate Wrapper"
    monkeypatch.setattr(i18n, "_ZH_TRANSLATIONS", i18n._ZH_TRANSLATIONS.copy())
    i18n.register_translations({"Inspect Pin {name}": "查看 Pin {name}"})
    i18n.register_translations({"Inspect Net": "查看 Net"})
    assert i18n.set_language("zh-CN") == "zh"
    assert i18n.tr("Generate Wrapper") == "生成 Wrapper"
    assert i18n.tr("Inspect Pin {name}", name="clk") == "查看 Pin clk"
    assert i18n.tr("Inspect Net") == "查看 Net"
    assert i18n.tr("Inspect Net", lang="en") == "Inspect Net"
    assert i18n.tr("Unregistered {name}", name="clk") == "Unregistered clk"


@pytest.mark.parametrize("alias", ["zh", "zh_CN", "zh-CN", "cn"])
def test_saved_language_round_trip(alias, isolated_theme_settings):
    settings = isolated_theme_settings
    assert i18n.load_saved_language() == "en"
    assert not settings.contains("appearance/language")
    i18n.save_language(alias)
    assert settings.value("appearance/language") == i18n.load_saved_language() == "zh"
    assert i18n.get_language() == "en"
    i18n.save_language("invalid")
    assert i18n.load_saved_language() == "en"
    assert i18n.normalize_language(None) == "en"


def test_main_window_loads_saved_language(app):
    i18n.save_language("zh")
    window = MainWindow(theme_mode="dark")
    try:
        assert window.language_button.text() == "语言: 中文"
        assert window.menuBar().actions()[0].text() == "文件"
    finally:
        window.close()
        window.deleteLater()


def test_live_toggle_retranslates_workbench(window, monkeypatch):
    menus = [action.menu() for action in window.menuBar().actions()]
    toolbar = window.toolbar.actions()
    explorer = window.project_explorer
    root = explorer.tree.topLevelItem(0)
    root.setExpanded(False)
    window.bottom_tabs.setCurrentIndex(3)
    schematic = window.open_schematic_preview()
    calls = []
    panels = (
        *window.signal_panels.values(), window.connection_detail, window.top_port_manager,
        window.drc_panel, window.wrapper_preview, window.message_log, schematic,
    )
    for panel in panels:
        def track_translation(widget=panel, retranslate=getattr(panel, "retranslate_ui", None)):
            calls.append((widget, i18n.get_language()))
            if retranslate is not None:
                retranslate()

        monkeypatch.setattr(panel, "retranslate_ui", track_translation, raising=False)

    assert window.language_action.shortcut() == QKeySequence("Ctrl+Shift+L")
    assert window.language_button.text() == "Lang: EN"
    assert [menu.title() for menu in menus] == ["File", "Project", "Import RTL", "Generate", "DRC", "Help"]
    assert [action.iconText() for action in toolbar] == ["New", "Open", "Save", "Add Instance", "Generate Wrapper", "Run DRC"]

    window.toggle_language()
    assert i18n.get_language() == i18n.load_saved_language() == "zh"
    assert [menu.title() for menu in menus] == ["文件", "工程", "导入 RTL", "生成", "DRC", "帮助"]
    assert [[action.text() for action in menu.actions() if not action.isSeparator()] for menu in menus] == [
        ["新建工程", "打开工程...", "保存工程", "另存为...", "导出连接表...", "导入连接表...", "退出"],
        ["添加 Instance...", "工程设置...", "智能批量连线...", "撤销", "重做"],
        ["导入 IP Filelist (.f)...", "反向导入现有 Top Module...", "导入 RTL 文件...", "导入 RTL 目录...",
         "重新解析 RTL", "检查源码变更"],
        ["生成 Wrapper", "刷新预览", "打开 Schematic 预览", "运行 Verilator Check"],
        ["运行 DRC", "管理 Waivers..."],
        ["打开示例工程", "快速指南", "关于"],
    ]
    assert [action.iconText() for action in toolbar] == ["新建", "打开", "保存", "添加 Instance", "生成 Wrapper", "运行 DRC"]
    assert window.language_button.text() == "语言: 中文"
    assert window.language_button.toolTip() == "切换界面语言 (Ctrl+Shift+L)"
    assert window.theme_button.text() == "主题: 深色"
    assert window.click_connect_button.text() == "Click Connect: 关"
    assert window.schematic_button.text() == "Schematic"
    assert [window.bottom_tabs.tabText(i) for i in range(5)] == [
        "Connection 详情", "Top Port 管理", "DRC 检查", "Wrapper 预览", "消息日志",
    ]
    assert window.bottom_tabs.currentIndex() == 3
    assert window._status_label.text() == "界面语言已切换为中文"
    assert explorer.title_label.text() == "工程浏览器"
    assert [explorer.tree.headerItem().text(i) for i in range(2)] == ["名称", "摘要"]
    assert explorer.add_button.text() == "+ 添加 Instance"
    assert explorer.remove_button.text() == "删除"
    assert explorer.settings_button.text() == "设置"
    assert root.text(0) == "RTL 文件 (0)"
    assert not root.isExpanded()
    context_menu = explorer._build_context_menu(QPoint(-1, -1))
    assert [action.text() for action in context_menu.actions()] == ["添加 Instance...", "工程设置..."]
    context_menu.deleteLater()
    assert calls == [(widget, "zh") for widget in panels]

    window.set_click_connect(True)
    assert window.click_connect_button.text() == "Click Connect: 开"
    window.language_button.click()
    assert i18n.get_language() == i18n.load_saved_language() == "en"
    assert window.language_button.text() == "Lang: EN"
    assert window.theme_button.text() == "Theme: Dark"
    assert window.click_connect_button.text() == "Click Connect: ON"
    assert window.bottom_tabs.tabText(3) == "Wrapper Preview"
    assert explorer.title_label.text() == "PROJECT EXPLORER"
    assert menus[3].actions()[2].text() == "Open Schematic Preview"
    assert window._status_label.text() == "Language switched to English"
    assert calls[len(panels):] == [(widget, "en") for widget in panels]


def test_main_window_prompts_translate_at_open(window, monkeypatch):
    i18n.set_language("zh")
    messages = []

    def decline(_parent, title, text, *_args):
        messages.append((title, text))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline)
    window.remove_instance("u_fifo")
    window.remove_rtl_file("fifo.sv")
    assert messages == [
        ("删除 Instance", "是否删除 u_fifo 及其连接？"),
        ("移除 RTL 文件", "是否将 fifo.sv 从工程中移除？"),
    ]


@pytest.mark.parametrize("language", ["en", "zh"])
def test_dialog_chrome(app, language):
    i18n.set_language(language)
    project = Project()
    existing = InstanceDefinition("u_fifo", "fifo", {"WIDTH": "32"})
    instance = InstanceDialog(project)
    edit = InstanceDialog(project, mode="edit", instance=existing)
    settings = ProjectSettingsDialog(project)
    labels = (
        instance.windowTitle(), edit.windowTitle(), instance.module_label.text(), instance.name_label.text(),
        instance.overrides_label.text(), *(instance.params_table.horizontalHeaderItem(i).text() for i in range(3)),
        instance.accept_button.text(), edit.accept_button.text(), instance.cancel_button.text(),
    )
    if language == "zh":
        assert labels == (
            "添加 Instance", "编辑 Instance 参数", "Module", "Instance 名称", "参数覆写", "Parameter",
            "默认值", "覆写值", "创建 Instance", "应用参数", "取消",
        )
        assert settings.windowTitle() == "工程设置"
        assert [settings.tabs.tabText(i) for i in range(3)] == ["常规", "RTL 与预处理器", "文件顺序"]
        assert settings.top_module_label.text() == "Top Module 名称"
        assert settings.ansi_style_check.text() == "ANSI 风格 Port 声明"
        assert settings.wrapper_language_label.text() == "Wrapper 输出语言"
        assert settings.buttons.button(QDialogButtonBox.StandardButton.Ok).text() == "确定"
    else:
        assert labels == (
            "Add Instance", "Edit Instance Parameters", "Module", "Instance name", "Parameter overrides",
            "Parameter", "Default", "Override", "Create Instance", "Apply Parameters", "Cancel",
        )
        assert settings.windowTitle() == "Project Settings"
        assert [settings.tabs.tabText(i) for i in range(3)] == ["General", "RTL && Preprocessor", "File Order"]
        assert settings.top_module_label.text() == "Top module name"
        assert settings.ansi_style_check.text() == "Use ANSI-style port declarations"
        assert settings.wrapper_language_label.text() == "Wrapper language"
        assert settings.buttons.button(QDialogButtonBox.StandardButton.Ok).text() == "OK"
    assert settings.wrapper_language_combo.itemText(1) == "SystemVerilog (.sv)"
    assert settings.wrapper_language_combo.itemText(0) == "Verilog-2001 (.v)"

    edit.params_table.item(0, 2).setText("64")
    settings.top_module_name_edit.setText("my_top")
    i18n.set_language("zh" if language == "en" else "en")
    edit.retranslate_ui()
    settings.retranslate_ui()
    assert edit.parameter_overrides() == {"WIDTH": "64"}
    assert settings.settings_values()["top_module_name"] == "my_top"
