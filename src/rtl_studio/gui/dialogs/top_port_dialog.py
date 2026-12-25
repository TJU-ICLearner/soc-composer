"""Collect and validate a new or edited project top port."""

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
    QSpinBox, QVBoxLayout,
)

from rtl_studio.core.models import PortDirection, TopPort, make_top_ref
from rtl_studio.core.naming import is_scope_name_available, is_valid_identifier
from rtl_studio.gui.i18n_panels import tr


class TopPortDialog(QDialog):
    def __init__(self, project, port: TopPort | str | None = None, default_direction="INPUT", parent=None):
        super().__init__(parent)
        self.project = project
        self.original = project.top_ports[port] if isinstance(port, str) else port
        self.port: TopPort | None = None
        self._error_message = ""

        layout = QVBoxLayout(self)
        self._form = form = QFormLayout()
        layout.addLayout(form)
        self.name_edit = QLineEdit()
        self.direction_combo = QComboBox()
        self.direction_combo.addItems([str(direction) for direction in PortDirection])
        self.direction_combo.setCurrentText(default_direction)
        self.width_spin = QSpinBox()
        self.width_spin.setRange(1, 65536)
        self.data_type_combo = QComboBox()
        self.data_type_combo.setEditable(True)
        self.data_type_combo.addItems(["logic", "wire", "reg", "bit"])
        self.signed_check = QCheckBox()
        self.description_edit = QLineEdit()

        for field in (
            self.name_edit, self.direction_combo, self.width_spin, self.data_type_combo,
            self.signed_check, self.description_edit,
        ):
            label = QLabel()
            label.setBuddy(field)
            form.addRow(label, field)

        if existing := self.original:
            self.name_edit.setText(existing.port_name)
            self.direction_combo.setCurrentText(str(existing.direction))
            self.width_spin.setValue(existing.width)
            self.data_type_combo.setEditText(existing.data_type)
            self.signed_check.setChecked(existing.signed)
            self.description_edit.setText(existing.description)

        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)
        self._buttons = buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.apply_theme(None)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(tr("Edit Top Port" if self.original else "Add Top Port"))
        for field, text in (
            (self.name_edit, tr("Port Name")), (self.direction_combo, tr("Direction")),
            (self.width_spin, tr("Width")), (self.data_type_combo, tr("Data Type")),
            (self.signed_check, "Signed"), (self.description_edit, tr("Description")),
        ):
            self._form.labelForField(field).setText(text)
        self._buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("OK"))
        self._buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Cancel"))
        self.error_label.setText(tr(self._error_message))

    def accept(self):
        name = self.name_edit.text().strip()
        original_name = self.original.port_name if self.original else None
        linked_net_id = None
        if name == original_name:
            ref = make_top_ref(name)
            linked_net_id = next((
                net.net_id for net in self.project.nets.values()
                if net.net_name == name and (ref == net.driver or ref in net.sinks or ref in net.inout_members)
            ), None)
        if not is_valid_identifier(name):
            self._show_error("Enter a valid Verilog identifier. Keywords and TOP are reserved.")
            return
        if not is_scope_name_available(
            self.project, name, allow_top_port=original_name, ignore_net_id=linked_net_id,
        ):
            self._show_error("This name is already used in the wrapper scope.")
            return

        width = self.width_spin.value()
        self.port = TopPort(
            name, PortDirection(self.direction_combo.currentText()), width,
            range=self.original.range if self.original and self.original.width == width else "",
            data_type=self.data_type_combo.currentText().strip() or "logic",
            signed=self.signed_check.isChecked(),
            order=self.original.order if self.original else max(
                (port.order for port in self.project.top_ports.values()), default=-1,
            ) + 1,
            description=self.description_edit.text(),
        )
        self.error_label.hide()
        super().accept()

    def _show_error(self, message):
        self._error_message = message
        self.error_label.setText(tr(message))
        self.error_label.show()
        self.name_edit.setFocus()

    def apply_theme(self, palette):
        color = getattr(palette, "status_error", "#c33d48")
        self.error_label.setStyleSheet(f"color: {color};")
