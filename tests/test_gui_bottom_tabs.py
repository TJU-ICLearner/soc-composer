"""Exercise the bottom workbench against the real acceptance project."""

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtGui import QColor, QTextFormat
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QDialog

from rtl_studio.checker.drc import DrcChecker, DrcFinding, DrcReport, DrcSeverity
from rtl_studio.core.models import ConnectionStatus, Waiver, WidthMapping
from rtl_studio.core.project import Project
from rtl_studio.generator.verilator import VerilatorResult
from rtl_studio.gui.dialogs.top_port_dialog import TopPortDialog
from rtl_studio.gui.dialogs.waiver_dialog import WaiveFindingDialog, WaiversManagerDialog
from rtl_studio.gui.widgets.connection_detail import ConnectionDetailWidget
from rtl_studio.gui.widgets.drc_panel import DrcPanelWidget
from rtl_studio.gui.widgets.message_log import MessageLogWidget
from rtl_studio.gui.widgets.top_port_manager import TopPortManagerWidget
from rtl_studio.gui.widgets.wrapper_preview import (
    CodeEditorWithLineNumbers, RtlSourceViewerDialog, VerilogSyntaxHighlighter, WrapperPreviewWidget,
)


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "acceptance_example"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def project():
    return Project.load(EXAMPLE / "acceptance_example.rtlis")


def test_connection_detail_and_edit_signals(app, project):
    widget = ConnectionDetailWidget()
    assert widget.subtitle.text() == "Click any signal row to inspect..."
    widget.inspect_endpoint(project, "u_apb.pclk")
    assert widget.net_width_label.text() == "1 bit"

    conn = next(conn for conn in project.connections.values() if conn.destination == "u_apb.pwdata")
    net = project.nets[conn.net_id]
    conn.status = ConnectionStatus.STALE
    conn.status_message = "Port changed"
    conn.width_mapping = WidthMapping.PART_SELECT
    conn.mapping_msb, conn.mapping_lsb = 3, 2
    widget.inspect_endpoint(project, conn.destination)
    assert widget.subtitle.text() == "Normal net · 1 sink(s) · 1 connection(s)"
    assert widget.net_width_label.text() == "32 bit [31:0]"
    assert widget.driver_label.text() == "TOP:pwdata"
    assert widget.net_type_label.text() == "NORMAL"
    assert widget.net_status_label.text() == "OK"
    assert widget.type_label.text().endswith("[STALE]")
    assert widget.type_label.toolTip() == "Port changed"
    assert widget.mapping_label.text() == "PART_SELECT [3:2]"
    assert widget.mapping_combo.count() == len(WidthMapping)

    rename = QSignalSpy(widget.rename_net_requested)
    mapping = QSignalSpy(widget.apply_mapping_requested)
    disconnect = QSignalSpy(widget.disconnect_requested)
    widget.net_name_edit.setText("renamed_net")
    widget.rename_button.click()
    widget.apply_button.click()
    widget.mapping_combo.setCurrentText("EXTEND_CUSTOM")
    widget.pad_edit.setText("2'b10")
    widget.apply_button.click()
    widget.disconnect_button.click()
    assert rename.at(0) == [net.net_id, "renamed_net"]
    assert mapping.at(0) == [conn.conn_id, "PART_SELECT", 3, 2, ""]
    assert mapping.at(1) == [conn.conn_id, "EXTEND_CUSTOM", None, None, "2'b10"]
    assert disconnect.at(0) == [conn.conn_id]

    conn.width_mapping = WidthMapping.EXTEND_CUSTOM
    conn.mapping_custom = "2'b10"
    widget.inspect_endpoint(project, conn.destination)
    assert widget.mapping_label.text() == "EXTEND_CUSTOM {2'b10, src}"


def test_connection_detail_inout_tie_off_and_unconnected(app, project):
    widget = ConnectionDetailWidget()
    widget.inspect_endpoint(project, "TOP:gpio")
    assert widget.subtitle.text() == "INOUT net · 2 member(s)"
    assert widget.net_type_label.text() == "INOUT (bidirectional)"
    assert widget.members_label.text() == "TOP:gpio, u_gpio.gpio"
    assert widget.disconnect_button.isEnabled()

    widget.inspect_endpoint(project, "u_fifo.din")
    assert widget.subtitle.text() == "No net connected to u_fifo.din · Tie-off 32'b0"
    assert widget.driver_label.text() == "-"
    assert not widget.disconnect_button.isEnabled()
    widget.inspect_endpoint(project, "u_fifo.full")
    assert widget.subtitle.text() == "No net connected to u_fifo.full"


def test_top_port_manager_refresh_preserves_selection_and_scroll(app, project):
    widget = TopPortManagerWidget()
    widget.resize(780, 240)
    widget.show()
    widget.refresh(project, select_port="sram_addr")
    app.processEvents()
    assert widget.table.rowCount() == 23
    assert widget.summary.text() == "23 ports · 14 input · 8 output · 1 inout"
    assert widget.selected_port() == "sram_addr"
    assert widget.table.item(1, 6).text() == "2"
    scroll = widget.table.verticalScrollBar()
    scroll.setValue(3)
    assert scroll.value() == 3
    widget.refresh(project)
    app.processEvents()
    assert widget.selected_port() == "sram_addr"
    assert scroll.value() == 3

    select = QSignalSpy(widget.port_selected)
    add = QSignalSpy(widget.add_port_requested)
    move = QSignalSpy(widget.move_port_requested)
    edit = QSignalSpy(widget.edit_port_requested)
    remove = QSignalSpy(widget.remove_port_requested)
    widget.add_button.click()
    widget.add_inout_button.click()
    widget.move_up_button.click()
    widget.move_down_button.click()
    widget.edit_button.click()
    widget.remove_button.click()
    widget.refresh(project, select_port="gpio")
    assert [add.at(0), add.at(1)] == [["INPUT"], ["INOUT"]]
    assert [move.at(0), move.at(1)] == [["sram_addr", -1], ["sram_addr", 1]]
    assert edit.at(0) == remove.at(0) == ["sram_addr"]
    assert select.at(0) == ["gpio"]
    assert not widget.move_down_button.isEnabled()


def test_top_port_dialog_validates_shared_namespace(app, project):
    dialog = TopPortDialog(project, default_direction="INOUT")
    dialog.show()
    for invalid in ("module", "TOP", "clk_in", "u_fifo"):
        dialog.name_edit.setText(invalid)
        dialog.accept()
        assert dialog.isVisible()
        assert dialog.error_label.isVisible()
    dialog.name_edit.setText("debug_port")
    dialog.width_spin.setValue(65536)
    dialog.data_type_combo.setEditText("wire")
    dialog.signed_check.setChecked(True)
    dialog.description_edit.setText("External debug bus")
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.port.port_name == "debug_port"
    assert dialog.port.direction == "INOUT"
    assert dialog.port.width == 65536
    assert dialog.port.data_type == "wire"
    assert dialog.port.signed
    assert dialog.port.description == "External debug bus"

    edit = TopPortDialog(project, port="sram_addr")
    edit.description_edit.setText("Updated without renaming")
    edit.accept()
    assert edit.result() == QDialog.DialogCode.Accepted
    assert edit.port.port_name == "sram_addr"
    assert edit.port.order == project.top_ports["sram_addr"].order


def test_drc_warning_filters_locate_and_view_source(app, project):
    panel = DrcPanelWidget()
    panel.resize(1100, 350)
    panel.show()
    report = DrcChecker.run(project)
    panel.refresh(project, report)
    app.processEvents()
    assert panel.summary.text() == "0 error(s) · 3 warning(s) · 0 info · 0 waived"
    assert panel.table.rowCount() == 3
    assert panel.table.item(0, 6).text() == "fifo.sv"
    assert int(panel.table.item(0, 7).text()) > 0

    warnings = panel.filter_buttons[DrcSeverity.WARNING]
    warnings.click()
    assert panel.table.rowCount() == 0
    warnings.click()
    assert panel.table.rowCount() == 3

    locate = QSignalSpy(panel.locate_requested)
    view = QSignalSpy(panel.view_source_requested)
    waive = QSignalSpy(panel.waive_finding_requested)
    run = QSignalSpy(panel.run_drc_requested)
    waivers = QSignalSpy(panel.manage_waivers_requested)
    position = panel.table.visualItemRect(panel.table.item(0, 0)).center()
    QTest.mouseClick(panel.table.viewport(), Qt.MouseButton.LeftButton, pos=position)
    assert locate.at(0) == [report.findings[0].endpoint]
    QTest.mouseDClick(panel.table.viewport(), Qt.MouseButton.LeftButton, pos=position)
    assert locate.count() == 2
    assert locate.at(1) == [report.findings[0].endpoint]
    panel.waive_button.click()
    assert waive.at(0) == [report.findings[0]]
    panel.run_button.click()
    panel.waivers_button.click()
    assert run.count() == waivers.count() == 1

    menu = panel._build_context_menu(position)
    action = next(action for action in menu.actions() if action.text() == "View RTL Source...")
    assert action.isEnabled()
    action.trigger()
    menu.deleteLater()
    finding = report.findings[0]
    assert view.count() == 1
    assert view.at(0) == [
        project.modules["fifo"].source_file, project.get_endpoint(finding.endpoint).source_line,
    ]


def test_drc_independent_filters_and_waived_severity(app, project):
    panel = DrcPanelWidget()
    report = DrcChecker.run(project)
    panel.refresh(project, DrcReport([
        *report.findings,
        DrcFinding("ERROR_RULE", DrcSeverity.ERROR, "An error"),
        DrcFinding("INFO_RULE", DrcSeverity.INFO, "Information"),
        replace(report.findings[0], severity=DrcSeverity.WAIVED, original_severity=DrcSeverity.WARNING),
    ]))
    assert panel.table.rowCount() == 6
    assert panel.table.item(5, 0).text() == "WARNING (WAIVED)"
    for severity, expected in (
        (DrcSeverity.WARNING, 3), (DrcSeverity.ERROR, 2),
        (DrcSeverity.INFO, 1), (DrcSeverity.WAIVED, 0),
    ):
        panel.filter_buttons[severity].click()
        assert panel.table.rowCount() == expected


@pytest.mark.parametrize(("radio", "pattern"), [
    ("port_radio", "FLOATING_OUTPUT|u_fifo|dout"),
    ("instance_radio", "FLOATING_OUTPUT|u_fifo|*"),
    ("rule_radio", "FLOATING_OUTPUT|*|*"),
])
def test_waive_finding_dialog_requires_reason_and_sets_scope(app, project, radio, pattern):
    finding = DrcChecker.run(project).findings[0]
    dialog = WaiveFindingDialog(finding)
    dialog.show()
    getattr(dialog, radio).setChecked(True)
    dialog.reason_edit.setText("  ")
    dialog.accept()
    assert dialog.isVisible()
    assert dialog.warning_label.isVisible()
    dialog.reason_edit.setText("  Unused in this integration  ")
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.waiver.waiver_id == pattern
    assert dialog.waiver.reason == "Unused in this integration"


def test_waivers_manager_removes_multiple_as_one_edit(app, project):
    finding = DrcFinding("GENERAL_RULE", DrcSeverity.ERROR, "Scope unavailable")
    dialog = WaiveFindingDialog(finding)
    assert not dialog.instance_radio.isEnabled()
    assert dialog.rule_radio.isChecked()

    ids = [project.add_waiver(Waiver(rule, reason="Documented")).waiver_id for rule in ("A", "B", "C")]
    manager = WaiversManagerDialog(project)
    selection = manager.table.selectionModel()
    flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
    for row in (0, 2):
        selection.select(manager.table.model().index(row, 0), flags)
    manager.remove_button.click()
    assert manager.table.rowCount() == 1
    assert list(project.waivers) == [ids[1]]
    manager.reject()
    assert manager.changed and manager.result() == QDialog.DialogCode.Accepted
    assert project.undo() == "Remove selected waivers"
    assert list(project.waivers) == ids


def test_wrapper_preview_languages_and_scroll(app, project):
    widget = WrapperPreviewWidget()
    widget.resize(1280, 330)
    widget.show()
    report = DrcChecker.run(project)
    widget.refresh(project, report)
    app.processEvents()
    assert "module acceptance_top (" in widget.preview_text
    assert "input wire [31:0] pwdata" in " ".join(widget.preview_text.split())
    assert widget.drc_banner.objectName() == "BannerWarn"
    assert isinstance(widget.highlighter, VerilogSyntaxHighlighter)
    assert widget.highlighter.document() is widget.editor.document()
    assert widget.editor.isReadOnly()
    assert widget.editor.gutter.width() > 0
    assert widget.editor.blockCount() > 100
    assert widget.editor.gutter.sizeHint().width() == widget.editor.line_number_width()

    scroll = widget.editor.verticalScrollBar()
    scroll.setValue(20)
    assert scroll.value() == 20
    widget.refresh(project, report)
    assert scroll.value() == 20

    changed = QSignalSpy(widget.language_changed)
    top_module = QSignalSpy(widget.top_module_changed)
    widget.output_combo.setCurrentIndex(1)
    widget.top_module_edit.setText("custom_top")
    assert changed.at(0) == ["sv"]
    assert top_module.at(0) == ["custom_top"]
    assert "input logic [31:0] pwdata" in " ".join(widget.preview_text.split())
    assert "module custom_top (" in widget.preview_text
    project.settings.wrapper_language = "systemverilog"
    widget.refresh(project, DrcReport())
    assert widget.language == "sv"
    assert widget.drc_banner.objectName() == "BannerOk"


def test_wrapper_save_gating_diff_copy_and_verilator_status(app, project, tmp_path):
    widget = WrapperPreviewWidget()
    report = DrcReport([DrcFinding("BLOCKING", DrcSeverity.ERROR, "One error")])
    widget.refresh(project, report)
    assert widget.drc_banner.objectName() == "BannerError"
    assert not widget.save_as_button.isEnabled()
    assert not widget.save_output_button.isEnabled()
    assert widget.copy_button.isEnabled()
    assert widget.verilator_button.isEnabled()
    widget.copy_button.click()
    assert app.clipboard().text() == widget.preview_text

    force = QSignalSpy(widget.force_toggled)
    save = QSignalSpy(widget.save_requested)
    verilator = QSignalSpy(widget.verilator_requested)
    schematic = QSignalSpy(widget.schematic_requested)
    refresh = QSignalSpy(widget.refresh_requested)
    widget.force_check.click()
    assert force.at(0) == [True]
    for button in (
        widget.save_as_button, widget.save_output_button, widget.verilator_button,
        widget.schematic_button, widget.refresh_button,
    ):
        button.click()
    assert [save.at(0), save.at(1)] == [[True], [False]]
    assert verilator.count() == schematic.count() == refresh.count() == 1

    saved = tmp_path / "alternate.v"
    saved.write_text("module old_wrapper ();\nendmodule\n", encoding="utf-8")
    widget.set_saved_path(saved)
    widget.diff_button.click()
    diff = widget.editor.toPlainText()
    assert diff.startswith("--- alternate.v\n+++ alternate.v (preview)\n@@")
    assert "-module old_wrapper ();" in diff
    assert "+module acceptance_top (" in diff
    assert saved.read_text(encoding="utf-8").startswith("module old_wrapper")
    widget.highlighter.rehighlight()
    removed = next(
        widget.editor.document().findBlockByNumber(i)
        for i, line in enumerate(diff.splitlines()) if line.startswith("-module")
    )
    added = next(
        widget.editor.document().findBlockByNumber(i)
        for i, line in enumerate(diff.splitlines()) if line.startswith("+module")
    )
    assert removed.layout().formats()[0].format.foreground() != added.layout().formats()[0].format.foreground()
    widget.diff_button.click()
    assert widget.editor.toPlainText() == widget.preview_text

    assert widget.verilator_status.text() == "Verilator: not run"
    for available, passed, label in (
        (False, False, "not installed"), (True, False, "FAILED"), (True, True, "PASSED"),
    ):
        widget.set_verilator_result(VerilatorResult(available, passed))
        assert widget.verilator_status.text() == f"Verilator: {label}"


def test_verilog_highlighting_multiline_comments_and_dark_light_colors(app):
    editor = CodeEditorWithLineNumbers()
    highlighter = VerilogSyntaxHighlighter(editor.document())
    editor.setPlainText(
        "module top_m(input logic [31:0] x); /* logic\n"
        " assign */ cell u_cell(.pin(32'hFF)); // wire\n"
        "assign x = 2'b1x;\nendmodule"
    )
    light = SimpleNamespace(is_dark=False)
    dark = SimpleNamespace(is_dark=True)

    def formats(line):
        block = editor.document().findBlockByNumber(line)
        return {
            block.text()[span.start:span.start + span.length]: span.format.foreground().color()
            for span in block.layout().formats()
        }

    highlighter.apply_theme(light)
    first_line = formats(0)
    assert {"module", "input", "logic", "[31:0]", "/* logic"} <= first_line.keys()
    assert {" assign */", ".pin", "32'hFF", "// wire"} <= formats(1).keys()
    assert "2'b1x" in formats(2)
    highlighter.apply_theme(dark)
    editor.apply_theme(dark)
    assert first_line["module"] != formats(0)["module"]
    assert editor.extraSelections()[0].format.boolProperty(QTextFormat.Property.FullWidthSelection)


def test_rtl_source_viewer_is_read_only_and_jumps_to_line(app):
    source = EXAMPLE / "rtl" / "fifo.sv"
    original = source.read_bytes()
    dialog = RtlSourceViewerDialog(source, source_line=13)
    dialog.show()
    app.processEvents()
    assert dialog.editor.toPlainText() == original.decode()
    assert dialog.editor.isReadOnly()
    assert dialog.editor.textCursor().blockNumber() == 12
    assert dialog.highlighter.document() is dialog.editor.document()
    dialog.editor.scroll_to_line(10_000)
    assert dialog.editor.textCursor().blockNumber() == dialog.editor.blockCount() - 1
    assert source.read_bytes() == original


def test_message_log_colors_filters_and_2000_entry_limit(app):
    project = Project()
    widget = MessageLogWidget()
    timestamp = datetime(2025, 1, 1, 10, 23, 45)
    project.logs.extend([
        (timestamp, "INFO", "Started"),
        {"timestamp": timestamp, "level": "WARNING", "message": "Check required"},
        SimpleNamespace(timestamp=timestamp, level="ERROR", message="Failed"),
    ])
    widget.refresh(project)
    assert widget.table.rowCount() == 3
    assert widget.table.item(0, 0).text() == "10:23:45"
    assert [widget.table.item(row, 1).text() for row in range(3)] == ["INFO", "WARNING", "ERROR"]
    assert len({widget.table.item(row, 1).foreground().color().name() for row in range(3)}) == 3
    widget.apply_theme(SimpleNamespace(accent="#123abc"))
    assert widget.table.item(0, 1).foreground().color() == QColor("#123abc")

    widget.level_combo.setCurrentText("WARNING")
    assert widget.table.rowCount() == 1
    assert widget.table.item(0, 2).text() == "Check required"
    widget.level_combo.setCurrentText("All")
    project.logs = [(timestamp, "INFO", f"Entry {i}") for i in range(2005)]
    widget.refresh(project)
    assert widget.table.rowCount() == 2000
    assert widget.table.item(0, 2).text() == "Entry 5"
    assert widget.table.item(1999, 2).text() == "Entry 2004"
    widget.clear_button.click()
    assert widget.table.rowCount() == 0 and not project.logs
