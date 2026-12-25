"""Display recent project log entries with severity filtering."""

from collections import deque
from collections.abc import Mapping
from datetime import datetime

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHeaderView, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from rtl_studio.gui.i18n_panels import tr


class MessageLogWidget(QWidget):
    MAX_ENTRIES = 2000

    def __init__(self, parent=None):
        super().__init__(parent)
        self._project = None
        self._entries = deque(maxlen=self.MAX_ENTRIES)
        layout = QVBoxLayout(self)
        self.header = QLabel()
        layout.addWidget(self.header)

        toolbar = QHBoxLayout()
        layout.addLayout(toolbar)
        self.level_combo = QComboBox()
        for level in ("All", "INFO", "WARNING", "ERROR"):
            self.level_combo.addItem(level, level)
        self.level_label = QLabel()
        toolbar.addWidget(self.level_label)
        toolbar.addWidget(self.level_combo)
        toolbar.addStretch()
        self.clear_button = QPushButton()
        toolbar.addWidget(self.clear_button)

        self.table = QTableWidget(0, 3)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        layout.addWidget(self.table)

        self.level_combo.currentIndexChanged.connect(self._render)
        self.clear_button.clicked.connect(self.clear)
        self.apply_theme(None)
        self.retranslate_ui()
        self._render()

    def retranslate_ui(self):
        self.header.setText(tr("MESSAGE LOG"))
        self.level_label.setText(tr("Level"))
        self.level_combo.setItemText(0, tr("All"))
        self.clear_button.setText(tr("Clear"))
        self.table.setHorizontalHeaderLabels([tr("Timestamp"), tr("Level"), tr("Message")])

    def refresh(self, project):
        self._project = project
        self._entries = deque(project.logs if project is not None else (), maxlen=self.MAX_ENTRIES)
        self._render()

    @staticmethod
    def _entry_values(entry):
        if isinstance(entry, Mapping):
            timestamp = entry.get("timestamp", entry.get("time", ""))
            level, message = entry.get("level", "INFO"), entry.get("message", "")
        elif isinstance(entry, (tuple, list)) and len(entry) == 3:
            timestamp, level, message = entry
        else:
            timestamp = getattr(entry, "timestamp", "")
            level, message = getattr(entry, "level", "INFO"), getattr(entry, "message", entry)
        if isinstance(timestamp, datetime):
            timestamp = timestamp.strftime("%H:%M:%S")
        elif isinstance(timestamp, str):
            try:
                timestamp = datetime.fromisoformat(timestamp).strftime("%H:%M:%S")
            except ValueError:
                pass
        return str(timestamp), str(level).upper(), str(message)

    def _render(self):
        vertical = self.table.verticalScrollBar()
        scroll_value = vertical.value()
        follow_tail = scroll_value == vertical.maximum()
        active = self.level_combo.currentData()
        entries = [self._entry_values(entry) for entry in self._entries]
        if active != "All":
            entries = [entry for entry in entries if entry[1] == active]
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(entries))
            for row, entry in enumerate(entries):
                for col, value in enumerate(entry):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    if col == 1 and value in self._colors:
                        item.setForeground(QColor(self._colors[value]))
                    self.table.setItem(row, col, item)
        finally:
            self.table.setUpdatesEnabled(True)
        self.table.doItemsLayout()
        vertical.setValue(vertical.maximum() if follow_tail else scroll_value)
        self.clear_button.setEnabled(bool(self._entries))

    def clear(self):
        if self._project is not None:
            self._project.logs.clear()
        self._entries.clear()
        self._render()

    def apply_theme(self, palette):
        self._colors = {
            "INFO": getattr(palette, "accent", "#2a6db1"),
            "WARNING": getattr(palette, "status_warning", "#ac6b16"),
            "ERROR": getattr(palette, "status_error", "#c33d48"),
        }
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 1)
            if item.text() in self._colors:
                item.setForeground(QColor(self._colors[item.text()]))
