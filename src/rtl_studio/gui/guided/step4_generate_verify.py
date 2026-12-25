"""Generate and verify the wrapper with a live RTL preview."""

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QCheckBox, QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from rtl_studio.gui.i18n import register_translations, tr
from rtl_studio.gui.theme import current_palette
from rtl_studio.gui.widgets.wrapper_preview import WrapperPreviewWidget


register_translations({
    "Wrapper Output & Artifacts": "Wrapper 输出与导出",
    "Top Wrapper Module": "Wrapper 顶层 Module",
    "Output Language": "输出语言",
    "ANSI-style Port Declarations": "ANSI 风格 Port 声明",
    "Save Wrapper to Output Dir": "保存 Wrapper 到输出目录",
    "Save Wrapper As...": "Wrapper 另存为...",
    "▶ Run Verilator Check": "▶ 运行 Verilator 检查",
    "Export Connection Table (CSV/YAML)...": "导出连接表（CSV/YAML）...",
    "Export Schematic (SVG/PNG)...": "导出 Schematic（SVG/PNG）...",
})


class Step4GenerateVerifyPage(QWidget):
    save_requested = Signal(bool)
    verilator_requested = Signal()
    export_table_requested = Signal()
    export_schematic_requested = Signal()
    top_module_changed = Signal(str)
    language_changed = Signal(str)
    ansi_style_changed = Signal(bool)
    force_toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._project = None
        self._report = None
        self.wrapper_preview = preview = WrapperPreviewWidget()

        layout = QHBoxLayout(self)
        self.output_card = QGroupBox()
        layout.addWidget(self.output_card, 28)
        layout.addWidget(preview, 72)
        controls = QVBoxLayout(self.output_card)

        # Relocate the preview's controls so actions and preview use the same state.
        self.top_module_edit = preview.top_module_edit
        self.output_combo = preview.output_combo
        self.ansi_check = QCheckBox()
        self.force_check = preview.force_check
        self.save_output_button = preview.save_output_button
        self.save_as_button = preview.save_as_button
        self.verilator_button = preview.verilator_button
        self.export_table_button = QPushButton()
        self.export_schematic_button = preview.schematic_button
        self.drc_summary = preview.drc_banner
        self.verilator_status = preview.verilator_status
        self.save_output_button.setObjectName("primaryButton")
        preview.refresh_button.hide()
        for widget in (
            preview.top_module_label, self.top_module_edit, preview.output_label, self.output_combo,
            self.ansi_check, self.force_check,
        ):
            controls.addWidget(widget)
        controls.addSpacing(8)
        for button in (self.save_output_button, self.save_as_button, self.verilator_button):
            controls.addWidget(button)
        controls.addSpacing(8)
        controls.addWidget(self.export_table_button)
        controls.addWidget(self.export_schematic_button)
        controls.addStretch(1)
        controls.addWidget(self.drc_summary)
        controls.addWidget(self.verilator_status)

        preview.save_requested.connect(self.save_requested)
        preview.verilator_requested.connect(self.verilator_requested)
        preview.schematic_requested.connect(self.export_schematic_requested)
        preview.top_module_changed.connect(self._change_top_module)
        preview.language_changed.connect(self._change_language)
        preview.force_toggled.connect(self._change_force)
        self.ansi_check.toggled.connect(self._change_ansi)
        self.export_table_button.clicked.connect(self.export_table_requested)

        self.apply_theme(current_palette())
        self.retranslate_ui()
        self.refresh(None, None)

    def refresh(self, project, report):
        self._project = project
        self._report = report
        with QSignalBlocker(self.ansi_check):
            self.ansi_check.setChecked(project.settings.ansi_style if project is not None else True)
        self.wrapper_preview.refresh(project, report)
        for widget in (
            self.top_module_edit, self.output_combo, self.ansi_check, self.force_check,
            self.export_table_button, self.export_schematic_button,
        ):
            widget.setEnabled(project is not None)

    def set_saved_path(self, path):
        self.wrapper_preview.set_saved_path(path)

    def set_verilator_result(self, result):
        self.wrapper_preview.set_verilator_result(result)

    def apply_theme(self, palette):
        self.wrapper_preview.apply_theme(palette)

    def retranslate_ui(self):
        preview = self.wrapper_preview
        preview.retranslate_ui()
        self.output_card.setTitle(tr("Wrapper Output & Artifacts"))
        for widget, label in (
            (preview.top_module_label, "Top Wrapper Module"),
            (preview.output_label, "Output Language"),
            (self.ansi_check, "ANSI-style Port Declarations"),
            (self.force_check, "Force generate (allow saving with DRC errors)"),
            (self.save_output_button, "Save Wrapper to Output Dir"),
            (self.save_as_button, "Save Wrapper As..."),
            (self.verilator_button, "▶ Run Verilator Check"),
            (self.export_table_button, "Export Connection Table (CSV/YAML)..."),
            (self.export_schematic_button, "Export Schematic (SVG/PNG)..."),
        ):
            widget.setText(tr(label))

    def _set_setting(self, field, value):
        project = self._project
        if project is None or getattr(project.settings, field) == value:
            return
        setattr(project.settings, field, value)
        project.dirty = True
        self.set_verilator_result(None)

    def _change_top_module(self, value):
        self._set_setting("top_module_name", value)
        self.top_module_changed.emit(value)

    def _change_language(self, value):
        self._set_setting("wrapper_language", value)
        self.language_changed.emit(value)

    def _change_ansi(self, enabled):
        self._set_setting("ansi_style", enabled)
        self.wrapper_preview.refresh(self._project, self._report)
        self.ansi_style_changed.emit(enabled)

    def _change_force(self, enabled):
        self.set_verilator_result(None)
        self.force_toggled.emit(enabled)
