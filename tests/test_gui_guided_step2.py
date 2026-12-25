from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from rtl_studio.core.models import ConnectionStatus, WidthMapping
from rtl_studio.core.project import Project
from rtl_studio.gui import i18n
from rtl_studio.gui.guided.step2_ip_connect import Step2IpConnectPage
from rtl_studio.gui.schematic.dialog import SchematicPreviewWidget
from rtl_studio.gui.theme import DARK_PALETTE, LIGHT_PALETTE
from rtl_studio.gui.widgets.connection_detail import ConnectionDetailWidget


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def project():
    path = Path(__file__).resolve().parents[1] / "examples/acceptance_example/acceptance_example.rtlis"
    return Project.load(path)


@pytest.fixture
def page(app, project):
    widget = Step2IpConnectPage()
    widget.refresh(project)
    widget.resize(1360, 800)
    widget.show()
    app.processEvents()
    yield widget
    widget.close()


def _groups(page):
    tree = page.port_tree
    return [tree.topLevelItem(index) for index in range(tree.topLevelItemCount())]


def _ports(group):
    return [group.child(index) for index in range(group.childCount())]


def _click_port(page, owner, port):
    page.ip_combo.setCurrentIndex(page.ip_combo.findData(owner))
    item = next(item for group in _groups(page) for item in _ports(group) if item.text(0) == port)
    page.port_tree.scrollToItem(item)
    QTest.mouseClick(page.port_tree.viewport(), Qt.MouseButton.LeftButton,
                     pos=page.port_tree.visualItemRect(item).center())
    return item


def test_acceptance_port_card_contains_all_directions_and_groups(page, project):
    assert [page.ip_combo.itemText(index) for index in range(page.ip_combo.count())] == [
        *[f"{name} ({instance.module_name})" for name, instance in project.instances.items()],
        "TOP (Wrapper Ports)",
    ]
    page.ip_combo.setCurrentIndex(page.ip_combo.findData("u_apb"))
    clock_reset, apb = _groups(page)
    assert clock_reset.text(0) == "Clock & Reset"
    assert apb.text(0) == "APB Bus"
    assert [port.text(0) for port in _ports(clock_reset)] == ["pclk", "presetn"]
    assert [(port.text(0), port.text(1), port.text(2)) for port in _ports(apb)] == [
        ("paddr", "IN", "8"), ("pwrite", "IN", "1"), ("pwdata", "IN", "32"),
        ("prdata", "OUT", "32"), ("pslverr", "OUT", "1"),
    ]
    assert apb.child(0).text(3) == "TOP:paddr"
    assert page.port_tree.columnCount() == 4
    assert page.port_tree.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert page.port_tree.horizontalScrollBar().maximum() == 0

    apb.setExpanded(False)
    page.search_edit.setText("PrDa")
    assert clock_reset.isHidden()
    assert apb.isExpanded()
    assert [port.text(0) for port in _ports(apb) if not port.isHidden()] == ["prdata"]
    page.search_edit.clear()
    page.ip_combo.setCurrentIndex(page.ip_combo.findData("u_gpio"))
    gpio = next(port for group in _groups(page) for port in _ports(group) if port.text(0) == "gpio")
    assert gpio.text(1) == "INOUT"
    assert gpio.text(3) == "TOP:gpio"


def test_schematic_is_visible_and_bundled_by_default(page, project):
    preview = page.schematic_widget
    assert isinstance(preview, SchematicPreviewWidget)
    assert preview.isVisible()
    assert preview.bundle_buses_check.isChecked()
    assert preview.graph.bundle_mode
    assert len(preview.canvas.block_items) == 10
    assert len(preview.canvas.pin_items) == 66
    assert len(preview.canvas.wire_items) == 23
    page.ip_combo.setCurrentIndex(page.ip_combo.findData("u_apb"))
    preview.bundle_buses_check.click()
    page.refresh(project)
    assert page.ip_combo.currentData() == "u_apb"
    assert not preview.bundle_buses_check.isChecked()
    assert len(preview.canvas.wire_items) == 35


def test_clicking_tree_port_highlights_net_and_opens_drawer(page):
    assert not page.drawer.isVisible()
    assert not page.inspector_toggle.isChecked()
    assert page.splitter.sizes()[1] / sum(page.splitter.sizes()) == pytest.approx(0.74, abs=0.03)

    item = _click_port(page, "u_apb", "paddr")
    canvas = page.schematic_widget.canvas
    assert page.port_tree.currentItem() is item
    assert canvas.selected_endpoint == "u_apb.paddr"
    assert canvas.pin_items["u_apb.paddr"]._ring.isVisible()
    assert canvas.pin_items["TOP:paddr"]._ring.isVisible()
    assert all(canvas.wire_items[wire.wire_id]._halo.isVisible()
               for wire in canvas.graph.net_wires("u_apb.paddr"))
    assert page.drawer.isVisible()
    assert page.inspector_toggle.isChecked()
    assert isinstance(page.connection_detail, ConnectionDetailWidget)
    assert page.connection_detail.endpoint_label.text() == "u_apb.paddr"

    page.close_drawer_button.click()
    assert not page.drawer.isVisible()
    assert not page.inspector_toggle.isChecked()
    _click_port(page, "u_apb", "paddr")
    assert page.drawer.isVisible()
    page.inspector_toggle.click()
    assert not page.drawer.isVisible()
    page.inspector_toggle.click()
    assert page.drawer.isVisible()


def test_quick_connect_actions_emit_exact_payloads(page, project):
    export = QSignalSpy(page.export_to_top_requested)
    import_ = QSignalSpy(page.import_from_top_requested)
    tie_off = QSignalSpy(page.tie_off_requested)
    disconnect = QSignalSpy(page.disconnect_requested)
    smart_connect = QSignalSpy(page.smart_connect_requested)
    add_top = QSignalSpy(page.add_top_port_requested)
    next_step = QSignalSpy(page.next_step_requested)

    _click_port(page, "u_fifo", "dout")
    page.wrapper_top_button.click()
    assert export.at(0) == ["u_fifo.dout"]
    assert not page.tie_zero_button.isEnabled()
    assert not page.disconnect_button.isEnabled()

    project.connection_engine.disconnect_endpoint("u_apb.paddr")
    page.refresh(project)
    _click_port(page, "u_apb", "paddr")
    page.wrapper_top_button.click()
    page.tie_zero_button.click()
    assert import_.at(0) == ["u_apb.paddr"]
    assert tie_off.at(0) == ["u_apb.paddr", "8'b0"]
    assert "1 open inputs" in page.summary_label.text()

    _click_port(page, "u_apb", "pclk")
    assert not page.tie_zero_button.isEnabled()
    page.disconnect_button.click()
    assert disconnect.at(0) == ["u_apb.pclk"]

    page.smart_connect_button.click()
    page.add_top_port_button.click()
    page.next_button.click()
    assert smart_connect.count() == add_top.count() == next_step.count() == 1


def test_endpoint_selection_syncs_schematic_tree_and_drawer(page, project):
    page.search_edit.setText("clk")
    page.select_endpoint("u_fifo64.dout")
    assert page.ip_combo.currentData() == "u_fifo64"
    assert page.port_tree.currentItem().text(0) == "dout"
    assert not page.port_tree.currentItem().isHidden()
    assert page.schematic_widget.canvas.selected_endpoint == "u_fifo64.dout"
    assert page.drawer.isVisible()
    assert page.connection_detail.endpoint_label.text() == "u_fifo64.dout"

    page.refresh(project)
    assert page.port_tree.currentItem().text(0) == "dout"
    canvas = page.schematic_widget.canvas
    position = canvas.mapFromScene(canvas.pin_items["TOP:gpio"].scenePos())
    QTest.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=position)
    assert page.ip_combo.currentData() == "TOP"
    assert page.port_tree.currentItem().text(0) == "gpio"
    assert page.connection_detail.endpoint_label.text() == "TOP:gpio"
    assert not page.tie_zero_button.isEnabled()
    assert not page.wrapper_top_button.isEnabled()

    connect = QSignalSpy(page.connect_pins_requested)
    canvas.connect_pins_requested.emit("u_fifo.dout", "TOP:fifo64_dout")
    assert connect.at(0) == ["u_fifo.dout", "TOP:fifo64_dout"]
    page.schematic_widget.clear_highlight_button.click()
    assert page.port_tree.currentItem() is None
    assert page.connection_detail.endpoint_label.text() == "-"


def test_drawer_forwards_connection_and_tie_off_edits(page, project):
    rename = QSignalSpy(page.rename_net_requested)
    mapping = QSignalSpy(page.apply_mapping_requested)
    disconnect = QSignalSpy(page.disconnect_connection_requested)
    tie_off = QSignalSpy(page.tie_off_requested)
    clear = QSignalSpy(page.clear_tie_off_requested)

    page.select_endpoint("u_apb.paddr")
    conn = next(conn for conn in project.connections.values() if conn.destination == "u_apb.paddr")
    detail = page.connection_detail
    assert detail.mapping_combo.count() == len(WidthMapping) == 7
    detail.net_name_edit.setText("apb_address")
    detail.rename_button.click()
    assert rename.at(0) == [conn.net_id, "apb_address"]
    detail.mapping_combo.setCurrentText("PART_SELECT")
    detail.msb_spin.setValue(7)
    detail.lsb_spin.setValue(0)
    detail.apply_button.click()
    assert mapping.at(0) == [conn.conn_id, "PART_SELECT", 7, 0, ""]
    detail.disconnect_button.click()
    assert disconnect.at(0) == [conn.conn_id]
    assert not page.apply_tie_off_button.isEnabled()

    page.select_endpoint("u_fifo.wr_en")
    assert page.port_tree.currentItem().text(3) == "TIE: 1'b0"
    assert page.tie_off_edit.text() == "1'b0"
    assert not page.tie_zero_button.isEnabled()
    page.tie_off_edit.setText(" 1'b1 ")
    page.apply_tie_off_button.click()
    assert tie_off.at(0) == ["u_fifo.wr_en", "1'b1"]
    page.clear_tie_off_button.click()
    assert clear.at(0) == ["u_fifo.wr_en"]


def test_stale_state_theme_and_retranslation(page, project):
    conn = next(conn for conn in project.connections.values() if conn.destination == "u_apb.paddr")
    conn.status = ConnectionStatus.STALE
    conn.status_message = "Input width changed"
    page.refresh(project)
    page.select_endpoint("u_apb.paddr")

    for palette in (DARK_PALETTE, LIGHT_PALETTE):
        page.apply_theme(palette)
        item = page.port_tree.currentItem()
        assert item.text(3) == "STALE"
        assert item.foreground(3).color().name() == palette.status_stale
        assert "Input width changed" in item.toolTip(3)

    for language, title, clock_group in (("zh", "检查器", "时钟与复位"), ("en", "Inspector", "Clock & Reset")):
        i18n.set_language(language)
        page.retranslate_ui()
        assert page.inspector_label.text() == title
        assert _groups(page)[0].text(0) == clock_group
        assert page.port_tree.currentItem().text(0) == "paddr"
        assert page.connection_detail.endpoint_label.text() == "u_apb.paddr"
