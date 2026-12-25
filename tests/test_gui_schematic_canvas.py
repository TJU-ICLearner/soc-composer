import sys
from types import ModuleType, SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QWheelEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from rtl_studio.gui.schematic import SchematicDialog, SchematicPreviewWidget
from rtl_studio.gui.theme import DARK_PALETTE, LIGHT_PALETTE


class FixtureGraph:
    def __init__(self, blocks=(), wires=(), *, bundle_mode=False):
        self.blocks = list(blocks)
        self.wires = list(wires)
        self.pins_by_endpoint = {pin.endpoint: pin for block in blocks for pin in block.pins}
        self.bundle_mode = bundle_mode
        self.skipped_connections = []

    def summary(self):
        return f"{len(self.blocks)} blocks · {len(self.wires)} wires"

    def net_wires(self, endpoint):
        ids = {wire.net_id for wire in self.wires if endpoint in (wire.source, wire.destination)}
        return [wire for wire in self.wires if wire.net_id in ids]

    def net_peers(self, endpoint):
        return {peer for wire in self.net_wires(endpoint) for peer in (wire.source, wire.destination)} - {endpoint}

    def block_ids_for_endpoint(self, endpoint):
        return {self.pins_by_endpoint[pin].owner_id for pin in self.net_peers(endpoint) | {endpoint}}


def pin(owner, name, direction, x, y, *, width=1, connected=True, tie_off="", stale=False, side="left"):
    width_label = "[?]" if width is None else f"[{width - 1}:0]" if width > 1 else ""
    return SimpleNamespace(
        endpoint=f"{owner}.{name}", owner_id=owner, port_name=name, direction=direction, width=width,
        data_type="logic", connected=connected, tie_off=tie_off, stale=stale, side=side, x=x, y=y,
        tooltip=f"<b>{owner}.{name}</b>", display_label=name + width_label,
    )


def block(name, title, kind, x, y, *pins, error=False):
    return SimpleNamespace(
        block_id=name, title=title, subtitle=kind, kind=kind, column=x // 225,
        x=x, y=y, width=160, height=128, is_error=error, pins=list(pins),
    )


def wire(name, net_id, source, destination, points, *, inout=False, stale=False, mapping="", bundle=0):
    return SimpleNamespace(
        wire_id=name, net_id=net_id, net_name="sram" if bundle else net_id,
        source=source.endpoint, destination=destination.endpoint, is_inout=inout,
        is_stale=stale, mapping_label=mapping, is_bundle=bool(bundle), bundle_count=bundle,
        bundle_nets=[f"data{i}" for i in range(bundle)], points=points, color_index=len(net_id),
    )


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def graph():
    source = pin("top", "clk", "INPUT", 160, 64, side="right", width=8)
    shared_pad = pin("top", "pad", "INOUT", 160, 102, side="right")
    target_a = pin("a", "clk", "INPUT", 360, 64, width=4)
    target_b = pin("b", "clk", "INPUT", 360, 244, width=8, stale=True)
    conflict = pin("a", "pad", "INOUT", 360, 102)
    tie = pin("b", "enable", "INPUT", 360, 278, connected=False, tie_off="1'b0")
    unused = pin("b", "unused", "OUTPUT", 520, 267, width=None, connected=False, side="right")
    data = pin("a", "data", "OUTPUT", 520, 82, side="right", width=32)
    sink = pin("out", "data", "OUTPUT", 720, 82, width=32)
    return FixtureGraph(
        [
            block("top", "Top Inputs", "TOP_INPUT", 0, 0, source, shared_pad),
            block("a", "Decoder & Control", "INSTANCE", 360, 0, target_a, conflict, data),
            block("b", "Error Block", "INSTANCE", 360, 180, target_b, tie, unused, error=True),
            block("out", "Top Outputs", "TOP_OUTPUT", 720, 0, sink),
        ],
        [
            wire("clk-a", "clk_net", source, target_a, [(160, 64), (360, 64)], mapping="src[3:0]"),
            wire("clk-b", "clk_net", source, target_b, [(160, 64), (280, 64), (280, 244), (360, 244)], stale=True),
            wire("pad", "shared_pad", shared_pad, conflict, [(160, 102), (360, 102)], inout=True),
            wire("sram", "bundle_data", data, sink, [(520, 82), (720, 82)], bundle=6),
        ],
        bundle_mode=True,
    )


@pytest.fixture
def preview(app, graph):
    widget = SchematicPreviewWidget(graph=graph)
    widget.resize(1050, 670)
    widget.show()
    app.processEvents()
    yield widget
    widget.close()


def pin_position(canvas, endpoint):
    return canvas.mapFromScene(canvas.pin_items[endpoint].scenePos())


def test_populates_graph_and_handles_empty_graph(preview):
    canvas = preview.canvas
    assert len(canvas.block_items) == 4
    assert len(canvas.pin_items) == 9
    assert len(canvas.wire_items) == 4
    assert preview.summary_label.text() == "4 blocks · 4 wires"
    assert canvas.pin_items["b.enable"].toolTip() == "<b>b.enable</b>"
    preview.set_graph(FixtureGraph())
    assert "No modules or top-level ports to preview." in preview.summary_label.text()
    assert not canvas.scene().items()
    assert not preview.clear_highlight_button.isEnabled()
    assert not preview.focus_net_button.isEnabled()


def test_selection_highlights_fanout_and_can_be_cleared(preview):
    canvas = preview.canvas
    picked = QSignalSpy(preview.pin_selected)
    QTest.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=pin_position(canvas, "top.clk"))
    assert picked.at(0) == ["top.clk"]
    assert canvas.selected_endpoint == "top.clk"
    assert preview.detail_label.text() == "top.clk (INPUT, 8 bit, CONNECTED) · Net: clk_net (2 wires)"
    assert preview.peers_label.text() == "Peers (2): a.clk, b.clk"
    assert preview.focus_net_button.isEnabled()
    assert preview.clear_highlight_button.isEnabled()
    for endpoint in ("top.clk", "a.clk", "b.clk"):
        assert canvas.pin_items[endpoint]._ring.isVisible()
    for wire_id in ("clk-a", "clk-b"):
        item = canvas.wire_items[wire_id]
        assert item._halo.isVisible()
        assert item.zValue() > canvas.block_items["a"].zValue()
    assert canvas.block_items["out"].opacity() == pytest.approx(0.38)
    assert canvas.pin_items["out.data"].effectiveOpacity() == pytest.approx(0.38)
    assert canvas.pin_items["a.pad"].effectiveOpacity() == pytest.approx(0.38)
    assert canvas.wire_items["sram"].opacity() < 0.38
    preview.dim_unrelated_check.setChecked(False)
    assert canvas.wire_items["sram"].opacity() == 1
    preview.dim_unrelated_check.setChecked(True)
    preview.clear_highlight_button.click()
    assert picked.at(1) == [""]
    assert canvas.selected_endpoint is None
    assert not preview.focus_net_button.isEnabled()
    assert not preview.clear_highlight_button.isEnabled()
    assert all(item.effectiveOpacity() == 1 for item in canvas.scene().items())
    assert not canvas.wire_items["clk-a"]._halo.isVisible()

    wire_position = canvas.mapFromScene(QPointF(225, 102))
    QTest.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=wire_position)
    assert canvas.selected_endpoint == "top.pad"
    QTest.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    assert canvas.selected_endpoint is None
    canvas.select_endpoint("b.enable")
    assert "Tie-off: 1'b0" in preview.detail_label.text()


def test_zoom_bounds_cursor_anchor_focus_and_pan(preview):
    canvas = preview.canvas
    zoomed = QSignalSpy(canvas.zoom_changed)
    for _ in range(24):
        preview.zoom_in_button.click()
    assert canvas.zoom_percent == 400
    assert preview.zoom_label.text() == "Zoom: 400%"
    assert zoomed.at(zoomed.count() - 1) == [400]
    for _ in range(32):
        preview.zoom_out_button.click()
    assert canvas.zoom_percent == 12
    assert preview.zoom_label.text() == "Zoom: 12%"
    preview.fit_all_button.click()
    assert 12 <= canvas.zoom_percent <= 100

    cursor = QPoint(250, 175)
    scene_pos = canvas.mapToScene(cursor)
    wheel = QWheelEvent(QPointF(cursor), QPointF(canvas.viewport().mapToGlobal(cursor)), QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(canvas.viewport(), wheel)
    assert (canvas.mapToScene(cursor) - scene_pos).manhattanLength() < 3

    for button, start, delta in (
        (Qt.MouseButton.LeftButton, QPoint(20, 20), QPoint(65, 45)),
        (Qt.MouseButton.MiddleButton, pin_position(canvas, "top.clk"), QPoint(-32, 20)),
    ):
        before = canvas.mapToScene(start)
        QTest.mousePress(canvas.viewport(), button, pos=start)
        QTest.mouseMove(canvas.viewport(), start + delta)
        QTest.mouseRelease(canvas.viewport(), button, pos=start + delta)
        assert (canvas.mapToScene(start + delta) - before).manhattanLength() < 2

    canvas.select_endpoint("top.clk")
    preview.focus_net_button.click()
    animation = canvas._focus_animation
    assert animation.state() == animation.State.Running
    animation.setCurrentTime(animation.duration())
    assert 12 <= canvas.zoom_percent <= 135
    assert preview.zoom_label.text() == f"Zoom: {canvas.zoom_percent}%"
    assert all(canvas.viewport().rect().contains(pin_position(canvas, endpoint))
               for endpoint in ("top.clk", "a.clk", "b.clk"))

    preview.fit_all_button.click()
    QTest.mouseDClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=pin_position(canvas, "b.enable"))
    animation.setCurrentTime(animation.duration())
    assert canvas.selected_endpoint == "b.enable"
    assert canvas.zoom_percent == 135


def test_drag_connect_gesture_and_helper_respect_opt_in(preview):
    canvas = preview.canvas
    requests = QSignalSpy(preview.connect_pins_requested)
    src, dst = "top.clk", "a.clk"
    start, finish = pin_position(canvas, src), pin_position(canvas, dst)
    assert not preview.drag_connect_check.isChecked()
    QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(canvas.viewport(), finish)
    assert canvas._preview is None
    QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=finish)
    canvas.trigger_pin_drag_connect(src, dst)
    assert requests.count() == 0

    preview.drag_connect_check.click()
    QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(canvas.viewport(), finish)
    assert canvas._preview is not None
    QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=finish)
    assert canvas._preview is None
    assert requests.count() == 1
    assert requests.at(0) == [src, dst]
    canvas.trigger_pin_drag_connect(src, dst)
    canvas.trigger_pin_drag_connect(src, src)
    canvas.trigger_pin_drag_connect(src, "unknown")
    assert requests.count() == 2
    assert requests.at(1) == [src, dst]


def test_exports_png_and_both_svg_renderers(preview, tmp_path, monkeypatch):
    canvas = preview.canvas
    exported = tmp_path / "schematic"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(exported), ""))
    preview.export_png_button.click()
    png = exported.with_suffix(".png")
    assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    image = QImage(str(png))
    assert not image.isNull()
    assert image.width() > canvas.viewport().width()
    assert image.pixelColor(0, 0) == canvas.scene().backgroundBrush().color()
    with pytest.raises(ValueError, match="scale"):
        canvas.export_png(png, scale=0)

    preview.export_svg_button.click()
    svg = exported.with_suffix(".svg")
    _check_svg(svg)
    monkeypatch.setattr(canvas, "_qt_svg", lambda source: None)
    fallback = canvas.export_svg(tmp_path / "fallback.svg")
    _check_svg(fallback)
    assert canvas.export_svg(tmp_path / "again.svg").read_bytes() == fallback.read_bytes()


def _check_svg(svg):
    assert svg.read_bytes().startswith(b"<svg")
    root = ET.parse(svg).getroot()
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    # Qt SVG emits separate text runs for glyphs drawn with fallback fonts.
    content = "".join("".join(element.itertext()) for element in root.iter("{http://www.w3.org/2000/svg}text"))
    for title in ("Top Inputs", "Decoder & Control", "Error Block", "Top Outputs"):
        assert title in content
    for label in ("src[3:0]", "sram (6)", "data[31:0]", "unused[?]", "1'b0"):
        assert label in content
    assert any(element.tag.endswith(("path", "polyline")) for element in root.iter())


def test_dialog_reapplies_theme_and_forwards_requests(app, graph):
    dialog = SchematicDialog(graph=graph)
    dialog.show()
    dialog.canvas.select_endpoint("top.clk")
    for palette in (LIGHT_PALETTE, DARK_PALETTE):
        dialog.reapply_theme(palette)
        assert dialog.canvas.scene().backgroundBrush().color() == QColor(palette.bg_window)
        assert dialog.canvas.selected_endpoint == "top.clk"
        assert dialog.canvas.pin_items["a.clk"]._ring.pen().color() == QColor(palette.status_connected)
        assert dialog.canvas.block_items["b"]._outline.pen().color() == QColor(palette.status_error)
    selected = QSignalSpy(dialog.pin_selected)
    connected = QSignalSpy(dialog.connect_pins_requested)
    refreshed = QSignalSpy(dialog.refresh_requested)
    bundled = QSignalSpy(dialog.bundle_mode_changed)
    dialog.canvas.select_endpoint("a.clk")
    dialog.preview.drag_connect_check.setChecked(True)
    dialog.canvas.trigger_pin_drag_connect("top.clk", "a.clk")
    dialog.preview.refresh_button.click()
    dialog.preview.bundle_buses_check.click()
    assert selected.at(0) == ["a.clk"]
    assert connected.at(0) == ["top.clk", "a.clk"]
    assert refreshed.count() == 1
    assert bundled.at(0) == [False]
    assert "Esc to close" in dialog.preview.legend_label.text()
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()


def test_project_path_lazily_loads_builder_and_rebuilds_graph(app, graph, monkeypatch):
    builder = ModuleType("rtl_studio.schematic.builder")
    calls = []

    def build_schematic_graph(project, *, bundle_buses):
        calls.append((project, bundle_buses))
        return FixtureGraph(graph.blocks, graph.wires, bundle_mode=bundle_buses)

    builder.build_schematic_graph = build_schematic_graph
    monkeypatch.setitem(sys.modules, builder.__name__, builder)
    project = object()
    dialog = SchematicDialog(graph=graph)
    assert calls == []
    dialog.set_project(project, bundle_buses=False)
    dialog.canvas.select_endpoint("top.clk")
    dialog.preview.bundle_buses_check.setChecked(True)
    dialog.preview.refresh_button.click()
    assert calls == [(project, False), (project, True), (project, True)]
    assert dialog.preview.graph.bundle_mode
    assert dialog.canvas.selected_endpoint == "top.clk"
