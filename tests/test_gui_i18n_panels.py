"""Verify live UI translation preserves RTL data and workbench state."""

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from rtl_studio.checker.drc import DrcFinding, DrcReport, DrcSeverity
from rtl_studio.core.models import Waiver, WidthMapping
from rtl_studio.core.project import Project
from rtl_studio.generator.verilator import VerilatorResult
from rtl_studio.gui.dialogs.top_port_dialog import TopPortDialog
from rtl_studio.gui.dialogs.waiver_dialog import WaiveFindingDialog, WaiversManagerDialog
from rtl_studio.gui.i18n_panels import get_language, set_language, tr
from rtl_studio.gui.schematic.dialog import SchematicDialog, SchematicPreviewWidget
from rtl_studio.gui.widgets.connection_detail import ConnectionDetailWidget
from rtl_studio.gui.widgets.drc_panel import DrcPanelWidget
from rtl_studio.gui.widgets.message_log import MessageLogWidget
from rtl_studio.gui.widgets.top_port_manager import TopPortManagerWidget
from rtl_studio.gui.widgets.wrapper_preview import RtlSourceViewerDialog, WrapperPreviewWidget


@pytest.fixture(scope="module", autouse=True)
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def english_ui():
    previous = get_language()
    set_language("en")
    yield
    set_language(previous)


@pytest.fixture
def finding():
    return DrcFinding("FLOATING_OUTPUT", DrcSeverity.WARNING, "Output has no sinks", instance="u0", port="out")


def switch(widget, lang):
    set_language(lang)
    widget.retranslate_ui()


def headers(table):
    return [table.horizontalHeaderItem(col).text() for col in range(table.columnCount())]


def button_text(dialog, button):
    return dialog.findChild(QDialogButtonBox).button(button).text()


def test_translation_helper_defaults_formats_and_overrides():
    assert get_language() == "en"
    assert tr("Zoom: {pct}%", pct=90) == "Zoom: 90%"
    assert tr("Zoom: {pct}%", lang="zh", pct=90) == "缩放: 90%"
    assert get_language() == "en"
    assert set_language("zh") == "zh"
    assert tr("FULL") == "FULL"
    assert tr("Zoom: {pct}%", lang="en", pct=90) == "Zoom: 90%"


def test_connection_detail_language_keeps_mapping_and_unsaved_edits():
    fixture = Path(__file__).resolve().parents[1] / "examples" / "acceptance_example" / "acceptance_example.rtlis"
    project = Project.load(fixture)
    widget = ConnectionDetailWidget()
    assert widget.header.text() == "CONNECTION DETAIL"
    switch(widget, "zh")
    assert widget.subtitle.text() == "点击任意信号行查看其 Net 与连接"
    widget.inspect_endpoint(project, "u_apb.pwdata")
    assert widget.header.text() == "CONNECTION 详情"
    assert widget._net_form.labelForField(widget.net_width_label).text() == "Net 位宽"
    assert widget.net_status_label.text() == "OK"
    assert widget.net_width_label.text() == "32 位 [31:0]"
    assert [widget.mapping_combo.itemText(i) for i in range(widget.mapping_combo.count())] == list(WidthMapping)
    widget.mapping_combo.setCurrentText("EXTEND_CUSTOM")
    widget.net_name_edit.setText("edited_name")
    widget.pad_edit.setText("2'b01")
    switch(widget, "en")
    assert widget.net_width_label.text() == "32 bit [31:0]"
    assert widget.mapping_combo.currentText() == "EXTEND_CUSTOM"
    assert widget.net_name_edit.text() == "edited_name"
    assert widget.pad_edit.text() == "2'b01"


def test_top_port_manager_language_keeps_table_selection():
    project = Project()
    project.add_top_port("pad", "INOUT", signed=True, description="User description")
    widget = TopPortManagerWidget()
    widget.refresh(project, "pad")
    switch(widget, "zh")
    assert widget.header.text() == "TOP PORT 管理"
    assert widget.add_inout_button.text() == "+ 添加 Top Inout..."
    assert headers(widget.table) == ["#", "名称", "方向", "位宽", "类型", "Signed", "连接数", "描述"]
    assert widget.selected_port() == "pad"
    assert widget.table.item(0, 2).text() == "INOUT"
    assert widget.table.item(0, 5).text() == "是"
    assert widget.table.item(0, 7).text() == "User description"
    switch(widget, "en")
    assert widget.table.item(0, 5).text() == "Yes"
    assert widget.summary.text() == "1 ports · 0 input · 0 output · 1 inout"
    assert widget.selected_port() == "pad"


@pytest.mark.parametrize("editing", [False, True], ids=["add", "edit"])
def test_top_port_dialog_language_keeps_form_values(editing):
    project = Project()
    project.add_top_port("pad", "INOUT")
    dialog = TopPortDialog(project, "pad" if editing else None, default_direction="INOUT")
    dialog.name_edit.setText("draft")
    dialog.width_spin.setValue(8)
    switch(dialog, "zh")
    assert dialog.windowTitle() == ("编辑 Top Port" if editing else "添加 Top Port")
    assert dialog._form.labelForField(dialog.name_edit).text() == "Port 名称"
    assert button_text(dialog, QDialogButtonBox.StandardButton.Ok) == "确定"
    assert dialog.direction_combo.currentText() == "INOUT"
    switch(dialog, "en")
    assert dialog.windowTitle() == ("Edit Top Port" if editing else "Add Top Port")
    assert dialog.name_edit.text() == "draft"
    assert dialog.width_spin.value() == 8


def test_drc_panel_language_keeps_rule_severity_filters_and_selection(finding):
    widget = DrcPanelWidget()
    widget.refresh(None, DrcReport([finding]))
    widget.filter_buttons[DrcSeverity.INFO].setChecked(False)
    widget.table.selectRow(0)
    switch(widget, "zh")
    assert widget.header.text() == "DRC 规则检查"
    assert widget.run_button.text() == "▶ 运行 DRC"
    assert headers(widget.table) == ["级别", "Rule ID", "Instance", "Port", "Net", "描述", "源文件", "行号"]
    assert widget.filter_buttons[DrcSeverity.WARNING].text() == "WARNING 1"
    assert widget.table.item(0, 0).text() == "WARNING"
    assert widget.table.item(0, 1).text() == "FLOATING_OUTPUT"
    assert widget.table.item(0, 5).text() == finding.description
    menu = widget._build_context_menu(QPoint(0, 0))
    assert [action.text() for action in menu.actions()] == [
        "定位受影响 Port", "查看 RTL 源码...", "Waive 此条目...", "复制描述",
    ]
    switch(widget, "en")
    assert widget.filter_buttons[DrcSeverity.WARNING].text() == "Warning 1"
    assert not widget.filter_buttons[DrcSeverity.INFO].isChecked()
    assert widget.waive_button.isEnabled()


def test_waive_finding_dialog_language_keeps_scope_and_reason(finding):
    dialog = WaiveFindingDialog(finding)
    dialog.instance_radio.setChecked(True)
    dialog.reason_edit.setText("Expected unused output")
    switch(dialog, "zh")
    assert dialog.windowTitle() == "Waive DRC 条目"
    assert dialog.port_radio.text() == "仅当前 Instance 'u0' 的 Port 'out'"
    assert dialog.instance_radio.text() == "整个 Instance 'u0'（所有 Port）"
    assert dialog.rule_radio.text() == "整条规则 'FLOATING_OUTPUT'（所有 Instance / Port）"
    assert button_text(dialog, QDialogButtonBox.StandardButton.Ok) == "确认 Waive"
    switch(dialog, "en")
    assert dialog.windowTitle() == "Waive Finding"
    assert dialog.instance_radio.isChecked()
    assert dialog.reason_edit.text() == "Expected unused output"


def test_waivers_manager_language_keeps_selected_waiver():
    project = Project()
    project.add_waiver(Waiver("FLOATING_OUTPUT", "u0", "out", "Expected unused output"))
    dialog = WaiversManagerDialog(project)
    dialog.table.selectRow(0)
    switch(dialog, "zh")
    assert dialog.windowTitle() == "管理 DRC Waivers"
    assert dialog.remove_button.text() == "移除选中 Waiver"
    assert button_text(dialog, QDialogButtonBox.StandardButton.Close) == "关闭"
    assert dialog.table.item(0, 0).text() == "FLOATING_OUTPUT"
    switch(dialog, "en")
    assert dialog.windowTitle() == "DRC Waivers"
    assert dialog.remove_button.isEnabled()


def test_wrapper_preview_language_preserves_generated_code_and_output_format():
    project = Project()
    project.add_top_port("data", "INPUT", width=8)
    widget = WrapperPreviewWidget()
    widget.refresh(project, DrcReport())
    widget.output_combo.setCurrentIndex(1)
    code = widget.preview_text
    assert code and widget.drc_banner.text() == "DRC passed."
    widget.set_verilator_result(VerilatorResult(True, True))
    format_changes = QSignalSpy(widget.language_changed)
    switch(widget, "zh")
    assert widget.output_label.text() == "输出格式"
    assert widget.top_module_label.text() == "Top Module"
    assert widget.schematic_button.text() == "Schematic 预览"
    assert widget.output_combo.currentText() == "SystemVerilog (.sv)"
    assert widget.verilator_button.text() == "▶ Verilator Check"
    assert widget.diff_button.text() == "Diff"
    assert widget.drc_banner.text().startswith("DRC PASSED")
    assert widget.verilator_status.text() == "Verilator 状态: PASSED"
    assert widget.editor.toPlainText() == widget.preview_text == code
    switch(widget, "en")
    assert widget.editor.toPlainText() == widget.preview_text == code
    assert widget.verilator_status.text() == "Verilator: PASSED"
    assert format_changes.count() == 0
    switch(widget, "zh")
    widget.refresh(project, DrcReport([DrcFinding("TEST", DrcSeverity.ERROR, "Error")]))
    assert widget.drc_banner.text().startswith("DRC NOT PASSED")
    assert not widget.save_as_button.isEnabled()


def test_rtl_viewer_language_preserves_source_and_selected_line(tmp_path):
    source = tmp_path / "design.sv"
    code = "module design;\n  logic pin;\nendmodule\n"
    source.write_text(code)
    dialog = RtlSourceViewerDialog(source, source_line=2)
    switch(dialog, "zh")
    assert dialog.windowTitle() == "RTL 源码查看器（只读） · design.sv"
    assert button_text(dialog, QDialogButtonBox.StandardButton.Close) == "关闭"
    switch(dialog, "en")
    assert dialog.windowTitle() == "RTL Source · design.sv"
    assert dialog.editor.toPlainText() == code
    assert dialog.editor.textCursor().blockNumber() == 1
    assert dialog.editor.isReadOnly()


def test_message_log_language_uses_canonical_severity_filter():
    project = Project()
    project.logs.extend([("12:10:00", "INFO", "Ready"), ("12:11:00", "ERROR", "Failed")])
    widget = MessageLogWidget()
    widget.refresh(project)
    switch(widget, "zh")
    assert widget.level_combo.currentText() == "全部"
    assert widget.level_combo.currentData() == "All"
    assert widget.table.rowCount() == 2
    assert widget.clear_button.text() == "清空"
    widget.level_combo.setCurrentText("ERROR")
    switch(widget, "en")
    assert widget.level_combo.itemText(0) == "All"
    assert widget.level_combo.currentText() == "ERROR"
    assert widget.table.rowCount() == 1
    assert widget.table.item(0, 2).text() == "Failed"


@pytest.mark.parametrize("standalone", [False, True], ids=["widget", "dialog"])
def test_schematic_language_keeps_zoom_options_and_legend_terms(standalone):
    widget = SchematicDialog() if standalone else SchematicPreviewWidget()
    preview = widget.preview if standalone else widget
    preview.drag_connect_check.setChecked(True)
    switch(widget, "zh")
    assert preview.title_label.text() == "PIN CONNECTION 预览"
    assert preview.fit_all_button.text() == "适应画布"
    assert preview.export_svg_button.text() == "导出 SVG..."
    assert preview.export_png_button.text() == "导出 PNG..."
    assert preview.close_button.text() == "关闭"
    assert preview.zoom_label.text() == f"缩放: {preview.canvas.zoom_percent}%"
    assert "点击 Pin 高亮 Net 与对端" in preview.legend_label.text()
    assert all(token in preview.legend_label.text() for token in ("Input", "Output", "Inout", "Tie-off", "Stale", "Bundle"))
    assert ("Esc 关闭" in preview.legend_label.text()) == standalone
    if standalone:
        assert widget.windowTitle() == "Schematic 预览"
    switch(widget, "en")
    assert preview.title_label.text() == "PIN CONNECTION PREVIEW"
    assert preview.zoom_label.text() == f"Zoom: {preview.canvas.zoom_percent}%"
    assert preview.drag_connect_check.isChecked()
