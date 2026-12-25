import os
from dataclasses import replace
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QMessageBox, QTreeWidgetItemIterator

from rtl_studio.core.models import ConnectionStatus, InstanceDefinition, Net, NetType, PortInfo, WidthMapping
from rtl_studio.core.project import Project
from rtl_studio.gui.dialogs.confirm_dialogs import (
    build_already_connected_dialog, build_tie_off_dialog, confirm_replace_connection_message,
)
from rtl_studio.gui.dialogs.width_mapping_dialog import WidthMappingDialog
from rtl_studio.gui.widgets.signal_panel import SignalPanelWidget


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def project():
    project = Project()
    project.add_instance(InstanceDefinition("alpha", "producer", resolved_ports=[
        PortInfo("data", "output", 4), PortInfo("stale_out", "output", 2),
        PortInfo("free_out", "output", 16), PortInfo("unknown_out", "output"),
        PortInfo("shared", "inout", 1), PortInfo("open_pad", "inout", 1),
        PortInfo("conflict_pad", "inout", 1), PortInfo("unknown_pad", "inout"),
        PortInfo("free_pad", "inout", 1),
    ]))
    project.add_instance(InstanceDefinition("beta", "consumer", resolved_ports=[
        PortInfo("data", "input", 4), PortInfo("stale_in", "input", 2),
        PortInfo("tied_in", "input", 1), PortInfo("free_in", "input", 16),
        PortInfo("ext_in", "input", 1), PortInfo("unknown_in", "input"),
    ]))
    project.add_top_port("external", "input")
    project.add_top_port("observed", "output", width=4)
    project.add_top_port("shared_io", "inout")
    engine = project.connection_engine
    engine.connect("alpha.data", "beta.data")
    engine.connect("alpha.data", "TOP:observed")
    engine.connect("TOP:external", "beta.ext_in")
    stale = engine.connect("alpha.stale_out", "beta.stale_in")
    stale.status = ConnectionStatus.STALE
    engine.set_tie_off("beta.tied_in", "1'b1")
    engine.connect("alpha.shared", "TOP:shared_io")
    project.nets["open"] = Net("open", "single_pad", net_type=NetType.INOUT, inout_members=["alpha.open_pad"])
    project.nets["conflict_inout"] = Net(
        "conflict_inout", "contended_pad", net_type=NetType.INOUT, inout_members=["alpha.conflict_pad"],
    )
    project.nets["conflict_normal"] = Net("conflict_normal", "overlap", sinks=["alpha.conflict_pad"])
    return project


def rows(panel):
    items = {}
    iterator = QTreeWidgetItemIterator(panel.tree)
    while item := iterator.value():
        ref = item.data(0, Qt.ItemDataRole.UserRole)
        if ref is not None:
            items[ref] = item
        iterator += 1
    return items


def statuses(panel):
    column = panel.tree.columnCount() - 1
    return {ref: item.text(column) for ref, item in rows(panel).items()}


@pytest.mark.parametrize(("mode", "columns", "connected", "expected"), [
    ("output", 8, 2, {
        "alpha.data": "CONNECTED", "alpha.stale_out": "STALE", "alpha.free_out": "UNCONNECTED",
        "alpha.unknown_out": "UNKNOWN", "TOP:external": "CONNECTED",
    }),
    ("input", 7, 4, {
        "beta.data": "CONNECTED", "beta.stale_in": "STALE", "beta.tied_in": "TIED",
        "beta.free_in": "UNCONNECTED", "beta.ext_in": "CONNECTED", "beta.unknown_in": "UNKNOWN",
        "TOP:observed": "CONNECTED",
    }),
    ("inout", 8, 2, {
        "alpha.shared": "CONNECTED", "alpha.open_pad": "OPEN", "alpha.conflict_pad": "CONFLICT",
        "alpha.unknown_pad": "UNKNOWN", "alpha.free_pad": "UNCONNECTED", "TOP:shared_io": "CONNECTED",
    }),
])
def test_panel_modes_and_statuses(app, project, mode, columns, connected, expected):
    panel = SignalPanelWidget(mode)
    panel.refresh(project)
    assert panel.tree.columnCount() == columns
    assert statuses(panel) == expected
    assert panel.summary_label.text() == f"{len(expected)} rows · {connected} connected"
    assert panel.group_combo.isHidden() == (mode == "inout")
    assert all(item.text(0) == "TOP" for ref, item in rows(panel).items() if ref.startswith("TOP:"))
    group = panel.tree.topLevelItem(0)
    assert not group.flags() & Qt.ItemFlag.ItemIsSelectable
    assert group.font(0).bold()


def test_search_filter_and_persistent_view_state(app, project):
    panel = SignalPanelWidget("input", project=project)
    assert [panel.filter_combo.itemText(i) for i in range(panel.filter_combo.count())] == [
        "All", "Connected", "Unconnected", "STALE", "TIED", "OPEN", "UNKNOWN", "CONFLICT",
    ]
    panel.search_edit.setText("  BETA.DATA   ALPHA.data LOGIC  ")
    assert set(rows(panel)) == {"beta.data"}
    assert panel.summary_label.text() == "7 rows · 4 connected · 1 shown"
    panel.filter_combo.setCurrentText("STALE")
    assert not rows(panel)
    panel.search_edit.clear()
    assert statuses(panel) == {"beta.stale_in": "STALE"}
    panel.filter_combo.setCurrentText("TIED")
    assert statuses(panel) == {"beta.tied_in": "TIED"}
    state = {"group": "By Module", "sort": [6, False]}
    for status in ("All", "Connected", "Unconnected", "STALE", "TIED", "OPEN", "UNKNOWN", "CONFLICT"):
        panel.restore_view_state({**state, "filter": status})
        restored = status if status in ("All", "Connected", "Unconnected") else "All"
        assert panel.export_view_state() == {**state, "filter": restored}
        if status == "Connected":
            assert set(statuses(panel).values()) == {"CONNECTED", "TIED"}
        if status == "Unconnected":
            assert statuses(panel) == {"beta.free_in": "UNCONNECTED"}


@pytest.mark.parametrize(("mode", "ascending"), [
    ("output", ["UNCONNECTED", "UNKNOWN", "STALE", "CONNECTED", "CONNECTED"]),
    ("input", ["UNCONNECTED", "UNKNOWN", "STALE", "TIED", "CONNECTED", "CONNECTED", "CONNECTED"]),
    ("inout", ["UNCONNECTED", "OPEN", "UNKNOWN", "CONFLICT", "CONNECTED", "CONNECTED"]),
])
def test_status_sort_through_header(app, project, mode, ascending):
    panel = SignalPanelWidget(mode, project=project)
    panel.group_combo.setCurrentText("No Grouping")
    if mode == "inout":
        # Keep the inout rows in one group to exercise sorting within that group.
        project.top_ports.clear()
        panel.refresh()
        ascending = ascending[:-1]
        assert panel.export_view_state()["group"] == "By Instance"
    status_col = panel.tree.columnCount() - 1
    header = panel.tree.header()
    header.sectionClicked.emit(status_col)
    assert list(statuses(panel).values()) == ascending
    assert header.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
    header.sectionClicked.emit(status_col)
    assert list(statuses(panel).values()) == ascending[::-1]
    assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder


def test_sort_all_status_ranks_and_numeric_columns(app, project):
    panel = SignalPanelWidget("output", project=project)
    order = ["UNCONNECTED", "OPEN", "UNKNOWN", "CONFLICT", "STALE", "TIED", "CONNECTED", "OTHER"]
    row = panel._rows["alpha.data"]
    panel.restore_view_state({"group": "No Grouping", "sort": [7, True]})
    contenders = [replace(row, cells=(*row.cells[:-1], status)) for status in reversed(order)]
    assert [row.status for row in sorted(contenders, key=panel._sort_key)] == order

    for index in range(10):
        project.add_top_port(f"sink_{index}", "output", width=4)
        project.connection_engine.connect("alpha.data", f"TOP:sink_{index}")
    panel.refresh()
    for column in (3, 5):
        panel.tree.header().sectionClicked.emit(column)
        values = [int(item.text(column)) for item in rows(panel).values() if item.text(column).isdigit()]
        assert values == sorted(values)
        panel.tree.header().sectionClicked.emit(column)
        values = [int(item.text(column)) for item in rows(panel).values() if item.text(column).isdigit()]
        assert values == sorted(values, reverse=True)


def test_refresh_sort_and_theme_preserve_selection_and_scroll(app):
    project = Project()
    project.add_instance(InstanceDefinition("unit", "mod", resolved_ports=[
        PortInfo(f"signal_{i:03}", "output", i + 1) for i in range(100)
    ]))
    panel = SignalPanelWidget("output", project=project)
    panel.resize(820, 250)
    panel.show()
    tree = panel.tree
    for index in range(tree.columnCount()):
        tree.setColumnWidth(index, 180)
    app.processEvents()
    selection = {"unit.signal_021", "unit.signal_052"}
    tree.setCurrentItem(rows(panel)["unit.signal_021"])
    rows(panel)["unit.signal_052"].setSelected(True)
    vertical, horizontal = tree.verticalScrollBar(), tree.horizontalScrollBar()
    vertical.setValue(17)
    horizontal.setValue(85)
    assert (vertical.value(), horizontal.value()) == (17, 85)
    selection_signals = QSignalSpy(tree.itemSelectionChanged)

    palette = SimpleNamespace(bg_source_active="#5329a1", status_warning="#ab8200")
    for operation in (panel.refresh, lambda: tree.header().sectionClicked.emit(3),
                      lambda: panel.apply_theme(palette)):
        operation()
        app.processEvents()
        assert tree.currentItem().data(0, Qt.ItemDataRole.UserRole) == "unit.signal_021"
        assert {item.data(0, Qt.ItemDataRole.UserRole) for item in tree.selectedItems()} == selection
        assert (vertical.value(), horizontal.value()) == (17, 85)
    assert selection_signals.count() == 0
    panel.set_active_source("unit.signal_021")
    assert rows(panel)["unit.signal_021"].font(0).bold()
    assert rows(panel)["unit.signal_021"].background(0).color().name() == "#5329a1"
    assert rows(panel)["unit.signal_021"].foreground(7).color() == QColor("#ab8200")
    panel.set_active_source(None)
    assert not rows(panel)["unit.signal_021"].font(0).bold()
    panel.close()


def test_locate_clears_filters_and_preserves_group_state(app, project):
    panel = SignalPanelWidget("output", project=project)
    rows(panel)["alpha.data"].parent().setExpanded(False)
    panel.refresh()
    assert not rows(panel)["alpha.data"].parent().isExpanded()
    panel.search_edit.setText("absent")
    panel.filter_combo.setCurrentText("UNKNOWN")
    assert panel.locate_endpoint("alpha.data")
    assert panel.search_edit.text() == ""
    assert panel.filter_combo.currentText() == "All"
    assert panel.group_combo.currentText() == "No Grouping"
    assert panel.tree.selectedItems() == [rows(panel)["alpha.data"]]
    panel.group_combo.setCurrentText("By Instance")
    assert not rows(panel)["alpha.data"].parent().isExpanded()
    assert not panel.locate_endpoint("missing.endpoint")

    panel = SignalPanelWidget("inout", project=project)
    rows(panel)["alpha.shared"].parent().setExpanded(False)
    assert panel.locate_endpoint("alpha.shared")
    assert rows(panel)["alpha.shared"].parent().isExpanded()


@pytest.mark.parametrize(("mode", "valid", "unknown", "top", "signal_name"), [
    ("output", "alpha.data", "alpha.unknown_out", "TOP:external", "output_to_top_requested"),
    ("input", "beta.data", "beta.unknown_in", "TOP:observed", "input_from_top_requested"),
])
def test_top_port_action_enablement(app, project, mode, valid, unknown, top, signal_name):
    panel = SignalPanelWidget(mode, project=project)
    assert not panel.action_button.isEnabled()
    panel.locate_endpoint(top)
    assert not panel.action_button.isEnabled()
    panel.locate_endpoint(unknown)
    assert not panel.action_button.isEnabled()
    panel.locate_endpoint(valid)
    assert panel.action_button.isEnabled()
    signal = QSignalSpy(getattr(panel, signal_name))
    panel.action_button.click()
    assert signal.at(0) == [valid]
    rows(panel)[top].setSelected(True)
    assert not panel.action_button.isEnabled()


def test_click_and_menu_intents_leave_project_unchanged(app, project):
    panel = SignalPanelWidget("output", project=project)
    snapshot = project._capture()
    selected = rows(panel)
    endpoint = QSignalSpy(panel.endpoint_clicked)
    panel.tree.itemClicked.emit(selected["alpha.data"], 0)
    assert endpoint.at(0) == ["alpha.data"]
    assert "Click Connect is OFF" in panel.hint_label.text()
    panel.set_click_connect_enabled(True)
    assert "Input Signals" in panel.hint_label.text()
    for ref in ("alpha.data", "TOP:external"):
        selected[ref].setSelected(True)
    requests = QSignalSpy(panel.disconnect_requested)
    menu = panel._context_menu(selected["alpha.data"])
    next(action for action in menu.actions() if action.text() == "Disconnect All (2)").trigger()
    assert set(requests.at(0)[0]) == {"alpha.data", "TOP:external"}

    for mode, ref, label, signal_name, expected in [
        ("input", "beta.data", "Connect with Width Mapping", "connect_with_mapping_requested", ["beta.data"]),
        ("input", "beta.free_in", "Set Tie-off", "set_tie_off_requested", ["beta.free_in"]),
        ("input", "beta.tied_in", "Clear Tie-off", "clear_tie_off_requested", ["beta.tied_in"]),
        ("inout", "alpha.shared", "Select Inout Source", "select_inout_source_requested", ["alpha.shared"]),
        ("inout", "alpha.shared", "Add Top Inout", "add_top_inout_requested", []),
        ("inout", "alpha.open_pad", "Rename Net", "rename_net_requested", ["open"]),
        ("inout", "alpha.open_pad", "View Details", "view_details_requested", ["alpha.open_pad"]),
    ]:
        panel = SignalPanelWidget(mode, project=project)
        menu = panel._context_menu(rows(panel)[ref])
        signal = QSignalSpy(getattr(panel, signal_name))
        next(action for action in menu.actions() if action.text() == label).trigger()
        assert signal.at(0) == expected
    assert project._capture() == snapshot


def combo_entries(combo):
    return [combo.itemText(index) for index in range(combo.count())]


def test_narrow_to_wide_custom_pad_preview_and_validation(app, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    dialog = WidthMappingDialog("a.out", "b.in", 2, 4, replaced_driver="old.out")
    assert dialog.windowTitle() == "Width Mismatch — Choose Connection Method"
    assert "existing driver 'old.out' will be disconnected on Connect." in dialog.banner_label.text()
    assert combo_entries(dialog.mapping_combo) == ["EXTEND_ZERO", "EXTEND_SIGN", "EXTEND_CUSTOM"]
    assert dialog.pad_edit.isHidden()
    dialog.mapping_combo.setCurrentText("EXTEND_CUSTOM")
    assert not dialog.pad_edit.isHidden()
    assert dialog.pad_edit.text() == "2'b00"
    dialog.pad_edit.setText("2'B10")
    assert dialog.preview.toPlainText() == "{2'b10, src}"
    dialog.pad_edit.setText("1'b0")
    assert "declare width 2" in dialog.preview.toPlainText()
    dialog.show()
    dialog.connect_button.click()
    assert warnings and dialog.isVisible()
    dialog.pad_edit.setText("2'B10")
    dialog.connect_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.selected_mapping() == (WidthMapping.EXTEND_CUSTOM, None, None, "2'b10")


def test_wide_to_narrow_part_select_preview_and_validation(app, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    dialog = WidthMappingDialog("a.out", "b.in", 4, 2)
    assert combo_entries(dialog.mapping_combo) == ["TRUNCATE", "PART_SELECT"]
    dialog.mapping_combo.setCurrentText("PART_SELECT")
    assert not dialog.msb_spin.isHidden() and not dialog.lsb_spin.isHidden()
    assert dialog.preview.toPlainText() == "src[3:2]"
    dialog.lsb_spin.setValue(1)
    assert "must match the destination width" in dialog.preview.toPlainText()
    dialog.show()
    dialog.connect_button.click()
    assert warnings and dialog.isVisible()
    dialog.lsb_spin.setValue(2)
    dialog.connect_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.selected_mapping() == (WidthMapping.PART_SELECT, 3, 2, "")


def test_bit_select_and_full_modes(app):
    dialog = WidthMappingDialog("a.out", "b.in", 4, 1)
    assert combo_entries(dialog.mapping_combo) == ["TRUNCATE", "PART_SELECT", "BIT_SELECT"]
    dialog.mapping_combo.setCurrentText("BIT_SELECT")
    assert dialog.msb_spin.isHidden() and not dialog.lsb_spin.isHidden()
    assert dialog._lsb_label.text() == "INDEX"
    assert dialog.lsb_spin.value() == 0
    dialog.lsb_spin.setValue(2)
    assert dialog.preview.toPlainText() == "src[2]"
    assert dialog.selected_mapping() == (WidthMapping.BIT_SELECT, None, 2, "")
    dialog.mapping_combo.setCurrentText("PART_SELECT")
    assert dialog.lsb_spin.value() == 3
    dialog.mapping_combo.setCurrentText("BIT_SELECT")
    assert dialog.lsb_spin.value() == 2
    dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel).click()
    assert dialog.result() == QDialog.DialogCode.Rejected

    full = WidthMappingDialog("a.out", "b.in", 4, 4, mismatch_mode=False)
    assert full.windowTitle() == "Connect with Width Mapping"
    assert combo_entries(full.mapping_combo) == [mapping.value for mapping in WidthMapping]
    assert full.preview.toPlainText() == "src"


def test_connection_confirmation_defaults_to_no_and_tie_off_prefill(app):
    messages = [
        (confirm_replace_connection_message("a.out", "b.in", "a.out"), "already drives"),
        (confirm_replace_connection_message("a.out", "b.in", "old.out"), "'old.out'"),
        (confirm_replace_connection_message(None, "b.in", "old.out"), "new top input port"),
        (confirm_replace_connection_message("a.pad", "b.pad", ["b.pad", "TOP:shared"]), "TOP:shared"),
    ]
    for message, fragment in messages:
        assert fragment in message
        dialog = build_already_connected_dialog(None, title="Already Connected", message=message)
        assert dialog.text() == message
        assert dialog.standardButtons() == QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        assert dialog.standardButton(dialog.defaultButton()) == QMessageBox.StandardButton.No
        dialog.show()
        QTest.keyClick(dialog, Qt.Key.Key_Return)
        assert dialog.result() == QMessageBox.StandardButton.No

    for current, expected in (("", "1'b0"), ("4'b1111", "4'b1111")):
        dialog, edit = build_tie_off_dialog(None, "b.in", current)
        assert edit.text() == expected and edit.selectedText() == expected
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        assert dialog.result() == QDialog.DialogCode.Accepted
