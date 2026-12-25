"""Interactive graphics view for a laid-out schematic graph."""

from html import escape
from math import ceil, hypot, isfinite
from pathlib import Path
from xml.etree import ElementTree as ET

from PySide6.QtCore import (
    QBuffer, QEasingCurve, QIODevice, QPoint, QPointF, QRect, QRectF, QSize, Qt,
    QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPainterPathStroker,
    QPen, QPolygonF, QTransform,
)
from PySide6.QtWidgets import (
    QFrame, QGraphicsPathItem, QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsView,
)

from rtl_studio.gui.theme import current_palette


_MIN_ZOOM = 0.12
_MAX_ZOOM = 4.0
_MARGIN = 30
_DRAG_THRESHOLD = 3
_WIRE_COLORS = {
    "dark": ("#60a5fa", "#34d399", "#c084fc", "#22d3ee", "#f472b6", "#a3e635"),
    "light": ("#2563eb", "#047857", "#7e22ce", "#0e7490", "#be185d", "#4d7c0f"),
}


def _stroke(color, width, dashed=False):
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    if dashed:
        pen.setStyle(Qt.PenStyle.DashLine)
    return pen


def _path(points):
    path = QPainterPath()
    if points:
        path.moveTo(points[0])
        for point in points[1:]:
            path.lineTo(point)
    return path


def _rounded_rect(rect, radius):
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def _diamond(center, radius):
    x, y = center.x(), center.y()
    path = QPainterPath()
    path.addPolygon(QPolygonF([
        QPointF(x, y - radius), QPointF(x + radius, y),
        QPointF(x, y + radius), QPointF(x - radius, y),
    ]))
    path.closeSubpath()
    return path


def _circle(center, radius):
    path = QPainterPath()
    path.addEllipse(center, radius, radius)
    return path


def _shape(parent, path, *, fill=None, pen=None):
    item = QGraphicsPathItem(path, parent)
    item.setPen(pen if pen is not None else QPen(Qt.PenStyle.NoPen))
    if fill is not None:
        item.setBrush(QColor(fill))
    return item


def _text(parent, value, color, size, *, bold=False):
    item = QGraphicsSimpleTextItem(value, parent)
    font = QFont()
    font.setPixelSize(size)
    font.setBold(bold)
    item.setFont(font)
    item.setBrush(QColor(color))
    return item


def _tag(parent, value, background, color):
    label = _text(parent, value, color, 10, bold=True)
    bounds = label.boundingRect()
    bounds.adjust(-5, -2, 5, 2)
    pill = _shape(parent, _rounded_rect(bounds, bounds.height() / 2), fill=background)
    label.setParentItem(pill)
    return pill


def _pin_color(pin, palette):
    return {
        "INPUT": palette.accent,
        "OUTPUT": palette.status_connected,
        "INOUT": palette.status_inout,
    }[pin.direction]


class _BlockItem(QGraphicsPathItem):
    def __init__(self, block, palette):
        rect = QRectF(0, 0, block.width, block.height)
        body = _rounded_rect(rect, 8)
        super().__init__(body)
        self.setPos(block.x, block.y)
        self.setZValue(1)
        self.setBrush(QColor(palette.bg_panel))
        self._border = palette.status_error if block.is_error else palette.border
        self._highlight = palette.status_error if block.is_error else palette.accent

        header_height = 41 if block.subtitle else 28
        header = QPainterPath()
        header.addRect(QRectF(0, 0, block.width, min(block.height, header_height)))
        header_color = palette.banner_error_bg if block.is_error else palette.bg_header
        _shape(self, body.intersected(header), fill=header_color)
        title_color = palette.status_error if block.is_error else palette.text_primary
        self._heading(block.title, title_color, 13, 5, bold=True)
        if block.subtitle:
            subtitle_color = palette.status_error if block.is_error else palette.text_secondary
            self._heading(block.subtitle, subtitle_color, 11, 22)
        self._outline = _shape(self, body)
        self.setPen(QPen(Qt.PenStyle.NoPen))
        self.set_highlighted(False)

    def _heading(self, value, color, size, y, *, bold=False):
        label = _text(self, value, color, size, bold=bold)
        max_width = max(1, int(self.boundingRect().width() - 20))
        if label.boundingRect().width() > max_width:
            label.setText(QFontMetricsF(label.font()).elidedText(value, Qt.TextElideMode.ElideRight, max_width))
            label.setToolTip(value)
        label.setPos(10, y)

    def set_highlighted(self, highlighted):
        self._outline.setPen(_stroke(self._highlight if highlighted else self._border, 2.4 if highlighted else 1.2))


class _PinItem(QGraphicsPathItem):
    def __init__(self, pin, block_item, palette):
        super().__init__(_circle(QPointF(), 9), block_item)
        self.endpoint = pin.endpoint
        self.setPos(block_item.mapFromScene(QPointF(pin.x, pin.y)))
        self.setPen(QPen(Qt.PenStyle.NoPen))
        self.setZValue(2)
        tooltip = pin.tooltip
        if tooltip and not tooltip.lstrip().startswith("<"):
            tooltip = f'<div style="white-space:pre">{escape(tooltip)}</div>'
        self.setToolTip(tooltip)
        color = palette.status_warning if pin.tie_off else _pin_color(pin, palette)
        self._glow = _shape(self, _circle(QPointF(), 9))
        self._ring = _shape(self, _circle(QPointF(), 6.5))
        self._accent = palette.accent_hover
        self._peer = palette.status_connected

        if pin.tie_off:
            _shape(self, _diamond(QPointF(), 4.5), fill=color)
        else:
            _shape(self, _circle(QPointF(), 3.7), fill=color if pin.connected else palette.bg_panel,
                   pen=_stroke(color, 1.5))

        text_color = palette.status_warning if pin.width is None else palette.text_secondary
        label = _text(self, pin.display_label, text_color, 11)
        label.setToolTip(tooltip)
        bounds = label.boundingRect()
        x = 12 if pin.side == "left" else -12 - bounds.width()
        label.setPos(x, -bounds.height() / 2)
        if pin.tie_off:
            pill = _tag(self, str(pin.tie_off), palette.banner_warn_bg, palette.status_warning)
            pill_bounds = pill.boundingRect()
            pill_x = x + bounds.width() + 8 if pin.side == "left" else x - pill_bounds.width()
            pill.setPos(pill_x, -pill_bounds.center().y())

        self.set_highlight(None)

    def set_highlight(self, role):
        for ring in (self._glow, self._ring):
            ring.setVisible(role is not None)
        if role is not None:
            color = QColor(self._accent if role == "selected" else self._peer)
            self._ring.setPen(_stroke(color, 1.5))
            color.setAlpha(125)
            self._glow.setPen(_stroke(color, 2))


class _WireItem(QGraphicsPathItem):
    def __init__(self, wire, palette):
        points = [QPointF(x, y) for x, y in wire.points]
        route = _path(points)
        super().__init__(route)
        self.endpoint = wire.source
        self.setToolTip(", ".join(wire.bundle_nets) if wire.is_bundle and wire.bundle_nets else wire.net_name)
        colors = _WIRE_COLORS.get(palette.mode, _WIRE_COLORS["dark"])
        color = palette.status_stale if wire.is_stale else colors[wire.color_index % len(colors)]
        width = 5 if wire.is_bundle else 2
        self.setPen(_stroke(color, width, wire.is_stale))

        self._halo = _shape(self, route, pen=_stroke(palette.bg_window, width + 6))
        self._halo.setFlag(self.GraphicsItemFlag.ItemStacksBehindParent)
        self._mapping = None
        length = route.length()
        if length:
            midpoint = route.pointAtPercent(route.percentAtLength(length / 2))
            if wire.is_inout:
                _shape(self, _diamond(midpoint, 5), fill=color)
            else:
                self._arrow(points, color)
            if wire.is_bundle:
                bundle_suffix = f" ({wire.bundle_count} signals)"
                bundle_name = (wire.mapping_label.removesuffix(bundle_suffix)
                               if wire.mapping_label.endswith(bundle_suffix) else wire.net_name)
                badge = _tag(self, f"{bundle_name} ({wire.bundle_count})", palette.bg_header, color)
                badge.setPos(midpoint.x() - badge.boundingRect().center().x(), midpoint.y() - 15)
            if wire.mapping_label:
                self._mapping = _tag(self, wire.mapping_label, palette.banner_warn_bg, palette.status_warning)
                self._mapping.setPos(
                    midpoint.x() - self._mapping.boundingRect().center().x(), midpoint.y() + 8,
                )
        self.set_highlighted(False, False)

    def _arrow(self, points, color):
        end = points[-1]
        previous = next(point for point in reversed(points[:-1]) if point != end)
        vector = end - previous
        unit = vector / hypot(vector.x(), vector.y())
        base = end - unit * 8
        normal = QPointF(-unit.y(), unit.x()) * 4.5
        arrow = QPainterPath()
        arrow.addPolygon(QPolygonF([end, base + normal, base - normal]))
        arrow.closeSubpath()
        _shape(self, arrow, fill=color)

    def boundingRect(self):
        return super().boundingRect().adjusted(-5, -5, 5, 5)

    def shape(self):
        stroker = QPainterPathStroker()
        stroker.setWidth(max(10, self.pen().widthF()))
        return stroker.createStroke(self.path())

    def set_highlighted(self, highlighted, dimmed):
        self._halo.setVisible(highlighted)
        if self._mapping is not None:
            self._mapping.setVisible(not dimmed)
        self.setZValue(4 if highlighted else 0)
        self.setOpacity(0.24 if dimmed else 1)


class SchematicCanvasView(QGraphicsView):
    """Render schematic graph geometry and emit requests for pin gestures."""

    selection_changed = Signal(str)
    zoom_changed = Signal(int)
    connect_pins_requested = Signal(str, str)

    def __init__(self, graph=None, parent=None):
        super().__init__(parent)
        self._content_rect = QRectF()
        self.setScene(QGraphicsScene(self))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setTransformationAnchor(self.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(self.ViewportAnchor.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.graph = None
        self.selected_endpoint = None
        self.block_items: dict[str, _BlockItem] = {}
        self.pin_items: dict[str, _PinItem] = {}
        self.wire_items: dict[str, _WireItem] = {}
        self._palette = current_palette()
        self._dim_unrelated = True
        self._drag_connect_enabled = False
        self._press_pos = None
        self._last_pos = None
        self._press_button = None
        self._pressed_item = None
        self._dragged = False
        self._preview = None
        self._fit_on_show = False
        self._focus_animation = QVariantAnimation(self)
        self._focus_animation.setStartValue(0.0)
        self._focus_animation.setEndValue(1.0)
        self._focus_animation.setDuration(180)
        self._focus_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._focus_animation.valueChanged.connect(self._animate_focus)
        self.set_graph(graph)

    @property
    def zoom_percent(self):
        return round(self.transform().m11() * 100)

    def set_graph(self, graph):
        self._focus_animation.stop()
        self.graph = graph
        previous = self.selected_endpoint
        if graph is None or previous not in graph.pins_by_endpoint:
            self.selected_endpoint = None
        self._populate()
        self.fit_all()
        self._fit_on_show = not self.isVisible()
        if previous != self.selected_endpoint:
            self.selection_changed.emit("")

    def apply_theme(self, palette=None):
        self._palette = palette if palette is not None else current_palette()
        self._populate()
        self.viewport().update()

    def _populate(self):
        self._reset_gesture()
        scene = self.scene()
        self.block_items.clear()
        self.pin_items.clear()
        self.wire_items.clear()
        scene.clear()
        scene.setBackgroundBrush(QColor(self._palette.bg_window))
        if self.graph is not None:
            for wire in self.graph.wires:
                item = _WireItem(wire, self._palette)
                scene.addItem(item)
                self.wire_items[wire.wire_id] = item
            for block in self.graph.blocks:
                item = _BlockItem(block, self._palette)
                scene.addItem(item)
                self.block_items[block.block_id] = item
                for pin in block.pins:
                    self.pin_items[pin.endpoint] = _PinItem(pin, item, self._palette)
        self._content_rect = scene.itemsBoundingRect()
        scene.setSceneRect(self._content_rect)
        self._update_scroll_bounds()
        self._update_highlights()

    def select_endpoint(self, endpoint: str | None):
        if endpoint not in self.pin_items:
            endpoint = None
        if endpoint == self.selected_endpoint:
            return
        self._focus_animation.stop()
        self.selected_endpoint = endpoint
        self._update_highlights()
        self.selection_changed.emit(endpoint or "")

    def set_dim_unrelated(self, enabled: bool):
        self._dim_unrelated = enabled
        self._update_highlights()

    def _update_highlights(self):
        endpoint = self.selected_endpoint
        dim = self._dim_unrelated and endpoint is not None
        peers = set()
        wires = set()
        blocks = set()
        if endpoint is not None:
            peers = set(self.graph.net_peers(endpoint)) - {endpoint}
            wires = {wire.wire_id for wire in self.graph.net_wires(endpoint)}
            blocks = set(self.graph.block_ids_for_endpoint(endpoint))
            blocks.update(self.graph.pins_by_endpoint[pin].owner_id
                          for pin in peers | {endpoint} if pin in self.graph.pins_by_endpoint)
        for block_id, item in self.block_items.items():
            related = block_id in blocks
            item.set_highlighted(related)
            item.setOpacity(0.38 if dim and not related else 1)
        for pin_id, item in self.pin_items.items():
            role = "selected" if pin_id == endpoint else "peer" if pin_id in peers else None
            item.set_highlight(role)
            # A dimmed parent already dims its pins.
            item.setOpacity(0.38 if dim and role is None and item.parentItem().opacity() == 1 else 1)
        for wire_id, item in self.wire_items.items():
            related = wire_id in wires
            item.set_highlighted(related, dim and not related)

    def set_drag_connect_enabled(self, enabled: bool):
        self._drag_connect_enabled = enabled
        if not enabled:
            self._preview = None
            self.viewport().update()

    def trigger_pin_drag_connect(self, src_endpoint: str, dst_endpoint: str):
        if (self._drag_connect_enabled and src_endpoint != dst_endpoint
                and src_endpoint in self.pin_items and dst_endpoint in self.pin_items):
            self.connect_pins_requested.emit(src_endpoint, dst_endpoint)

    def _update_scroll_bounds(self):
        # Leave room to keep the cursor anchor and to center a pin at any zoom.
        viewport = self.viewport().size()
        x = viewport.width() / _MIN_ZOOM
        y = viewport.height() / _MIN_ZOOM
        self.setSceneRect(self._content_rect.adjusted(-x, -y, x, y))

    def showEvent(self, event):
        super().showEvent(event)
        if self._fit_on_show:
            self._fit_on_show = False
            self.fit_all()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_scroll_bounds()

    def _set_zoom(self, zoom, *, center=None, anchor=None):
        previous = self.zoom_percent
        zoom = min(_MAX_ZOOM, max(_MIN_ZOOM, zoom))
        if center is None:
            center = self.mapToScene(self.viewport().rect().center())
        if anchor is not None:
            anchor_scene = self.mapToScene(anchor)
            center = anchor_scene + (center - anchor_scene) * (self.transform().m11() / zoom)
        if self.transform().m11() != zoom:
            self.setTransform(QTransform.fromScale(zoom, zoom))
        self.centerOn(center)
        if self.zoom_percent != previous:
            self.zoom_changed.emit(self.zoom_percent)

    def _zoom_by(self, factor, anchor=None):
        self._focus_animation.stop()
        current = self.transform().m11()
        zoom = min(_MAX_ZOOM, max(_MIN_ZOOM, current * factor))
        if zoom != current:
            self._set_zoom(zoom, anchor=anchor)

    def zoom_in(self):
        self._zoom_by(1.2)

    def zoom_out(self):
        self._zoom_by(1 / 1.2)

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if delta:
            self._zoom_by(1.15 if delta > 0 else 1 / 1.15, event.position().toPoint())
            event.accept()
        else:
            super().wheelEvent(event)

    def _fit_zoom(self, rect, maximum):
        width = max(1, self.viewport().width() - 2 * _MARGIN)
        height = max(1, self.viewport().height() - 2 * _MARGIN)
        return max(_MIN_ZOOM, min(maximum, width / max(1, rect.width()), height / max(1, rect.height())))

    def fit_all(self):
        self._focus_animation.stop()
        self._set_zoom(self._fit_zoom(self._content_rect, 1.0), center=self._content_rect.center())

    def focus_selection(self):
        if self.selected_endpoint is None:
            return
        endpoint = self.selected_endpoint
        rect = self.pin_items[endpoint].sceneBoundingRect()
        for peer in self.graph.net_peers(endpoint):
            if peer in self.pin_items:
                rect = rect.united(self.pin_items[peer].sceneBoundingRect())
        self._focus_animation.stop()
        self._focus_start = self.mapToScene(self.viewport().rect().center())
        self._focus_end = rect.center()
        self._focus_zoom_start = self.transform().m11()
        self._focus_zoom_end = self._fit_zoom(rect, 1.35)
        self._focus_animation.start()

    def _animate_focus(self, progress):
        center = self._focus_start + (self._focus_end - self._focus_start) * progress
        zoom = self._focus_zoom_start + (self._focus_zoom_end - self._focus_zoom_start) * progress
        self._set_zoom(zoom, center=center)

    def _pin_at(self, pos):
        # A viewport-space tolerance keeps pin targets usable in a zoomed-out graph.
        exact = self._pin_candidates(self.items(pos))
        candidates = exact or self._pin_candidates(self.items(QRect(pos.x() - 4, pos.y() - 4, 9, 9)))
        return min(candidates, key=lambda item: (self.mapFromScene(item.scenePos()) - pos).manhattanLength(),
                   default=None)

    @staticmethod
    def _pin_candidates(items):
        pins = []
        for item in items:
            while item is not None:
                if isinstance(item, _PinItem):
                    pins.append(item)
                    break
                item = item.parentItem()
        return pins

    def _target_at(self, pos):
        pin = self._pin_at(pos)
        if pin is not None:
            return pin
        for item in self.items(pos):
            while item.parentItem() is not None:
                item = item.parentItem()
            if isinstance(item, (_BlockItem, _WireItem)):
                return item
        return None

    def mousePressEvent(self, event):
        if self._press_button is not None:
            event.accept()
            return
        if event.button() not in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            super().mousePressEvent(event)
            return
        self._focus_animation.stop()
        self._press_button = event.button()
        self._press_pos = self._last_pos = event.position().toPoint()
        if self._press_button == Qt.MouseButton.LeftButton:
            self._pressed_item = self._target_at(self._press_pos)
        event.accept()

    def _move_gesture(self, pos: QPoint):
        delta = pos - self._last_pos
        if not self._dragged:
            if QPoint.dotProduct(delta, delta) <= _DRAG_THRESHOLD**2:
                return
            self._dragged = True
        self._last_pos = pos
        if self._press_button == Qt.MouseButton.MiddleButton or self._pressed_item is None:
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            horizontal = self.horizontalScrollBar()
            vertical = self.verticalScrollBar()
            horizontal.setValue(horizontal.value() - delta.x())
            vertical.setValue(vertical.value() - delta.y())
        elif self._drag_connect_enabled and isinstance(self._pressed_item, _PinItem):
            source = self._pressed_item.scenePos()
            target_pin = self._pin_at(pos)
            target = target_pin.scenePos() if target_pin is not None else self.mapToScene(pos)
            mid_x = (source.x() + target.x()) / 2
            self._preview = _path([source, QPointF(mid_x, source.y()), QPointF(mid_x, target.y()), target])
            self.viewport().update()

    def mouseMoveEvent(self, event):
        if self._press_button is None:
            super().mouseMoveEvent(event)
            return
        self._move_gesture(event.position().toPoint())
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != self._press_button:
            super().mouseReleaseEvent(event)
            return
        pos = event.position().toPoint()
        self._move_gesture(pos)
        item = self._pressed_item
        click = not self._dragged and self._press_button == Qt.MouseButton.LeftButton
        target = self._pin_at(pos) if self._preview is not None else None
        source = item.endpoint if isinstance(item, (_PinItem, _WireItem)) else None
        empty = item is None
        self._reset_gesture()
        if target is not None and source is not None:
            self.trigger_pin_drag_connect(source, target.endpoint)
        elif click and (source is not None or empty):
            self.select_endpoint(source)
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pin = self._pin_at(event.position().toPoint())
            if pin is not None:
                self._reset_gesture()
                self.select_endpoint(pin.endpoint)
                self.focus_selection()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def _reset_gesture(self):
        self._press_button = self._pressed_item = self._preview = None
        self._dragged = False
        self.viewport().unsetCursor()
        self.viewport().update()

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        if self._preview is not None:
            pen = _stroke(self._palette.accent_hover, 2, dashed=True)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawPath(self._preview)

    def _export_rect(self):
        return self._content_rect.adjusted(-_MARGIN, -_MARGIN, _MARGIN, _MARGIN)

    def export_png(self, path: str | Path, *, scale: float = 2.0) -> Path:
        if not isfinite(scale) or scale <= 0:
            raise ValueError("PNG scale must be positive and finite.")
        path = Path(path)
        source = self._export_rect()
        pixel_width = max(1, source.width() * scale)
        pixel_height = max(1, source.height() * scale)
        if pixel_width * pixel_height * 4 > 2**31 - 1:
            raise OSError("The schematic is too large to render as a PNG at this scale.")
        width = ceil(pixel_width)
        height = ceil(pixel_height)
        if width * height * 4 > 2**31 - 1:
            raise OSError("The schematic is too large to render as a PNG at this scale.")
        image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        if image.isNull():
            raise OSError("Could not allocate the schematic PNG image.")
        image.fill(QColor(self._palette.bg_window))
        painter = QPainter(image)
        try:
            painter.setRenderHints(self.renderHints())
            self.scene().render(painter, QRectF(0, 0, width, height), source)
        finally:
            painter.end()
        if not image.save(str(path), "PNG"):
            raise OSError(f"Could not save PNG to {path}")
        return path

    def export_svg(self, path: str | Path) -> Path:
        path = Path(path)
        source = self._export_rect()
        data = self._qt_svg(source)
        path.write_bytes(data if data is not None else self._vector_svg(source))
        return path

    def _qt_svg(self, source):
        try:
            from PySide6.QtSvg import QSvgGenerator
        except ImportError:
            return None

        buffer = QBuffer()
        if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
            return None
        size = QSize(ceil(source.width()), ceil(source.height()))
        target = QRectF(0, 0, size.width(), size.height())
        generator = QSvgGenerator()
        generator.setOutputDevice(buffer)
        generator.setSize(size)
        generator.setViewBox(target)
        generator.setTitle("RTL Schematic")
        painter = QPainter(generator)
        if not painter.isActive():
            return None
        try:
            painter.setRenderHints(self.renderHints())
            self.scene().render(painter, target, source)
        finally:
            painter.end()
        data = bytes(buffer.data())
        svg_start = data.find(b"<svg")
        return data[svg_start:] if svg_start >= 0 else None

    def _vector_svg(self, source):
        # The scene contains the graph's vector primitives in their paint order.
        # Serializing those primitives keeps fallback geometry and current styling in sync.
        root = ET.Element("svg", {
            "xmlns": "http://www.w3.org/2000/svg",
            "viewBox": _svg_numbers(source.x(), source.y(), source.width(), source.height()),
            "width": str(ceil(source.width())),
            "height": str(ceil(source.height())),
        })
        ET.SubElement(root, "rect", {
            "x": _svg_numbers(source.x()), "y": _svg_numbers(source.y()),
            "width": _svg_numbers(source.width()), "height": _svg_numbers(source.height()),
            "fill": QColor(self._palette.bg_window).name(),
        })
        for item in self.scene().items(Qt.SortOrder.AscendingOrder):
            if not item.isVisible():
                continue
            opacity = {"opacity": _svg_numbers(item.effectiveOpacity())}
            if isinstance(item, QGraphicsSimpleTextItem):
                font = item.font()
                pos = item.scenePos()
                ET.SubElement(root, "text", {
                    **opacity, "x": _svg_numbers(pos.x()),
                    "y": _svg_numbers(pos.y() + QFontMetricsF(font).ascent()),
                    "font-family": font.family(), "font-size": str(font.pixelSize()),
                    "font-weight": "bold" if font.bold() else "normal",
                    **_svg_brush(item.brush(), "fill"),
                }).text = item.text()
            elif isinstance(item, QGraphicsPathItem):
                pen = item.pen()
                fill = _svg_brush(item.brush(), "fill")
                if pen.style() == Qt.PenStyle.NoPen and fill["fill"] == "none":
                    continue
                stroke = {
                    **_svg_brush(pen.brush(), "stroke"), "stroke-width": _svg_numbers(pen.widthF()),
                    "stroke-linecap": "round", "stroke-linejoin": "round",
                } if pen.style() != Qt.PenStyle.NoPen else {}
                if pen.style() == Qt.PenStyle.DashLine:
                    stroke["stroke-dasharray"] = _svg_numbers(*(part * pen.widthF() for part in pen.dashPattern()))
                ET.SubElement(root, "path", {
                    **opacity, **fill, **stroke, "d": _svg_path(item.mapToScene(item.path())),
                })
        return ET.tostring(root, encoding="utf-8")


def _svg_numbers(*numbers):
    return " ".join(f"{number:.6g}" for number in numbers)


def _svg_brush(brush, attribute):
    if brush.style() == Qt.BrushStyle.NoBrush:
        return {attribute: "none"}
    color = brush.color()
    attrs = {attribute: color.name()}
    if color.alpha() != 255:
        attrs[f"{attribute}-opacity"] = _svg_numbers(color.alphaF())
    return attrs


def _svg_path(path):
    commands = []
    index = 0
    while index < path.elementCount():
        element = path.elementAt(index)
        if element.isCurveTo():
            second, end = path.elementAt(index + 1), path.elementAt(index + 2)
            commands.append("C" + _svg_numbers(element.x, element.y, second.x, second.y, end.x, end.y))
            index += 3
        else:
            command = "M" if element.isMoveTo() else "L"
            commands.append(command + _svg_numbers(element.x, element.y))
            index += 1
    return " ".join(commands)
