"""List project top ports and forward editing requests to the workbench."""

from collections import Counter

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QHBoxLayout, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from rtl_studio.core.models import PortDirection, make_top_ref
from rtl_studio.gui.i18n_panels import tr


class TopPortManagerWidget(QWidget):
    add_port_requested = Signal(str)
    edit_port_requested = Signal(str)
    remove_port_requested = Signal(str)
    move_port_requested = Signal(str, int)
    port_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.header = QLabel()
        self.summary = QLabel()
        layout.addWidget(self.header)
        layout.addWidget(self.summary)
        toolbar = QHBoxLayout()
        layout.addLayout(toolbar)
        self.add_button = QPushButton()
        self.add_inout_button = QPushButton()
        self.edit_button = QPushButton()
        self.remove_button = QPushButton()
        self.move_up_button = QPushButton()
        self.move_down_button = QPushButton()
        for button in (
            self.add_button, self.add_inout_button, self.edit_button, self.remove_button,
            self.move_up_button, self.move_down_button,
        ):
            toolbar.addWidget(button)
        toolbar.addStretch()

        self.table = QTableWidget(0, 8)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)

        self.add_button.clicked.connect(lambda: self.add_port_requested.emit("INPUT"))
        self.add_inout_button.clicked.connect(lambda: self.add_port_requested.emit("INOUT"))
        self.edit_button.clicked.connect(lambda: self._emit_for_port(self.edit_port_requested))
        self.table.cellDoubleClicked.connect(lambda *_: self._emit_for_port(self.edit_port_requested))
        self.remove_button.clicked.connect(lambda: self._emit_for_port(self.remove_port_requested))
        self.move_up_button.clicked.connect(lambda: self._emit_for_port(self.move_port_requested, -1))
        self.move_down_button.clicked.connect(lambda: self._emit_for_port(self.move_port_requested, 1))
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.apply_theme(None)
        self.refresh(None)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.header.setText(tr("TOP PORT MANAGER"))
        for button, text in (
            (self.add_button, "+ Add Top Port..."), (self.add_inout_button, "+ Top Inout..."),
            (self.edit_button, "Edit..."), (self.remove_button, "Remove"),
            (self.move_up_button, "Move Up"), (self.move_down_button, "Move Down"),
        ):
            button.setText(tr(text))
        self.table.setHorizontalHeaderLabels([
            "#", tr("Name"), tr("Direction"), tr("Width"), tr("Type"), "Signed",
            tr("Connections"), tr("Description"),
        ])
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 5)
            item.setText(tr("Yes" if item.data(Qt.ItemDataRole.UserRole) else "No"))
        self._update_summary()

    def selected_port(self) -> str | None:
        rows = self.table.selectionModel().selectedRows(1)
        return rows[0].data() if rows else None

    def _emit_for_port(self, signal, *args):
        if name := self.selected_port():
            signal.emit(name, *args)

    def _selection_changed(self):
        self._update_buttons()
        self._emit_for_port(self.port_selected)

    def _update_buttons(self):
        rows = self.table.selectionModel().selectedRows()
        row = rows[0].row() if rows else -1
        self.edit_button.setEnabled(row >= 0)
        self.remove_button.setEnabled(row >= 0)
        self.move_up_button.setEnabled(row > 0)
        self.move_down_button.setEnabled(0 <= row < self.table.rowCount() - 1)

    def refresh(self, project, select_port: str | None = None):
        previous_port = self.selected_port()
        target = previous_port if select_port is None else select_port
        vertical = self.table.verticalScrollBar()
        horizontal = self.table.horizontalScrollBar()
        scroll = vertical.value(), horizontal.value()
        ports = sorted(project.top_ports.values(), key=lambda port: port.order) if project else []
        self._directions = Counter(port.direction for port in ports)
        connections = Counter(
            ref for conn in project.connections.values() for ref in {conn.source, conn.destination}
        ) if project else Counter()

        with QSignalBlocker(self.table):
            self.table.clearSelection()
            self.table.setRowCount(len(ports))
            for row, port in enumerate(ports):
                values = (
                    str(row + 1), port.port_name, str(port.direction), str(port.width),
                    port.data_type, tr("Yes" if port.signed else "No"),
                    str(connections[make_top_ref(port.port_name)]), port.description,
                )
                for column, value in enumerate(values):
                    self.table.setItem(row, column, QTableWidgetItem(value))
                self.table.item(row, 5).setData(Qt.ItemDataRole.UserRole, port.signed)
                if port.port_name == target:
                    self.table.selectRow(row)
                    if select_port is not None and target != previous_port:
                        self.table.scrollToItem(self.table.item(row, 1))
            self.table.doItemsLayout()
            if select_port is None or target == previous_port:
                vertical.setValue(scroll[0])
            horizontal.setValue(scroll[1])
        self._update_summary()
        self._update_buttons()
        if select_port is not None and target != previous_port:
            self._emit_for_port(self.port_selected)

    def _update_summary(self):
        self.summary.setText(tr(
            "{total} ports · {inputs} input · {outputs} output · {inouts} inout",
            total=self.table.rowCount(), inputs=self._directions[PortDirection.INPUT],
            outputs=self._directions[PortDirection.OUTPUT], inouts=self._directions[PortDirection.INOUT],
        ))

    def apply_theme(self, palette):
        color = getattr(palette, "text_muted", getattr(palette, "muted", "#727681"))
        self.summary.setStyleSheet(f"color: {color};")
