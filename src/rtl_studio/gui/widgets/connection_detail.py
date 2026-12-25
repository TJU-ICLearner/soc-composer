"""Inspect and edit the connection associated with a signal endpoint."""

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSpinBox, QVBoxLayout, QWidget,
)

from rtl_studio.core.models import ConnectionStatus, NetType, WidthMapping
from rtl_studio.gui.i18n_panels import tr


class ConnectionDetailWidget(QWidget):
    rename_net_requested = Signal(str, str)
    apply_mapping_requested = Signal(str, str, object, object, str)
    disconnect_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._net = None
        self._connection = None

        layout = QVBoxLayout(self)
        self.header = QLabel()
        self.subtitle = QLabel()
        layout.addWidget(self.header)
        layout.addWidget(self.subtitle)

        columns = QHBoxLayout()
        layout.addLayout(columns)
        self._net_form = net_form = QFormLayout()
        self._connection_form = connection_form = QFormLayout()
        columns.addLayout(net_form, 1)
        columns.addLayout(connection_form, 1)

        self.endpoint_label = QLabel()
        net_form.addRow(QLabel(), self.endpoint_label)
        self.net_name_edit = QLineEdit()
        self.rename_button = QPushButton()
        self._name_row = name_row = QHBoxLayout()
        name_row.addWidget(self.net_name_edit)
        name_row.addWidget(self.rename_button)
        net_form.addRow(QLabel(), name_row)
        self.net_width_label = QLabel()
        self.net_type_label = QLabel()
        self.driver_label = QLabel()
        self.members_label = QLabel()
        self.members_label.setWordWrap(True)
        self.net_status_label = QLabel()
        net_form.addRow(QLabel(), self.net_width_label)
        net_form.addRow(QLabel(), self.net_type_label)
        net_form.addRow(QLabel(), self.driver_label)
        net_form.addRow(QLabel(), self.members_label)
        net_form.addRow(QLabel(), self.net_status_label)

        self.connection_label = QLabel()
        self.source_label = QLabel()
        self.destination_label = QLabel()
        self.type_label = QLabel()
        self.mapping_label = QLabel()
        connection_form.addRow(QLabel(), self.connection_label)
        connection_form.addRow(QLabel(), self.source_label)
        connection_form.addRow(QLabel(), self.destination_label)
        connection_form.addRow(QLabel(), self.type_label)
        connection_form.addRow(QLabel(), self.mapping_label)

        actions = QHBoxLayout()
        layout.addLayout(actions)
        self._width_mapping_label = QLabel()
        actions.addWidget(self._width_mapping_label)
        self.mapping_combo = QComboBox()
        self.mapping_combo.addItems([str(mode) for mode in WidthMapping])
        actions.addWidget(self.mapping_combo)

        self.msb_spin, self.lsb_spin = QSpinBox(), QSpinBox()
        self.pad_edit = QLineEdit()
        self.msb_label, self.lsb_label, self.pad_label = QLabel("MSB"), QLabel("LSB"), QLabel()
        for spin in (self.msb_spin, self.lsb_spin):
            spin.setRange(0, 2_147_483_647)
        for control in (
            self.msb_label, self.msb_spin, self.lsb_label, self.lsb_spin,
            self.pad_label, self.pad_edit,
        ):
            actions.addWidget(control)

        self.apply_button = QPushButton()
        self.disconnect_button = QPushButton()
        self.disconnect_button.setObjectName("dangerButton")
        actions.addStretch()
        actions.addWidget(self.apply_button)
        actions.addWidget(self.disconnect_button)

        self.rename_button.clicked.connect(self._rename)
        self.net_name_edit.returnPressed.connect(self._rename)
        self.mapping_combo.currentTextChanged.connect(self._update_mapping_controls)
        self.apply_button.clicked.connect(self._apply_mapping)
        self.disconnect_button.clicked.connect(self._disconnect)
        self.apply_theme(None)
        self.inspect_endpoint(None, None)
        self.retranslate_ui()

    def retranslate_ui(self):
        for widget, text in (
            (self.header, "CONNECTION DETAIL"),
            (self.rename_button, "Rename"),
            (self.apply_button, "Apply Mapping"),
            (self.disconnect_button, "Disconnect"),
            (self._width_mapping_label, "WIDTH MAPPING"),
            (self.pad_label, "PAD"),
        ):
            widget.setText(tr(text))
        for form, labels in (
            (self._net_form, (
                (self.endpoint_label, "Endpoint"), (self._name_row, "Net Name"),
                (self.net_width_label, "Net Width"), (self.net_type_label, "Net Type"),
                (self.driver_label, "Driver"), (self.members_label, "Sinks / Members"),
                (self.net_status_label, "Net Status"),
            )),
            (self._connection_form, (
                (self.connection_label, "Connection"), (self.source_label, "Source"),
                (self.destination_label, "Destination"), (self.type_label, "Type"),
                (self.mapping_label, "Mapping"),
            )),
        ):
            for field, text in labels:
                form.labelForField(field).setText(tr(text))
        self._update_inspection_text()

    def inspect_endpoint(self, project, ref: str | None):
        matches = []
        net = None
        tie_off = None
        if project is not None and ref:
            matches = [
                conn for conn in project.connections.values()
                if ref in (conn.source, conn.destination)
            ]
            tie_off = project.tie_offs.get(ref)
            conn = next((item for item in matches if item.destination == ref), next(iter(matches), None))
            if conn is not None:
                net = project.nets.get(conn.net_id)
            if net is None:
                net = next((
                    item for item in project.nets.values()
                    if ref == item.driver or ref in item.sinks or ref in item.inout_members
                ), None)
        else:
            conn = None

        self._net = net
        self._connection = conn
        inout = net is not None and net.net_type == NetType.INOUT
        endpoint = project.get_endpoint(ref) if tie_off is not None else None
        self._width = net.width if net else endpoint.width if endpoint else None
        self._ref = ref
        self._tie_off = tie_off
        self._connection_count = (
            sum(item.net_id == net.net_id for item in project.connections.values()) if net else 0
        )
        self.endpoint_label.setText(ref or "-")
        self.net_name_edit.setText(net.net_name if net else "")
        self.net_name_edit.setEnabled(net is not None)
        self.rename_button.setEnabled(net is not None)
        self.driver_label.setText((net.driver or "-") if net else "-")
        members = (net.inout_members if inout else net.sinks) if net else ()
        self.members_label.setText(", ".join(members) or "-")
        self.net_status_label.setText(str(net.status) if net else "-")
        self._color_status()

        self._update_inspection_text()

        self.connection_label.setText(conn.conn_id if conn else "-")
        self.source_label.setText(conn.source if conn else "-")
        self.destination_label.setText(conn.destination if conn else "-")
        stale = " [STALE]" if conn and conn.status == ConnectionStatus.STALE else ""
        self.type_label.setText(f"{conn.connection_type}{stale}" if conn else "-")
        self.type_label.setToolTip(conn.status_message if conn else "")
        self.mapping_label.setText(self._mapping_text(conn) if conn else "-")
        with QSignalBlocker(self.mapping_combo):
            index = self.mapping_combo.findText(str(conn.width_mapping)) if conn else 0
            self.mapping_combo.setCurrentIndex(max(index, 0))
        self.msb_spin.setValue((conn.mapping_msb or 0) if conn else 0)
        index = conn.mapping_lsb if conn else None
        if index is None and conn and conn.width_mapping == WidthMapping.BIT_SELECT:
            index = conn.mapping_msb
        self.lsb_spin.setValue(index or 0)
        self.pad_edit.setText(conn.mapping_custom if conn else "")
        self.disconnect_button.setEnabled(conn is not None)
        self.mapping_combo.setEnabled(conn is not None and not inout)
        self._update_mapping_controls()

    def _update_inspection_text(self):
        width = self._width
        width_text = tr("{width} bit", width=width) if width else "-"
        if width and width > 1:
            width_text += f" [{width - 1}:0]"
        self.net_width_label.setText(width_text)

        net = self._net
        if net and net.net_type == NetType.INOUT:
            net_type = tr("INOUT (bidirectional)")
            subtitle = tr("INOUT net · {members} member(s)", members=len(net.inout_members))
        elif net:
            net_type = "NORMAL"
            subtitle = tr(
                "Normal net · {sinks} sink(s) · {count} connection(s)",
                sinks=len(net.sinks), count=self._connection_count,
            )
        elif self._ref:
            net_type = "-"
            subtitle = tr("No net connected to {ref}", ref=self._ref)
            if self._tie_off is not None:
                subtitle += tr(" · Tie-off {value}", value=self._tie_off)
        else:
            net_type = "-"
            subtitle = tr("Click any signal row to inspect...")
        self.net_type_label.setText(net_type)
        self.subtitle.setText(subtitle)

    @staticmethod
    def _mapping_text(conn):
        mode = conn.width_mapping
        if mode == WidthMapping.PART_SELECT:
            return f"{mode} [{conn.mapping_msb}:{conn.mapping_lsb}]"
        if mode == WidthMapping.BIT_SELECT:
            index = conn.mapping_lsb if conn.mapping_lsb is not None else conn.mapping_msb
            return f"{mode} [{index}]"
        if mode == WidthMapping.EXTEND_CUSTOM:
            return f"{mode} {{{conn.mapping_custom}, src}}"
        return str(mode)

    def _update_mapping_controls(self):
        mode = self.mapping_combo.currentText()
        enabled = self.mapping_combo.isEnabled()
        for label, field, visible in (
            (self.msb_label, self.msb_spin, mode == WidthMapping.PART_SELECT),
            (self.lsb_label, self.lsb_spin, mode in (WidthMapping.PART_SELECT, WidthMapping.BIT_SELECT)),
            (self.pad_label, self.pad_edit, mode == WidthMapping.EXTEND_CUSTOM),
        ):
            label.setVisible(visible)
            field.setVisible(visible)
            field.setEnabled(enabled)
        self.apply_button.setEnabled(enabled)

    def _rename(self):
        name = self.net_name_edit.text().strip()
        if self._net and name and name != self._net.net_name:
            self.rename_net_requested.emit(self._net.net_id, name)

    def _apply_mapping(self):
        mode = self.mapping_combo.currentText()
        msb = self.msb_spin.value() if mode == WidthMapping.PART_SELECT else None
        lsb = self.lsb_spin.value() if mode in (WidthMapping.PART_SELECT, WidthMapping.BIT_SELECT) else None
        pad = self.pad_edit.text().strip() if mode == WidthMapping.EXTEND_CUSTOM else ""
        if self._connection:
            self.apply_mapping_requested.emit(self._connection.conn_id, mode, msb, lsb, pad)

    def _disconnect(self):
        if self._connection:
            self.disconnect_requested.emit(self._connection.conn_id)

    def apply_theme(self, palette):
        self._success = getattr(palette, "status_connected", "#22834b")
        self._warning = getattr(palette, "status_warning", "#ac6b16")
        self._danger = getattr(palette, "status_error", "#c33d48")
        self.disconnect_button.setStyleSheet(f"QPushButton:enabled {{ color: {self._danger}; }}")
        self._color_status()

    def _color_status(self):
        status = self.net_status_label.text()
        color = {
            "OK": self._success, "CONFLICT": self._danger, "UNDRIVEN": self._danger,
            "STALE": self._warning, "FLOATING": self._warning, "UNKNOWN": self._warning,
        }.get(status)
        self.net_status_label.setStyleSheet(f"color: {color};" if color else "")
