import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox

from rtl_studio.core.models import WidthMapping
from rtl_studio.core.project import Project
from rtl_studio.core.smart_wiring import plan_exact_name_match
from rtl_studio.gui import theme
from rtl_studio.gui.dialogs.smart_wiring_dialog import SmartWiringDialog
from rtl_studio.gui.dialogs.width_mapping_dialog import WidthMappingDialog
from rtl_studio.gui.main_window import MainWindow
from rtl_studio.gui.schematic.dialog import SchematicDialog
from rtl_studio.parser.slang_parser import parse_files


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/acceptance_example/acceptance_example.rtlis"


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
def unwired_path(tmp_path):
    rtl = tmp_path / "wiring_cells.sv"
    rtl.write_text(
        "module source_cell(output wire [7:0] payload, output wire [3:0] nibble, inout wire bus);\n"
        "assign payload = 8'h12; assign nibble = 4'h3; endmodule\n"
        "module receiver_cell(input wire clk, input wire rst_n, input wire [7:0] payload, inout wire bus);\n"
        "endmodule\n",
        encoding="utf-8",
    )
    project = Project("Unwired")
    project.settings.rtl_files = [str(rtl)]
    project.modules = parse_files([rtl]).modules
    project.add_instance("source_cell", "u_source")
    for name in ("u_receiver_a", "u_receiver_b"):
        project.add_instance("receiver_cell", name)
    project.add_top_port("clk", "INPUT")
    project.add_top_port("rst_n", "INPUT")
    return project.save(tmp_path / "unwired.rtlis")


def unwired_acceptance(path):
    project = Project.load(EXAMPLE)
    for collection in (project.top_ports, project.nets, project.connections, project.tie_offs):
        collection.clear()
    return project.save(path)


def wiring(project):
    return {
        (conn.source, conn.destination, project.nets[conn.net_id].net_name, conn.width_mapping,
         conn.mapping_msb, conn.mapping_lsb, conn.mapping_custom)
        for conn in project.connections.values()
    }


def panel_status(panel, endpoint):
    return panel._items[endpoint].text(panel._columns.index("Status"))


def cli(*args, cwd, expected=0):
    result = subprocess.run(
        [sys.executable, "-m", "rtl_studio.cli.main", *map(str, args)],
        capture_output=True, text=True, cwd=cwd, timeout=30,
    )
    assert result.returncode == expected, (result.stdout, result.stderr)
    return result.stdout


def test_acceptance_schematic_workbench_and_exports(window, app, tmp_path, monkeypatch):
    assert window.open_project(EXAMPLE, show_errors=False)
    window.show()
    window.activateWindow()
    app.processEvents()
    QTest.keySequence(window, QKeySequence("Ctrl+Shift+P"))
    dialog = window._schematic_dialog
    assert isinstance(dialog, SchematicDialog) and dialog.isVisible() and not dialog.isModal()
    canvas = dialog.canvas
    assert (len(canvas.block_items), len(canvas.pin_items), len(canvas.wire_items)) == (10, 66, 35)

    dialog.preview.bundle_buses_check.click()
    assert (len(canvas.block_items), len(canvas.pin_items), len(canvas.wire_items)) == (10, 66, 23)
    window.toggle_theme()
    assert theme.load_saved_theme() == "light"
    assert canvas._palette is window.palette_tokens is theme.get_palette("light")
    assert canvas.scene().backgroundBrush().color() == QColor(window.palette_tokens.bg_window)
    assert len(canvas.wire_items) == 23

    paths = iter((tmp_path / "schematic.svg", tmp_path / "schematic.png"))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(next(paths)), ""))
    dialog.preview.export_svg_button.click()
    dialog.preview.export_png_button.click()
    svg = ET.parse(tmp_path / "schematic.svg").getroot()
    assert svg.tag == "{http://www.w3.org/2000/svg}svg" and len(svg) > 0
    png = tmp_path / "schematic.png"
    assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    image = QImage(str(png))
    assert not image.isNull() and image.width() > 0 and image.height() > 0

    dialog.preview.close_button.click()
    assert not dialog.isVisible()
    window.wrapper_preview.schematic_button.click()
    assert dialog is window._schematic_dialog and dialog.isVisible()
    window.close()
    assert not dialog.isVisible()


def test_drag_to_connect_refresh_and_undo(window, unwired_path):
    assert window.open_project(unwired_path, show_errors=False)
    window.schematic_button.click()
    dialog = window._schematic_dialog
    source, target = "u_source.payload", "u_receiver_a.payload"
    assert len(dialog.canvas.wire_items) == 0
    dialog.canvas.select_endpoint(target)
    assert window.bottom_tabs.currentWidget() is window.connection_detail
    assert window.connection_detail.endpoint_label.text() == target
    assert panel_status(window.input_panel, target) == "UNCONNECTED"
    graph_before = dialog.canvas.graph

    dialog.preview.drag_connect_check.click()
    dialog.canvas.trigger_pin_drag_connect(source, target)
    connection, = window.project.connections.values()
    assert (connection.source, connection.destination) == (source, target)
    assert window.stats_badge.text() == "2 mod · 3 inst · 1 conn · 2 top"
    assert panel_status(window.input_panel, target) == "CONNECTED"
    assert window.connection_detail.driver_label.text() == source
    assert dialog.canvas.graph is not graph_before and len(dialog.canvas.wire_items) == 1
    assert "CONNECTED" in dialog.preview.detail_label.text()

    window.undo_button.click()
    assert not window.project.connections and not window.project.nets
    assert "0 conn" in window.stats_badge.text()
    assert panel_status(window.input_panel, target) == "UNCONNECTED"
    assert window.connection_detail.driver_label.text() == "-"
    assert not dialog.canvas.wire_items and dialog.canvas.selected_endpoint == target


def test_schematic_drag_uses_replace_mapping_and_inout_workflow(window, unwired_path, monkeypatch):
    assert window.open_project(unwired_path, show_errors=False)
    dialog = window.open_schematic_preview()
    dialog.preview.drag_connect_check.setChecked(True)
    target = "u_receiver_a.payload"
    dialog.canvas.trigger_pin_drag_connect("u_source.payload", target)
    original, = window.project.connections.values()
    confirmations = iter((QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes))

    def respond(box):
        assert "Replace that driver" in box.text()
        return next(confirmations)

    def choose_mapping(mapping):
        assert isinstance(mapping, WidthMappingDialog) and mapping.windowTitle().startswith("Width Mismatch")
        mapping.mapping_combo.setCurrentText("EXTEND_ZERO")
        mapping.accept()
        return mapping.result()

    monkeypatch.setattr(window, "_exec_dialog", respond)
    monkeypatch.setattr(window, "_show_dialog", choose_mapping)
    dialog.canvas.trigger_pin_drag_connect("u_source.nibble", target)
    assert list(window.project.connections) == [original.conn_id]
    dialog.canvas.trigger_pin_drag_connect("u_source.nibble", target)
    replaced, = window.project.connections.values()
    assert replaced.source == "u_source.nibble" and replaced.width_mapping == WidthMapping.EXTEND_ZERO
    window.undo()
    assert list(window.project.connections) == [original.conn_id]

    dialog.canvas.trigger_pin_drag_connect("u_source.bus", "u_receiver_a.bus")
    assert panel_status(window.inout_panel, "u_receiver_a.bus") == "CONNECTED"
    assert set(dialog.canvas.graph.net_peers("u_source.bus")) >= {"u_receiver_a.bus"}
    window.undo()
    assert panel_status(window.inout_panel, "u_receiver_a.bus") == "UNCONNECTED"
    assert len(dialog.canvas.wire_items) == 1


def test_smart_batch_preview_apply_and_undo(window, app, unwired_path, monkeypatch):
    assert window.open_project(unwired_path, show_errors=False)
    pre_errors = window.drc_report.error_count
    window.show()
    window.activateWindow()
    app.processEvents()

    def interact(dialog):
        assert isinstance(dialog, SmartWiringDialog) and dialog._palette is window.palette_tokens
        dialog.mode_combo.setCurrentText("Clock / Reset Broadcast")
        dialog.preview_button.click()
        assert dialog.table.rowCount() == 4
        dialog.mode_combo.setCurrentText("Exact Name Match")
        dialog.preview_button.click()
        assert dialog.table.rowCount() == 6 and dialog.status.text() == "6 ready, 0 skipped"
        assert not window.project.connections
        dialog.apply_button.click()
        assert dialog.result() == QDialog.DialogCode.Accepted
        return dialog.result()

    monkeypatch.setattr(window, "_exec_dialog", interact)
    QTest.keySequence(window, QKeySequence("Ctrl+Shift+W"))
    assert {(conn.source, conn.destination) for conn in window.project.connections.values()} == {
        (source, f"{owner}.{pin}")
        for owner in ("u_receiver_a", "u_receiver_b")
        for source, pin in (("TOP:clk", "clk"), ("TOP:rst_n", "rst_n"), ("u_source.payload", "payload"))
    }
    assert window.drc_report.error_count == pre_errors - 6
    assert window.drc_panel.summary.text().startswith(f"{window.drc_report.error_count} error(s)")
    assert panel_status(window.input_panel, "u_receiver_b.clk") == "CONNECTED"
    assert "6 conn" in window.stats_badge.text()
    summary = "Smart Batch Connect added 6 connection(s)"
    assert window.statusBar().currentMessage() == ""
    assert window._status_label.text() == summary
    assert window.project.logs[-1][2] == summary
    assert window.project.undo_label == "Smart batch connect"
    window.undo()
    assert not window.project.connections and window.project.undo_label is None
    assert window.drc_report.error_count == pre_errors
    assert panel_status(window.input_panel, "u_receiver_b.clk") == "UNCONNECTED"
    assert window.apply_smart_wiring_plan(plan_exact_name_match(window.project)) == (6, [])


@pytest.mark.parametrize("suffix", ["csv", "yaml"])
def test_workbench_table_round_trip(window, tmp_path, suffix):
    assert window.open_project(EXAMPLE, show_errors=False)
    original = window.project
    table = tmp_path / f"connections.{suffix}"
    assert window.export_table_to_path(table) == table
    assert table.stat().st_size > 0
    assert window.open_project(unwired_acceptance(tmp_path / "empty.rtlis"), show_errors=False)
    report = window.import_table_from_path(table)
    assert report.applied and not report.errors and report.skipped == 0
    assert (report.added_top_ports, report.added_connections, report.added_tie_offs) == (23, 35, 3)
    assert wiring(window.project) == wiring(original)
    assert window.project.tie_offs == original.tie_offs and window.project.top_ports == original.top_ports
    assert window.project.undo_label == "Import connection table"
    assert window.stats_badge.text() == "6 mod · 7 inst · 35 conn · 23 top"
    assert (window.drc_report.error_count, window.drc_report.warning_count) == (0, 3)
    window.undo()
    assert not window.project.connections and not window.project.top_ports and not window.project.tie_offs


def test_workbench_table_import_confirms_valid_rows_after_preview(window, unwired_path, tmp_path, monkeypatch):
    assert window.open_project(unwired_path, show_errors=False)
    table = tmp_path / "mixed.json"
    table.write_text(json.dumps([
        {"kind": "CONNECTION", "source": "u_source.payload", "destination": "u_receiver_a.payload"},
        {"kind": "CONNECTION", "source": "missing.pin", "destination": "u_receiver_b.payload"},
    ]), encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(table), ""))
    buttons = QMessageBox.StandardButton
    choices = iter((buttons.No, buttons.Yes))

    def confirm(box):
        assert box.standardButton(box.defaultButton()) == buttons.No
        assert ("1 connection(s)" in box.text() and "1 skipped" in box.text() and "1 error(s)" in box.text())
        assert "missing.pin" in box.detailedText()
        assert not window.project.connections and window.project.undo_label is None
        return next(choices)

    monkeypatch.setattr(window, "_exec_dialog", confirm)
    assert window.import_table() is None
    assert not window.project.connections
    assert window.import_table().applied
    assert len(window.project.connections) == 1


@pytest.mark.parametrize(("mode", "options", "count"), [
    ("exact", (), 6),
    ("clk-rst", ("--clock", "TOP:clk", "--reset", "TOP:rst_n"), 4),
    ("regex", ("--source-pattern", "^(payload)$", "--target-pattern", "^(payload)$",
               "--source-owner", "u_source", "--target-owner", "u_receiver_a"), 1),
    ("bus", ("--source-owner", "u_source", "--target-owner", "u_receiver_b",
             "--source-prefix", "pay", "--target-prefix", "pay"), 1),
])
def test_cli_auto_connect_dry_run_and_save(unwired_path, tmp_path, mode, options, count):
    commands = ("auto-connect", unwired_path, "--mode", mode, *options, "--json")
    before = unwired_path.read_bytes()
    preview = json.loads(cli(*commands, "--dry-run", "--save", cwd=tmp_path))
    assert preview["valid_count"] == count and preview["applied_count"] == 0 and preview["dry_run"]
    assert unwired_path.read_bytes() == before
    applied = json.loads(cli(*commands, "--save", cwd=tmp_path))
    assert applied["applied_count"] == count and not applied["errors"]
    loaded = Project.load(unwired_path)
    assert {(conn.source, conn.destination) for conn in loaded.connections.values()} == {
        (proposal["source"], proposal["destination"]) for proposal in preview["proposals"] if proposal["valid"]
    }


@pytest.mark.parametrize(("suffix", "format_args"), [
    ("csv", ()),
    ("json", ("--format", "json")),
    ("yml", ()),
])
def test_cli_connection_table_reconstruction_lints(tmp_path, suffix, format_args):
    table = tmp_path / f"wiring.{suffix}"
    assert Path(cli("export-table", EXAMPLE, "-o", table, *format_args, cwd=tmp_path).strip()) == table
    assert table.stat().st_size > 0
    target = unwired_acceptance(tmp_path / "reconstructed.rtlis")
    before = target.read_bytes()
    args = ("import-table", target, table, *format_args, "--json", "--save")
    preview = json.loads(cli(*args, "--dry-run", cwd=tmp_path))
    assert preview == {
        "added_top_ports": 23, "added_connections": 35, "added_tie_offs": 3,
        "skipped": 0, "errors": [], "applied": False,
    }
    assert target.read_bytes() == before
    assert json.loads(cli(*args, cwd=tmp_path)) == (preview | {"applied": True})
    rebuilt, original = Project.load(target), Project.load(EXAMPLE)
    assert wiring(rebuilt) == wiring(original)
    assert rebuilt.tie_offs == original.tie_offs and rebuilt.top_ports == original.top_ports
    assert "Verilator lint passed" in cli("lint", target, "--lang", "sv", cwd=tmp_path)


def test_cli_import_table_reports_unapplied_errors(unwired_path, tmp_path):
    table = tmp_path / "invalid.json"
    table.write_text(json.dumps([{"kind": "unknown"}]), encoding="utf-8")
    report = json.loads(cli("import-table", unwired_path, table, "--json", cwd=tmp_path, expected=1))
    assert report["skipped"] == 1 and report["errors"] and not report["applied"]
