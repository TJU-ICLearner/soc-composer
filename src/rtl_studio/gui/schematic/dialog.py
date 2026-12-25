"""Reusable schematic preview and its standalone dialog."""

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QVBoxLayout, QWidget,
)

from rtl_studio.gui.i18n_panels import tr
from rtl_studio.gui.theme import build_stylesheet, current_palette

from .canvas import SchematicCanvasView


_EMPTY_SUMMARY = "No modules or top-level ports to preview. Add instances / top ports first."


class SchematicPreviewWidget(QWidget):
    """Host a schematic graph in a dock or dialog and forward editing requests."""

    connect_pins_requested = Signal(str, str)
    pin_selected = Signal(str)
    refresh_requested = Signal()
    bundle_mode_changed = Signal(bool)
    close_requested = Signal()

    def __init__(self, project=None, parent=None, *, graph=None):
        super().__init__(parent)
        self._project = None
        self.graph = None
        self.canvas = SchematicCanvasView(parent=self)
        self.title_label = QLabel()
        self.title_label.setObjectName("schematicTitle")
        self.summary_label = QLabel()
        self.summary_label.setTextFormat(Qt.TextFormat.PlainText)
        self.summary_label.setWordWrap(True)
        self.zoom_label = QLabel()
        self.detail_label = QLabel()
        self.peers_label = QLabel()
        for label in (self.detail_label, self.peers_label):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            label.setWordWrap(True)
        self.legend_label = QLabel()
        self.legend_label.setWordWrap(True)

        self.zoom_in_button = self._button(self.canvas.zoom_in)
        self.zoom_out_button = self._button(self.canvas.zoom_out)
        self.fit_all_button = self._button(self.canvas.fit_all)
        self.focus_net_button = self._button(self.canvas.focus_selection)
        self.clear_highlight_button = self._button(lambda: self.canvas.select_endpoint(None))
        self.refresh_button = self._button(self._refresh)
        self.export_svg_button = self._button(lambda: self._export("svg"))
        self.export_png_button = self._button(lambda: self._export("png"))
        self.close_button = self._button(self.close_requested.emit)
        self.close_button.hide()

        self.dim_unrelated_check = QCheckBox()
        self.dim_unrelated_check.setChecked(True)
        self.dim_unrelated_check.toggled.connect(self.canvas.set_dim_unrelated)
        self.bundle_buses_check = QCheckBox()
        self.bundle_buses_check.toggled.connect(self._toggle_bundles)
        self.drag_connect_check = QCheckBox()
        self.drag_connect_check.toggled.connect(self.canvas.set_drag_connect_enabled)

        layout = QVBoxLayout(self)
        layout.addWidget(self.title_label)
        layout.addWidget(self.summary_label)
        navigation = QHBoxLayout()
        for widget in (self.zoom_in_button, self.zoom_out_button, self.fit_all_button,
                       self.focus_net_button, self.clear_highlight_button, self.refresh_button):
            navigation.addWidget(widget)
        navigation.addStretch()
        navigation.addWidget(self.zoom_label)
        layout.addLayout(navigation)
        options = QHBoxLayout()
        for widget in (self.dim_unrelated_check, self.bundle_buses_check, self.drag_connect_check):
            options.addWidget(widget)
        options.addStretch()
        options.addWidget(self.export_svg_button)
        options.addWidget(self.export_png_button)
        layout.addLayout(options)
        layout.addWidget(self.canvas, stretch=1)
        layout.addWidget(self.detail_label)
        layout.addWidget(self.peers_label)
        footer = QHBoxLayout()
        footer.addWidget(self.legend_label, stretch=1)
        footer.addWidget(self.close_button)
        layout.addLayout(footer)

        self._fit_shortcut = QShortcut(QKeySequence("Ctrl+0"), self)
        self._fit_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._fit_shortcut.activated.connect(self.canvas.fit_all)
        self.canvas.selection_changed.connect(self._selection_changed)
        self.canvas.zoom_changed.connect(self._update_zoom)
        self.canvas.connect_pins_requested.connect(self.connect_pins_requested)
        self.reapply_theme()
        if graph is not None or project is None:
            self.set_graph(graph)
        else:
            self.set_project(project)
        self.retranslate_ui()

    def retranslate_ui(self):
        for widget, text in (
            (self.title_label, "PIN CONNECTION PREVIEW"), (self.zoom_in_button, "Zoom In +"),
            (self.zoom_out_button, "Zoom Out −"), (self.fit_all_button, "Fit All"),
            (self.focus_net_button, "Focus Net"), (self.clear_highlight_button, "Clear Highlight"),
            (self.refresh_button, "Refresh"), (self.export_svg_button, "Export SVG..."),
            (self.export_png_button, "Export PNG..."), (self.close_button, "Close"),
            (self.dim_unrelated_check, "Dim unrelated"), (self.bundle_buses_check, "Bundle buses"),
            (self.drag_connect_check, "Drag Connect"),
        ):
            widget.setText(tr(text))
        self.drag_connect_check.setToolTip(tr("Drag from one pin to another to request a connection."))
        self._update_zoom(self.canvas.zoom_percent)
        self._update_summary()
        self._update_selection_details(self.canvas.selected_endpoint)
        self._update_legend()

    def _button(self, action):
        button = QPushButton()
        button.setAutoDefault(False)
        button.clicked.connect(action)
        return button

    def set_graph(self, graph):
        """Display a prebuilt graph. The caller handles subsequent rebuilds."""
        self._project = None
        self._display_graph(graph)

    def set_project(self, project, *, bundle_buses=None):
        """Build and display a graph, retaining the project for Refresh and bundling."""
        if bundle_buses is None:
            bundle_buses = self.bundle_buses_check.isChecked()
        graph = None
        if project is not None:
            from rtl_studio.schematic.builder import build_schematic_graph

            graph = build_schematic_graph(project, bundle_buses=bundle_buses)
        self._project = project
        self._display_graph(graph)

    def _display_graph(self, graph):
        self.graph = graph
        self._update_summary()
        if graph is not None:
            with QSignalBlocker(self.bundle_buses_check):
                self.bundle_buses_check.setChecked(graph.bundle_mode)
        self.canvas.set_graph(graph)
        self._update_selection_details(self.canvas.selected_endpoint)

    def _update_summary(self):
        graph = self.graph
        self.summary_label.setText(graph.summary() if graph is not None and graph.blocks else tr(_EMPTY_SUMMARY))

    def _update_zoom(self, percent):
        self.zoom_label.setText(tr("Zoom: {pct}%", pct=percent))

    def _toggle_bundles(self, enabled):
        if self._project is not None:
            self.set_project(self._project, bundle_buses=enabled)
        self.bundle_mode_changed.emit(enabled)

    def _refresh(self):
        if self._project is not None:
            self.set_project(self._project)
        self.refresh_requested.emit()

    def _selection_changed(self, endpoint):
        self._update_selection_details(endpoint)
        self.pin_selected.emit(endpoint)

    def _update_selection_details(self, endpoint):
        self.focus_net_button.setEnabled(bool(endpoint))
        self.clear_highlight_button.setEnabled(bool(endpoint))
        if not endpoint:
            self.detail_label.setText(tr("Select a pin or wire to inspect its connections."))
            self.peers_label.setText(tr("Peers ({count}): {peers}", count=0, peers="—"))
            return

        pin = self.graph.pins_by_endpoint[endpoint]
        wires = self.graph.net_wires(endpoint)
        peers = sorted(set(self.graph.net_peers(endpoint)) - {endpoint})
        width = tr("{width} bit", width=pin.width if pin.width is not None else "?")
        if pin.tie_off:
            status, connection = "TIE-OFF", f"Tie-off: {pin.tie_off}"
        else:
            status = "STALE" if pin.stale else "CONNECTED" if pin.connected else "UNCONNECTED"
            if wires:
                names = sorted({wire.net_name for wire in wires})
                connection = tr(
                    "Net: {names} ({count} wire)" if len(wires) == 1 else "Net: {names} ({count} wires)",
                    names=", ".join(names), count=len(wires),
                )
            else:
                connection = tr("No connection")
        self.detail_label.setText(f"{endpoint} ({pin.direction}, {width}, {status}) · {connection}")
        self.peers_label.setText(tr("Peers ({count}): {peers}", count=len(peers), peers=", ".join(peers) or "—"))

    def reapply_theme(self, palette=None):
        palette = palette if palette is not None else current_palette()
        self._legend_palette = palette
        self.setStyleSheet(build_stylesheet(palette) + f"""
            QLabel {{ color: {palette.text_secondary}; }}
            QLabel#schematicTitle {{ color: {palette.text_primary}; font-weight: 700; }}
            QCheckBox {{ color: {palette.text_primary}; }}
        """)
        self._update_legend()
        self.canvas.apply_theme(palette)

    def _update_legend(self):
        palette = self._legend_palette
        indicators = (
            ("●", "Input", palette.accent), ("●", "Output", palette.status_connected),
            ("●", "Inout", palette.status_inout), ("○", tr("Unconnected"), palette.text_secondary),
            ("◆", "Tie-off", palette.status_warning), ("┄", "Stale", palette.status_stale),
            ("◎", tr("Selected"), palette.accent_hover), ("◎", tr("Peer"), palette.status_connected),
            ("━", "Bundle", palette.accent),
        )
        legend = " &nbsp; ".join(
            f'<span style="color:{color}">{symbol}</span>&nbsp;{label}'
            for symbol, label, color in indicators
        )
        hints = tr(
            "Wheel to zoom · Drag background or middle button to pan · Double-click pin to focus · Ctrl+0 to fit"
        )
        if not self.close_button.isHidden():
            hints += tr(" · Esc to close")
        self.legend_label.setText(f"{legend}<br>{hints}")

    def _export(self, extension):
        format_name = extension.upper()
        title = tr("Export {format_name}", format_name=format_name)
        filename, _ = QFileDialog.getSaveFileName(
            self, title, f"schematic.{extension}", f"{format_name} (*.{extension})",
        )
        if not filename:
            return
        path = Path(filename)
        if not path.suffix:
            path = path.with_suffix(f".{extension}")
        try:
            if extension == "svg":
                self.canvas.export_svg(path)
            else:
                self.canvas.export_png(path)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, title, str(error))


class SchematicDialog(QDialog):
    """Standalone schematic preview that can be shown or executed modally."""

    connect_pins_requested = Signal(str, str)
    pin_selected = Signal(str)
    refresh_requested = Signal()
    bundle_mode_changed = Signal(bool)

    def __init__(self, project=None, parent=None, *, graph=None):
        super().__init__(parent)
        self.resize(1380, 880)
        self.setMinimumSize(980, 620)
        self.preview = SchematicPreviewWidget(project, self, graph=graph)
        self.preview.close_button.show()
        self.preview.close_requested.connect(self.close)
        self.preview.connect_pins_requested.connect(self.connect_pins_requested)
        self.preview.pin_selected.connect(self.pin_selected)
        self.preview.refresh_requested.connect(self.refresh_requested)
        self.preview.bundle_mode_changed.connect(self.bundle_mode_changed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.preview)
        self.reapply_theme()
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(tr("Schematic Preview"))
        self.preview.retranslate_ui()

    @property
    def canvas(self):
        return self.preview.canvas

    def set_graph(self, graph):
        self.preview.set_graph(graph)

    def set_project(self, project, *, bundle_buses=None):
        self.preview.set_project(project, bundle_buses=bundle_buses)

    def reapply_theme(self, palette=None):
        palette = palette if palette is not None else current_palette()
        self.setStyleSheet(f"SchematicDialog {{ background: {palette.bg_window}; }}")
        self.preview.reapply_theme(palette)
