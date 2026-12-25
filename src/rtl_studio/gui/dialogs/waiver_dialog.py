"""Create scoped DRC waivers and remove existing project waivers."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QDialog, QDialogButtonBox, QHeaderView, QLabel,
    QLineEdit, QPushButton, QRadioButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from rtl_studio.core.models import Waiver
from rtl_studio.gui.i18n_panels import get_language, tr


class WaiveFindingDialog(QDialog):
    def __init__(self, finding, parent=None):
        super().__init__(parent)
        self.finding = finding
        self.waiver: Waiver | None = None
        instance, port = finding.instance or "*", finding.port or "*"
        self._scopes = [(instance, port), (instance, "*"), ("*", "*")]

        layout = QVBoxLayout(self)
        description = QLabel(finding.description)
        description.setWordWrap(True)
        description.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(description)
        self.scope_group = QButtonGroup(self)
        self.port_radio = QRadioButton()
        self.instance_radio = QRadioButton()
        self.rule_radio = QRadioButton()
        for index, radio in enumerate((self.port_radio, self.instance_radio, self.rule_radio)):
            self.scope_group.addButton(radio, index)
            layout.addWidget(radio)
        self.port_radio.setEnabled(instance != "*" and port != "*")
        self.instance_radio.setEnabled(instance != "*")
        next(radio for radio in self.scope_group.buttons() if radio.isEnabled()).setChecked(True)

        self.reason_edit = QLineEdit()
        self.reason_label = QLabel()
        self.reason_label.setBuddy(self.reason_edit)
        layout.addWidget(self.reason_label)
        layout.addWidget(self.reason_edit)
        self.warning_label = QLabel()
        self.warning_label.hide()
        layout.addWidget(self.warning_label)
        self._buttons = buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.apply_theme(None)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(tr("Waive Finding"))
        inst, port = self._scopes[0]
        self.port_radio.setText(tr("Only instance '{inst}', port '{port}'", inst=inst, port=port))
        self.instance_radio.setText(tr("Whole instance '{inst}' (all ports)", inst=inst))
        self.rule_radio.setText(tr("Whole rule '{rule}' (all instances / ports)", rule=self.finding.rule_id))
        self.reason_label.setText(tr("&Reason"))
        self.warning_label.setText(tr("Enter a reason for this waiver."))
        self._buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            tr("Confirm Waive") if get_language() == "zh" else "OK"
        )
        self._buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Cancel"))

    def accept(self):
        reason = self.reason_edit.text().strip()
        if not reason:
            self.warning_label.show()
            self.reason_edit.setFocus()
            return
        instance, port = self._scopes[self.scope_group.checkedId()]
        self.waiver = Waiver(self.finding.rule_id, instance, port, reason)
        self.warning_label.hide()
        super().accept()

    def apply_theme(self, palette):
        color = getattr(palette, "status_warning", "#ac6b16")
        self.warning_label.setStyleSheet(f"color: {color};")


class WaiversManagerDialog(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.changed = False
        self.resize(760, 360)
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 4)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table)

        self._buttons = buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.remove_button = QPushButton()
        self.remove_button.setObjectName("dangerButton")
        buttons.addButton(self.remove_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(self.reject)
        self.remove_button.clicked.connect(self.remove_selected)
        self.table.itemSelectionChanged.connect(self._update_remove_button)
        layout.addWidget(buttons)
        self.apply_theme(None)
        self._refresh()
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(tr("DRC Waivers"))
        self.table.setHorizontalHeaderLabels(["Rule ID", "Instance", "Port", tr("Reason")])
        self.remove_button.setText(tr("Remove Selected Waiver"))
        self._buttons.button(QDialogButtonBox.StandardButton.Close).setText(tr("Close"))

    def _refresh(self):
        self.table.clearSelection()
        self.table.setRowCount(len(self.project.waivers))
        for row, waiver in enumerate(self.project.waivers.values()):
            for col, value in enumerate((waiver.rule_id, waiver.instance, waiver.port, waiver.reason)):
                item = QTableWidgetItem(value)
                item.setData(Qt.ItemDataRole.UserRole, waiver.waiver_id)
                self.table.setItem(row, col, item)
        self._update_remove_button()

    def _update_remove_button(self):
        self.remove_button.setEnabled(self.table.selectionModel().hasSelection())

    def remove_selected(self):
        rows = self.table.selectionModel().selectedRows()
        if rows:
            with self.project.transaction("Remove selected waivers"):
                for index in rows:
                    removed = self.project.remove_waiver(index.data(Qt.ItemDataRole.UserRole))
                    self.changed |= removed is not None
            self._refresh()

    def done(self, _result):
        super().done(int(self.changed))

    def apply_theme(self, palette):
        color = getattr(palette, "status_error", "#c33d48")
        self.remove_button.setStyleSheet(f"QPushButton:enabled {{ color: {color}; }}")
