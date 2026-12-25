"""Exercise bilingual signal and connection UI with the offscreen Qt backend."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QMessageBox

from rtl_studio.core.models import ConnectionStatus, InstanceDefinition, Net, NetType, PortInfo, WidthMapping
from rtl_studio.core.project import Project
from rtl_studio.gui.dialogs.confirm_dialogs import (
    build_already_connected_dialog, build_tie_off_dialog, confirm_replace_connection_message,
)
from rtl_studio.gui.dialogs.smart_wiring_dialog import SmartWiringDialog
from rtl_studio.gui.dialogs.width_mapping_dialog import WidthMappingDialog
from rtl_studio.gui.i18n_signals import get_language, set_language
from rtl_studio.gui.widgets.signal_panel import SignalPanelWidget


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def restore_language():
    previous = get_language()
    set_language("en")
    yield
    set_language(previous)


@pytest.fixture
def project():
    project = Project()
    project.add_instance(InstanceDefinition("driver", "producer", resolved_ports=[
        PortInfo("data", "output", 4), PortInfo("stale", "output", 2),
        PortInfo("pad", "inout", 1),
        *(PortInfo(f"free_{n:02}", "output", 4) for n in range(30)),
    ]))
    project.add_instance(InstanceDefinition("sink", "consumer", resolved_ports=[
        PortInfo("data", "input", 4), PortInfo("stale", "input", 2),
        PortInfo("free", "input", 1), PortInfo("tied", "input", 1),
        PortInfo("pad", "inout", 1), PortInfo("unused_pad", "inout", 1), PortInfo("unknown_pad", "inout"),
        PortInfo("open_pad", "inout", 1), PortInfo("conflict_pad", "inout", 1),
    ]))
    engine = project.connection_engine
    engine.connect("driver.data", "sink.data")
    project.add_top_port("observed", "output", width=4)
    engine.connect("driver.data", "TOP:observed")
    engine.connect("driver.stale", "sink.stale").status = ConnectionStatus.STALE
    engine.connect("driver.pad", "sink.pad")
    engine.set_tie_off("sink.tied", "1'b0")
    project.nets["open"] = Net("open", "open", net_type=NetType.INOUT, inout_members=["sink.open_pad"])
    project.nets["conflict"] = Net("conflict", "conflict", sinks=["sink.conflict_pad"])
    return project


@pytest.mark.parametrize(("mode", "search", "action", "ref", "statuses", "menu_labels"), [
    ("output", "搜索 Output / Top Input 信号...", "导出到 Top Port", "driver.data",
     {"CONNECTED", "UNCONNECTED", "STALE"}, {"查看所有 Sinks...", "导出到 Top Port (自动创建)", "重命名 Net..."}),
    ("input", "搜索 Input / Top Output 信号...", "从 Top Port 引入", "sink.data",
     {"CONNECTED", "UNCONNECTED", "STALE", "TIED"}, {"查看 Driver 与 Net", "使用位宽映射连接...", "断开连接"}),
    ("inout", "搜索 Inout 端点...", None, "driver.pad",
     {"CONNECTED", "UNCONNECTED", "OPEN", "UNKNOWN", "CONFLICT"}, {"设为 Inout 源", "从 Net 断开", "添加 Top Inout..."}),
], ids=["output", "input", "inout"])
def test_signal_panel_switches_language_in_place(app, project, mode, search, action, ref, statuses, menu_labels):
    panel = SignalPanelWidget(mode, project=project)
    panel.resize(725, 330)
    panel.show()
    app.processEvents()
    assert panel.search_edit.placeholderText() == "Search signals"
    assert panel.locate_endpoint(ref)
    selected = panel.tree.currentItem()
    panel.set_click_connect_enabled(True)
    vertical = panel.tree.verticalScrollBar()
    if mode == "output":
        assert vertical.maximum() > 5
        vertical.setValue(5)
    scroll = vertical.value()

    set_language("zh")
    panel.retranslate_ui()
    app.processEvents()
    assert panel.search_edit.placeholderText() == search
    assert panel.filter_combo.currentText() == "全部"
    assert panel.group_combo.currentText() == "按 Instance 分组"
    assert panel.export_view_state() == {"filter": "All", "group": "By Instance", "sort": [0, True]}
    assert panel.tree.currentItem() is selected
    assert panel.tree.selectedItems() == [selected]
    assert vertical.value() == scroll
    assert {item.text(panel.tree.columnCount() - 1) for item in panel._items.values()} == statuses
    assert [panel.tree.headerItem().text(i) for i in (0, 1, 2, 3, 4, panel.tree.columnCount() - 1)] == [
        "Instance", "Module", "Port", "Width", "Type", "Status",
    ]
    assert [panel.filter_combo.itemText(i) for i in range(panel.filter_combo.count())] == [
        "全部", "已连接", "未连接", "STALE", "TIED", "OPEN", "UNKNOWN", "CONFLICT",
    ]
    assert "Click Connect 已开启" in panel.hint_label.text()
    if action is not None:
        assert panel.action_button.text() == action
    assert menu_labels <= {entry.text() for entry in panel._context_menu(selected).actions()}

    group = "By Instance" if mode == "inout" else "By Module"
    state = {"filter": "Connected", "group": group, "sort": [3, False]}
    panel.restore_view_state(state)
    assert panel.filter_combo.currentText() == "已连接"
    if mode != "inout":
        assert panel.group_combo.currentText() == "按 Module 分组"
    assert panel.export_view_state() == state
    panel.search_edit.setText(ref)
    visible = set(panel._items)
    assert ref in visible

    set_language("en")
    panel.retranslate_ui()
    assert panel.search_edit.placeholderText() == "Search signals"
    assert panel.search_edit.text() == ref
    assert set(panel._items) == visible
    assert panel.filter_combo.currentText() == "Connected"
    assert panel.group_combo.currentText() == group
    assert panel.export_view_state() == state
    assert "View Details" in {entry.text() for entry in panel._context_menu(panel.tree.currentItem()).actions()}
    panel.close()


def test_width_mapping_switches_language_without_changing_verilog(app):
    set_language("zh")
    dialog = WidthMappingDialog("driver.data", "sink.data", 2, 4, replaced_driver="old.out")
    assert dialog.windowTitle() == "位宽不匹配 — 选择连接方式"
    assert dialog.banner_label.text() == (
        "源  driver.data (2 位)\n目标  sink.data (4 位)\n位宽差  +2 位\n"
        "已确认替换。点击连接将断开现有 Driver 'old.out'。"
    )
    assert dialog._form.labelForField(dialog.mapping_combo).text() == "映射模式"
    assert dialog.preview_heading.text() == "生成的表达式预览"
    assert dialog.connect_button.text() == "连接"
    cancel = dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel)
    assert cancel.text() == "取消"
    dialog.mapping_combo.setCurrentText("EXTEND_CUSTOM")
    dialog.pad_edit.setText("1'b1")
    assert dialog.preview.toPlainText() == "Pad Bits 必须声明位宽 2"
    dialog.pad_edit.setText("2'b10")
    assert dialog._form.labelForField(dialog.pad_edit).text() == "自定义拼接位 (Pad Bits)"
    assert dialog.preview.toPlainText() == "{2'b10, src}"

    bit_dialog = WidthMappingDialog("driver.data", "sink.data", 4, 1, mismatch_mode=False)
    assert bit_dialog.windowTitle() == "位宽映射连接"
    bit_dialog.mapping_combo.setCurrentText("BIT_SELECT")
    bit_dialog.lsb_spin.setValue(2)
    assert bit_dialog._lsb_label.text() == "INDEX"
    assert bit_dialog.preview.toPlainText() == "src[2]"

    set_language("en")
    dialog.retranslate_ui()
    assert dialog.windowTitle() == "Width Mismatch — Choose Connection Method"
    assert dialog.connect_button.text() == "Connect"
    assert cancel.text() == "Cancel"
    assert dialog.selected_mapping() == (WidthMapping.EXTEND_CUSTOM, None, None, "2'b10")
    assert dialog.preview.toPlainText() == "{2'b10, src}"


@pytest.mark.parametrize(("lang", "title", "fragment", "tie_title"), [
    ("zh", "信号已连接", "替换为新的", "设置 Tie-off 常量 — sink.data"),
    ("en", "Already Connected", "with a new", "Set Tie-off for sink.data"),
], ids=["zh", "en"])
def test_confirmation_and_tie_off_dialogs(app, lang, title, fragment, tie_title):
    set_language(lang)
    message = confirm_replace_connection_message(None, "sink.data", "driver.data")
    assert fragment in message
    assert "'sink.data'" in message and "'driver.data'" in message
    reconnect = confirm_replace_connection_message("driver.data", "sink.data", "driver.data")
    assert ("重新连接" if lang == "zh" else "Reconnect") in reconnect
    inout = confirm_replace_connection_message("driver.pad", "sink.pad", ["TOP:pad", "sink.pad"])
    assert "TOP:pad, sink.pad" in inout
    assert ("INOUT Net" if lang == "zh" else "inout net") in inout
    dialog = build_already_connected_dialog(None, title="Already Connected", message=message)
    assert dialog.windowTitle() == title
    assert dialog.text() == message
    assert dialog.standardButton(dialog.defaultButton()) == QMessageBox.StandardButton.No
    assert dialog.standardButton(dialog.escapeButton()) == QMessageBox.StandardButton.No
    dialog.show()
    QTest.keyClick(dialog, Qt.Key.Key_Return)
    assert dialog.result() == QMessageBox.StandardButton.No

    tie_dialog, edit = build_tie_off_dialog(None, "sink.data", "4'b1001")
    assert tie_dialog.windowTitle() == tie_title
    assert edit.text() == edit.selectedText() == "4'b1001"
    expected_label = "Tie-off 表达式" if lang == "zh" else "Tie-off expression"
    assert tie_dialog.layout().labelForField(edit).text() == expected_label


def test_smart_wiring_switches_language_and_keeps_preview_selection(app):
    project = Project()
    project.add_instance(InstanceDefinition("src", "producer", resolved_ports=[
        PortInfo("data", "output", 4), PortInfo("ready", "output", 1),
    ]))
    project.add_instance(InstanceDefinition("dst", "consumer", resolved_ports=[
        PortInfo("data", "input", 4), PortInfo("ready", "input", 1),
    ]))
    dialog = SmartWiringDialog(project)
    dialog.preview_button.click()
    dialog.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)

    set_language("zh")
    dialog.retranslate_ui()
    assert dialog.windowTitle() == "智能批量连线"
    assert [dialog.mode_combo.itemText(i) for i in range(dialog.mode_combo.count())] == [
        "同名精确匹配", "Clock / Reset 全局广播", "正则 / 前缀匹配", "总线 / 接口打包 (APB/AHB/AXI/SRAM)",
    ]
    assert dialog.preview_button.text() == "预览方案"
    assert dialog.close_button.text() == "取消"
    assert dialog.apply_button.text() == "应用已选 (1)"
    assert [dialog.table.horizontalHeaderItem(i).text() for i in range(6)] == [
        "应用", "Source", "Destination", "Mapping", "规则", "状态 / 说明",
    ]
    assert [dialog.table.item(0, i).text() for i in range(1, 6)] == [
        "src.data", "dst.data", "FULL", "同名精确匹配", "就绪 · 匹配信号 data",
    ]
    assert dialog.table.item(0, 0).checkState() == Qt.CheckState.Unchecked

    set_language("en")
    dialog.retranslate_ui()
    assert dialog.windowTitle() == "Smart Wiring"
    assert dialog.preview_button.text() == "Preview Plan"
    assert dialog.apply_button.text() == "Apply Selected (1)"
    assert dialog.status.text() == "2 ready, 0 skipped"
    assert dialog.table.item(0, 5).text() == "Ready · Matching signal data"
