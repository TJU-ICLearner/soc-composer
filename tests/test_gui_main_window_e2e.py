"""Exercise the Qt workbench without entering native dialogs or nested menu loops."""

import subprocess
import sys

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMessageBox

from rtl_studio.core.models import TopPort, WidthMapping
from rtl_studio.core.project import Project
from rtl_studio.gui import theme
from rtl_studio.gui.dialogs.waiver_dialog import WaiveFindingDialog
from rtl_studio.gui.dialogs.width_mapping_dialog import WidthMappingDialog
from rtl_studio.gui.main_window import MainWindow
from rtl_studio.gui.widgets.wrapper_preview import RtlSourceViewerDialog


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, monkeypatch, isolated_theme_settings):
    window = MainWindow(theme_mode="dark")
    monkeypatch.setattr(window, "_error", lambda title, error: pytest.fail(f"{title}: {error}"))
    yield window
    window.project.dirty = False
    window.close()
    window.deleteLater()
    app.processEvents()


@pytest.fixture
def example(window):
    assert window.open_example(show_errors=False)
    return window


@pytest.fixture
def design(window, tmp_path):
    rtl = tmp_path / "cell.sv"
    rtl.write_text(
        "module cell_unit(input wire [7:0] byte_in, input wire [3:0] nibble_in, "
        "output wire [7:0] byte_out, output wire [3:0] nibble_out, inout wire bus); "
        "assign byte_out = byte_in; assign nibble_out = nibble_in; endmodule\n",
        encoding="utf-8",
    )
    assert window.import_rtl_files([rtl])
    for name in ("a", "b", "c"):
        assert window.add_instance("cell_unit", name=name)
    return window


def driver(window, ref):
    return next((conn for conn in window.project.connections.values() if conn.destination == ref), None)


def trigger_context(panel, ref, text):
    menu = panel._context_menu(panel._items[ref])
    action = next(action for action in menu.actions() if action.text() == text)
    assert action.isEnabled()
    action.trigger()
    menu.deleteLater()


def test_acceptance_workbench_zones_and_status(example, app):
    example.set_workspace_mode("expert")
    example.show()
    app.processEvents()
    assert (example.width(), example.height()) == (1580, 980)
    assert example.main_splitter.orientation() == Qt.Orientation.Horizontal
    assert example.right_splitter.orientation() == example.top_splitter.orientation() == Qt.Orientation.Vertical
    assert [example.main_splitter.widget(i) for i in range(3)] == [
        example.project_explorer, example.output_panel, example.right_splitter,
    ]
    assert [example.right_splitter.widget(i) for i in range(2)] == [example.input_panel, example.inout_panel]
    assert example.top_splitter.widget(0) is example.main_splitter
    assert example.top_splitter.widget(1) is example.bottom_tabs
    assert [example.bottom_tabs.tabText(i) for i in range(5)] == [
        "Connection Detail", "Top Port Manager", "DRC", "Wrapper Preview", "Message Log",
    ]
    assert example.stats_badge.text() == "6 mod · 7 inst · 35 conn · 23 top"
    assert example.drc_badge.text() == "DRC: 3 WARN"
    assert example.message_log.table.rowCount() == len(example.project.logs)
    assert any("Opened acceptance_example.rtlis" in message for _, _, message in example.project.logs)
    assert "Slang (" in example.tool_status.text()


def test_status_messages_use_one_label(example, app):
    example.show()
    app.processEvents()
    example.set_status("Checking connections")
    assert example.statusBar().currentMessage() == ""
    assert example._status_label.isVisible()
    assert example._status_label.text() == "Checking connections"

    example._status_timer.setInterval(0)
    report = example.run_drc()
    assert example.statusBar().currentMessage() == ""
    assert example._status_label.text() == (
        f"DRC found {report.error_count} error(s), {report.warning_count} warning(s), {report.waived_count} waived"
    )
    app.processEvents()
    assert example._status_label.text() == "DRC: 3 WARN"
    assert example.statusBar().currentMessage() == ""


def test_status_columns_fit_default_window(example, app):
    example.set_workspace_mode("expert")
    example.resize(1580, 980)
    example.show()
    app.processEvents()
    assert (example.width(), example.height()) == (1580, 980)
    for mode, panel in example.signal_panels.items():
        tree = panel.tree
        header = tree.header()
        status = panel._columns.index("Status")
        left = header.sectionViewportPosition(status)
        assert not header.isSectionHidden(status), mode
        assert 0 <= left < left + header.sectionSize(status) <= tree.viewport().width(), mode
        assert tree.horizontalScrollBar().maximum() == 0, mode


def test_theme_toggle_propagates(example, app):
    example.show()
    example.activateWindow()
    app.processEvents()
    for mode in ("light", "dark"):
        QTest.keySequence(example, QKeySequence("Ctrl+Shift+T"))
        expected = theme.get_palette(mode)
        assert example.theme_mode == mode
        assert theme.load_saved_theme() == mode
        assert example.theme_button.text() == f"Theme: {mode.title()}"
        assert example.palette_tokens is example.project_explorer._palette is expected
        assert all(panel._theme is expected for panel in example.signal_panels.values())
        assert app.styleSheet() == theme.build_stylesheet(expected)
        assert expected.status_warning in example.drc_badge.styleSheet()


def test_click_connect_replace_undo_and_escape(design, app, monkeypatch):
    design.show()
    design.activateWindow()
    app.processEvents()
    assert design.click_connect_button.text() == "Click Connect: OFF"
    design.output_panel.endpoint_clicked.emit("a.byte_out")
    design.input_panel.endpoint_clicked.emit("b.byte_in")
    assert design.connection_detail.endpoint_label.text() == "b.byte_in"
    assert not design.project.connections

    design.click_connect_button.click()
    assert design.click_connect_button.text() == "Click Connect: ON"
    assert design.palette_tokens.status_connected in design.click_connect_button.styleSheet()
    design.output_panel.endpoint_clicked.emit("a.byte_out")
    design.input_panel.endpoint_clicked.emit("b.byte_in")
    design.input_panel.endpoint_clicked.emit("c.byte_in")
    original = driver(design, "b.byte_in").conn_id
    assert driver(design, "c.byte_in").source == design.active_source == "a.byte_out"
    assert design.undo_button.text() == "Undo: Connect endpoints"
    assert not design.redo_button.isEnabled()

    choices = iter((QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes))

    def answer(dialog):
        assert dialog.standardButton(dialog.defaultButton()) == QMessageBox.StandardButton.No
        assert "Replace that driver" in dialog.text()
        return next(choices)

    monkeypatch.setattr(design, "_exec_dialog", answer)
    design.output_panel.endpoint_clicked.emit("c.byte_out")
    design.input_panel.endpoint_clicked.emit("b.byte_in")
    assert driver(design, "b.byte_in").conn_id == original
    design.input_panel.endpoint_clicked.emit("b.byte_in")
    assert driver(design, "b.byte_in").source == "c.byte_out"
    design.undo_button.click()
    assert driver(design, "b.byte_in").conn_id == original
    assert design.redo_button.text() == "Redo: Connect endpoints"
    design.redo_button.click()
    assert driver(design, "b.byte_in").source == "c.byte_out"

    design.input_panel.search_edit.setFocus()
    QTest.keyClick(design.input_panel.search_edit, Qt.Key.Key_Escape)
    assert design.active_source == "c.byte_out"
    design.output_panel.tree.setFocus()
    QTest.keyClick(design.output_panel.tree, Qt.Key.Key_Escape)
    assert design.active_source is None
    assert design.statusBar().currentMessage() == ""
    assert design._status_label.text() == "Selection cleared"
    design.output_panel.endpoint_clicked.emit("a.byte_out")
    design.inout_panel.endpoint_clicked.emit("a.bus")
    design.click_connect_button.click()
    assert design.active_source is design.active_inout is None
    assert all("OFF" in panel.hint_label.text() for panel in design.signal_panels.values())


def test_mapping_tie_off_and_top_port_workflows(design, monkeypatch):
    received = iter((("Width Mismatch", "EXTEND_CUSTOM"), ("Connect with Width Mapping", "PART_SELECT")))

    def select_mapping(dialog):
        assert isinstance(dialog, WidthMappingDialog)
        title, choice = next(received)
        assert dialog.windowTitle().startswith(title)
        dialog.mapping_combo.setCurrentText(choice)
        if choice == "EXTEND_CUSTOM":
            dialog.pad_edit.setText("4'b1010")
        else:
            dialog.msb_spin.setValue(5)
            dialog.lsb_spin.setValue(2)
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(design, "_show_dialog", select_mapping)
    design.set_click_connect(True)
    design.output_panel.endpoint_clicked.emit("a.nibble_out")
    design.input_panel.endpoint_clicked.emit("b.byte_in")
    added = driver(design, "b.byte_in")
    assert (added.width_mapping, added.mapping_custom) == (WidthMapping.EXTEND_CUSTOM, "4'b1010")

    design.output_panel.endpoint_clicked.emit("a.byte_out")
    trigger_context(design.input_panel, "b.nibble_in", "Connect with Width Mapping")
    part = driver(design, "b.nibble_in")
    assert (part.width_mapping, part.mapping_msb, part.mapping_lsb) == (WidthMapping.PART_SELECT, 5, 2)
    design.input_panel.view_details_requested.emit("b.nibble_in")
    design.connection_detail.net_name_edit.setText("byte_lane")
    design.connection_detail.rename_button.click()
    assert design.project.nets[part.net_id].net_name == "byte_lane"
    assert design.undo_button.text() == "Undo: Rename net"

    def enter_tie_off(dialog):
        assert dialog.windowTitle() == "Set Tie-off for c.nibble_in"
        dialog.findChild(QLineEdit).setText("4'b0011")
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(design, "_show_dialog", enter_tie_off)
    trigger_context(design.input_panel, "c.nibble_in", "Set Tie-off")
    assert design.project.tie_offs["c.nibble_in"] == "4'b0011"
    trigger_context(design.input_panel, "c.nibble_in", "Clear Tie-off")
    assert "c.nibble_in" not in design.project.tie_offs

    assert design.output_panel.locate_endpoint("a.byte_out")
    design.output_panel.action_button.click()
    name = design.top_port_manager.selected_port()
    assert driver(design, f"TOP:{name}").source == "a.byte_out"
    connections = set(design.project.connections)
    design.output_panel.action_button.click()
    assert set(design.project.connections) == connections
    assert list(design.project.top_ports) == [name]
    assert design.bottom_tabs.currentWidget() is design.top_port_manager

    monkeypatch.setattr(design, "_exec_dialog", lambda _: QMessageBox.StandardButton.Yes)
    assert design.input_panel.locate_endpoint("b.byte_in")
    design.input_panel.action_button.click()
    top_input = design.top_port_manager.selected_port()
    assert driver(design, "b.byte_in").source == f"TOP:{top_input}"
    assert design.undo_button.text() == "Undo: Connect input from top port"
    design.undo()
    assert top_input not in design.project.top_ports
    assert driver(design, "b.byte_in").conn_id == added.conn_id
    design.redo()
    assert driver(design, "b.byte_in").source == f"TOP:{top_input}"


def test_inout_connection_and_top_port_manager(design, monkeypatch):
    port = design.add_top_port(port=TopPort("board_bus", "INOUT", 1))
    assert design.top_port_manager.selected_port() == port.port_name
    design.set_click_connect(True)
    design.inout_panel.endpoint_clicked.emit("a.bus")
    design.inout_panel.endpoint_clicked.emit("b.bus")
    assert design.active_inout is None
    assert driver(design, "b.bus").source == "a.bus"

    def confirm(dialog):
        assert "belongs to an inout net" in dialog.text()
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(design, "_exec_dialog", confirm)
    design.inout_panel.endpoint_clicked.emit("TOP:board_bus")
    design.inout_panel.endpoint_clicked.emit("a.bus")
    net = next(iter(design.project.nets.values()))
    assert set(net.inout_members) == {"a.bus", "b.bus", "TOP:board_bus"}
    design.edit_top_port("board_bus", port=TopPort("connector", "INOUT", 1))
    assert "TOP:connector" in next(iter(design.project.nets.values())).inout_members
    design.add_top_port(port=TopPort("spare", "INOUT", 1, order=1))
    design.top_port_manager.move_up_button.click()
    assert list(design.project.top_ports) == ["spare", "connector"]
    assert design.remove_top_port("connector", confirmed=True)
    assert not any("TOP:connector" in (conn.source, conn.destination) for conn in design.project.connections.values())


def test_drc_navigation_waiver_preview_and_real_verilator(example, tmp_path, monkeypatch):
    example.drc_panel.run_button.click()
    assert example.bottom_tabs.currentWidget() is example.drc_panel
    finding = example.drc_report.findings[0]
    example.drc_panel.table.cellClicked.emit(0, 0)
    assert example.connection_detail.endpoint_label.text() == finding.endpoint
    assert example.output_panel._items[finding.endpoint].isSelected()

    def handle_dialog(dialog):
        if isinstance(dialog, RtlSourceViewerDialog):
            assert dialog.editor.isReadOnly()
            assert dialog.editor.textCursor().blockNumber() + 1 == example.project.get_endpoint(finding.endpoint).source_line
            return QDialog.DialogCode.Rejected
        assert isinstance(dialog, WaiveFindingDialog)
        dialog.reason_edit.setText("Intentionally floating in the example")
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(example, "_show_dialog", handle_dialog)
    table = example.drc_panel.table
    menu = example.drc_panel._build_context_menu(table.visualItemRect(table.item(0, 0)).center())
    next(action for action in menu.actions() if action.text() == "View RTL Source...").trigger()
    menu.deleteLater()
    example.drc_panel.waive_button.click()
    assert (example.drc_report.warning_count, example.drc_report.waived_count) == (2, 1)
    assert example.drc_badge.text() == "DRC: 2 WARN"

    preview = example.wrapper_preview
    for index, suffix, language in ((0, ".v", "Verilog-2001"), (1, ".sv", "SystemVerilog")):
        preview.output_combo.setCurrentIndex(index)
        assert language in preview.editor.toPlainText()
        saved = example.save_preview(path=tmp_path / "wrapper")
        assert saved.suffix == suffix
        assert preview._saved_path == saved
    original_top = example.project.settings.top_module_name
    preview.top_module_edit.setText("renamed_wrapper")
    assert example.project.settings.top_module_name == "renamed_wrapper"
    preview.diff_button.click()
    diff = preview.editor.toPlainText()
    assert diff.startswith("--- wrapper.sv\n")
    assert f"-module {original_top} (" in diff
    assert "+module renamed_wrapper (" in diff
    preview.diff_button.click()
    result = example.run_verilator_check()
    assert result.passed, result.stderr
    assert result.version.startswith("Verilator ")
    assert preview.verilator_status.text() == "Verilator: PASSED"
    assert "Verilator: PASSED" in example.tool_status.text()


def test_generation_blocked_preview_and_force_save(design, tmp_path, monkeypatch):
    choices = iter(("Open Preview", "Force Generate & Save..."))

    def choose(dialog):
        assert dialog.text() == "DRC Errors Block Generation"
        choice = next(choices)
        button = next(button for button in dialog.buttons() if button.text() == choice)
        button.click()
        return dialog.result()

    monkeypatch.setattr(design, "_exec_dialog", choose)
    target = tmp_path / "forced.v"
    monkeypatch.setattr(design, "_choose_wrapper_path", lambda _: target)
    assert design.generate_wrapper(path=target) is None
    assert design.bottom_tabs.currentWidget() is design.wrapper_preview
    assert design.drc_report.error_count > 0
    assert not target.exists()
    assert not design.wrapper_preview.save_output_button.isEnabled()
    assert design.generate_wrapper() == target
    assert "FORCE GENERATED WRAPPER" in target.read_text(encoding="utf-8")
    assert design.wrapper_preview._saved_path == target


def test_explorer_removal_and_unsaved_changes_guard(design, tmp_path, monkeypatch):
    rtl = design.project.ordered_rtl_files()[0]
    assert design.locate_instance("a")
    assert design.output_panel._items["a.byte_out"].isSelected()
    assert design.rename_instance("a", "renamed").instance_name == "renamed"
    assert design.remove_instance("renamed", confirmed=False) is None
    assert design.remove_instance("renamed", confirmed=True)
    assert not design.remove_rtl_file(rtl, confirmed=False)
    assert design.project.modules
    assert design.remove_rtl_file(rtl, confirmed=True)
    assert not design.project.modules
    assert not design.add_instance_action.isEnabled()
    assert not design.project.ordered_rtl_files()
    assert tmp_path.joinpath("cell.sv").is_file()

    old_project = design.project
    buttons = QMessageBox.StandardButton
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: buttons.Cancel)
    design.new_project()
    assert design.project is old_project
    assert not design.open_example()
    assert not design.close()
    target = tmp_path / "saved.rtlis"
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: buttons.Save)
    monkeypatch.setattr(design, "save_project_as", lambda: design.save_project(target))
    design.new_project()
    assert design.project is not old_project
    assert Project.load(target).instances.keys() == old_project.instances.keys()


def test_source_change_review_checks_hash_and_requires_confirmation(design, monkeypatch):
    path = design.project.ordered_rtl_files()[0]
    mtime, digest = design.project.source_fingerprints[path]
    design.project.source_fingerprints[path] = (mtime - 1, digest)
    assert not design.check_source_changes()

    outdated = (mtime, "0" * len(digest))
    design.project.source_fingerprints[path] = outdated
    choices = iter((False, True))

    def confirm(title, message):
        assert title == "Apply RTL Source Changes"
        assert "cell.sv" in message
        return next(choices)

    monkeypatch.setattr(design, "_confirm", confirm)
    assert not design.check_source_changes()
    assert design.project.source_fingerprints[path] == outdated
    assert design.check_source_changes()
    assert design.project.source_fingerprints[path] == (mtime, digest)
    assert set(design.project.instances) == {"a", "b", "c"}


def test_gui_state_project_roundtrip(example, app, tmp_path):
    example.set_workspace_mode("expert")
    example.show()
    app.processEvents()
    example.main_splitter.setSizes([300, 430, 540])
    example.right_splitter.setSizes([240, 350])
    example.top_splitter.setSizes([480, 330])
    example.bottom_tabs.setCurrentWidget(example.wrapper_preview)
    example.wrapper_preview.output_combo.setCurrentIndex(1)
    example.wrapper_preview.force_check.setChecked(True)
    example.output_panel.filter_combo.setCurrentText("STALE")
    example.output_panel.group_combo.setCurrentText("No Grouping")
    example.output_panel.tree.header().sectionClicked.emit(3)
    example.input_panel.filter_combo.setCurrentIndex(1)
    example.input_panel.tree.header().sectionClicked.emit(2)
    example.inout_panel.tree.header().sectionClicked.emit(4)
    app.processEvents()
    state = example.capture_gui_state()
    target = tmp_path / "saved.rtlis"
    assert example.save_project(target)
    loaded = Project.load(target)
    assert loaded.settings.gui_state == state

    reopened = MainWindow(theme_mode="dark")
    try:
        reopened.set_workspace_mode("expert")
        reopened.show()
        app.processEvents()
        assert reopened.open_project(target, show_errors=False)
        app.processEvents()
        restored = reopened.capture_gui_state()
        assert restored["bottom_tab"] == example.bottom_tabs.indexOf(example.wrapper_preview)
        assert restored["preview_force"] is True
        assert restored["preview_language"] == "sv"
        assert restored["signal_panels"] == state["signal_panels"] | {
            "output": state["signal_panels"]["output"] | {"filter": "All"},
        }
        # The virtual screen can be smaller than the saved window. Compare pane
        # sizes at the original geometry, where Qt need not clamp the layout.
        reopened.resize(example.size())
        app.processEvents()
        reopened.restore_gui_state({key: value for key, value in loaded.settings.gui_state.items() if key != "geometry"})
        app.processEvents()
        assert reopened.capture_gui_state()["splitters"] == state["splitters"]
    finally:
        reopened.project.dirty = False
        reopened.close()
        reopened.deleteLater()


def test_cli_gui_help():
    result = subprocess.run(
        [sys.executable, "-m", "rtl_studio.cli.main", "gui", "--help"],
        capture_output=True, text=True, check=True,
    )
    assert "rtl-studio gui" in result.stdout
    assert "[project]" in result.stdout
    assert "--example" in result.stdout
    assert not result.stderr
