"""Select and preview a connection's Verilog width mapping."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QSpinBox, QVBoxLayout, QWidget,
)

from rtl_studio.core.models import WidthMapping
from rtl_studio.core.width_mapping import render_mapping_expression, validate_width_mapping
from rtl_studio.gui.i18n_signals import get_language, tr


class WidthMappingDialog(QDialog):
    def __init__(
        self, src_ref: str, dst_ref: str, sw: int, dw: int, *,
        mismatch_mode: bool = True, replaced_driver: str | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._sw = sw
        self._dw = dw
        self._src_ref = src_ref
        self._dst_ref = dst_ref
        self._mismatch_mode = mismatch_mode
        self._replaced_driver = replaced_driver
        self._part_lsb = max(0, sw - dw)
        self._bit_index = 0

        delta = dw - sw
        self.banner_label = QLabel()
        self.banner_label.setTextFormat(Qt.TextFormat.PlainText)
        self.banner_label.setWordWrap(True)
        self.banner_label.setFrameShape(QFrame.Shape.StyledPanel)
        self.banner_label.setMargin(8)

        self.mapping_combo = QComboBox()
        for mapping in self._available_mappings(mismatch_mode):
            self.mapping_combo.addItem(mapping.value)

        self.msb_spin = QSpinBox()
        self.lsb_spin = QSpinBox()
        for spin in (self.msb_spin, self.lsb_spin):
            spin.setRange(0, 65535)
        self.msb_spin.setValue(sw - 1)
        self.lsb_spin.setValue(self._part_lsb)
        pad = f"{delta}'b{'0' * delta}" if delta > 0 else ""
        self.pad_edit = QLineEdit()
        self.pad_edit.setMaxLength(max(self.pad_edit.maxLength(), len(pad)))
        self.pad_edit.setText(pad)
        self._lsb_label = QLabel("LSB")

        self._form = QFormLayout()
        self._form.addRow("Mapping", self.mapping_combo)
        self._form.addRow("MSB", self.msb_spin)
        self._form.addRow(self._lsb_label, self.lsb_spin)
        self._form.addRow("Custom pad", self.pad_edit)

        self.description_label = QLabel()
        self.description_label.setWordWrap(True)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMaximumHeight(95)
        self.preview.setStyleSheet("font-family: monospace;")

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.connect_button = self.buttons.addButton("Connect", QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        self.preview_heading = QLabel()
        layout = QVBoxLayout(self)
        layout.addWidget(self.banner_label)
        layout.addLayout(self._form)
        layout.addWidget(self.description_label)
        layout.addWidget(self.preview_heading)
        layout.addWidget(self.preview)
        layout.addWidget(self.buttons)
        self.setMinimumWidth(420)

        self.mapping_combo.currentIndexChanged.connect(self._mapping_changed)
        self.msb_spin.valueChanged.connect(self._update_preview)
        self.lsb_spin.valueChanged.connect(self._lsb_changed)
        self.pad_edit.textChanged.connect(self._update_preview)
        self._mapping_changed()
        self.retranslate_ui()

    def retranslate_ui(self):
        title = "Width Mismatch — Choose Connection Method" if self._mismatch_mode else "Connect with Width Mapping"
        self.setWindowTitle(tr(title))
        banner = [
            tr("Source  {ref} ({width} bits)", ref=self._src_ref, width=self._sw),
            tr("Target  {ref} ({width} bits)", ref=self._dst_ref, width=self._dw),
            tr("Width delta  {delta:+d} bits", delta=self._dw - self._sw),
        ]
        if self._replaced_driver is not None:
            banner.append(tr(
                "Confirmed replacement: existing driver '{driver}' will be disconnected on Connect.",
                driver=self._replaced_driver,
            ))
        self.banner_label.setText("\n".join(banner))
        mapping_label = "Mapping mode" if get_language() == "zh" else "Mapping"
        self._form.labelForField(self.mapping_combo).setText(tr(mapping_label))
        self._form.labelForField(self.pad_edit).setText(tr("Custom pad"))
        self.preview_heading.setText(tr("GENERATED EXPRESSION PREVIEW"))
        self.connect_button.setText(tr("Connect"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Cancel"))
        self._update_description()
        self._update_preview()

    def _available_mappings(self, mismatch_mode: bool) -> list[WidthMapping]:
        if not mismatch_mode:
            return list(WidthMapping)
        if self._dw > self._sw:
            return [WidthMapping.EXTEND_ZERO, WidthMapping.EXTEND_SIGN, WidthMapping.EXTEND_CUSTOM]
        if self._dw < self._sw:
            return [WidthMapping.TRUNCATE, WidthMapping.PART_SELECT] + (
                [WidthMapping.BIT_SELECT] if self._dw == 1 else []
            )
        return [WidthMapping.FULL]

    def _mapping_changed(self):
        mapping = WidthMapping(self.mapping_combo.currentText())
        part = mapping == WidthMapping.PART_SELECT
        bit = mapping == WidthMapping.BIT_SELECT
        self._form.setRowVisible(self.msb_spin, part)
        self._form.setRowVisible(self.lsb_spin, part or bit)
        self._form.setRowVisible(self.pad_edit, mapping == WidthMapping.EXTEND_CUSTOM)
        self._lsb_label.setText("INDEX" if bit else "LSB")
        with QSignalBlocker(self.lsb_spin):
            self.lsb_spin.setValue(self._bit_index if bit else self._part_lsb)
        self._update_description()
        self._update_preview()

    def _update_description(self):
        mapping = WidthMapping(self.mapping_combo.currentText())
        self.description_label.setText(tr(WidthMapping.DESCRIPTIONS[mapping]))

    def _lsb_changed(self, value: int):
        if self.mapping_combo.currentText() == WidthMapping.BIT_SELECT:
            self._bit_index = value
        else:
            self._part_lsb = value
        self._update_preview()

    def _parameters(self) -> tuple[WidthMapping, int | None, int | None, str]:
        mapping = WidthMapping(self.mapping_combo.currentText())
        msb = self.msb_spin.value() if mapping == WidthMapping.PART_SELECT else None
        lsb = self.lsb_spin.value() if mapping in (WidthMapping.PART_SELECT, WidthMapping.BIT_SELECT) else None
        pad = self.pad_edit.text() if mapping == WidthMapping.EXTEND_CUSTOM else ""
        return mapping, msb, lsb, pad

    def _update_preview(self):
        mapping, msb, lsb, pad = self._parameters()
        args = (mapping, self._sw, self._dw, msb, lsb, pad)
        valid, error, _ = validate_width_mapping(*args)
        self.preview.setStyleSheet("font-family: monospace;" + (" color: #c43636;" if not valid else ""))
        preview = render_mapping_expression("src", *args) if valid else self._validation_message(error)
        if self.preview.toPlainText() != preview:
            self.preview.setPlainText(preview)

    def _validation_message(self, error: str) -> str:
        # The validator also includes edit-dependent widths in some diagnostics.
        for prefix, template in (
            ("Full mapping requires equal widths", "Full mapping requires equal widths ({sw} and {dw})"),
            ("Custom padding must declare width", "Custom padding must declare width {width}"),
            ("Custom padding must contain exactly", "Custom padding must contain exactly {width} bits"),
        ):
            if error.startswith(prefix):
                return tr(template, sw=self._sw, dw=self._dw, width=self._dw - self._sw)
        return tr(error)

    def accept(self):
        mapping, msb, lsb, pad = self._parameters()
        valid, error, _ = validate_width_mapping(mapping, self._sw, self._dw, msb, lsb, pad)
        if not valid:
            QMessageBox.warning(self, tr("Invalid Width Mapping"), self._validation_message(error))
            return
        super().accept()

    def selected_mapping(self) -> tuple[WidthMapping, int | None, int | None, str]:
        mapping, msb, lsb, pad = self._parameters()
        _, _, normalized = validate_width_mapping(mapping, self._sw, self._dw, msb, lsb, pad)
        return mapping, msb, lsb, normalized
