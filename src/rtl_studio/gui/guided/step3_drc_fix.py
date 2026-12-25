"""Review findings and request focused fixes for wrapper DRC."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from rtl_studio.checker.drc import DrcSeverity
from rtl_studio.gui.i18n import register_translations, tr
from rtl_studio.gui.theme import current_palette
from rtl_studio.gui.widgets.drc_panel import DrcPanelWidget


register_translations({
    "Errors: {count}": "错误：{count}",
    "Warnings: {count}": "警告：{count}",
    "Waived: {count}": "已豁免：{count}",
    "Manage Waivers...": "管理豁免...",
    "Next: Generate Wrapper →": "下一步：生成 Wrapper →",
    "Tie-off 0": "Tie-off 为 0",
    "Pull to Wrapper Input": "接入 Wrapper 输入",
    "Export to Wrapper Output": "导出为 Wrapper 输出",
    "Waive...": "豁免...",
    "Locate in Step 2": "在步骤 2 中定位",
    "View RTL Source": "查看 RTL 源码",
})


class Step3DrcFixPage(QWidget):
    run_drc_requested = Signal()
    locate_in_step2_requested = Signal(str)
    view_source_requested = Signal(str, int)
    waive_finding_requested = Signal(object)
    manage_waivers_requested = Signal()
    quick_tie_off_requested = Signal(str, str)
    quick_input_from_top_requested = Signal(str)
    quick_output_to_top_requested = Signal(str)
    next_step_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._project = None
        self._report = None

        layout = QVBoxLayout(self)
        summary = QHBoxLayout()
        layout.addLayout(summary)
        self.errors_label = QLabel()
        self.warnings_label = QLabel()
        self.waived_label = QLabel()
        for label in (self.errors_label, self.warnings_label, self.waived_label):
            summary.addWidget(label)
        summary.addStretch(1)
        self.run_button = QPushButton()
        self.run_button.setObjectName("primaryButton")
        self.manage_waivers_button = QPushButton()
        self.next_button = QPushButton()
        for button in (self.run_button, self.manage_waivers_button, self.next_button):
            summary.addWidget(button)

        self.drc_panel = DrcPanelWidget()
        for widget in (
            self.drc_panel.header, self.drc_panel.summary, self.drc_panel.run_button,
            self.drc_panel.waivers_button, self.drc_panel.waive_button,
        ):
            widget.hide()
        layout.addWidget(self.drc_panel, 1)

        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.tie_off_button = QPushButton()
        self.input_from_top_button = QPushButton()
        self.output_to_top_button = QPushButton()
        self.waive_button = QPushButton()
        self.locate_button = QPushButton()
        self.view_source_button = QPushButton()
        for button in (
            self.tie_off_button, self.input_from_top_button, self.output_to_top_button,
            self.waive_button, self.locate_button, self.view_source_button,
        ):
            actions.addWidget(button)
        actions.addStretch(1)

        self.run_button.clicked.connect(self.run_drc_requested)
        self.manage_waivers_button.clicked.connect(self.manage_waivers_requested)
        self.next_button.clicked.connect(self.next_step_requested)
        self.drc_panel.locate_requested.connect(self.locate_in_step2_requested)
        self.drc_panel.view_source_requested.connect(self.view_source_requested)
        self.drc_panel.waive_finding_requested.connect(self.waive_finding_requested)
        self.drc_panel.table.selectionModel().selectionChanged.connect(self._update_actions)
        self.tie_off_button.clicked.connect(self._tie_off)
        self.input_from_top_button.clicked.connect(
            lambda: self.quick_input_from_top_requested.emit(self._selected_endpoint())
        )
        self.output_to_top_button.clicked.connect(
            lambda: self.quick_output_to_top_requested.emit(self._selected_endpoint())
        )
        self.waive_button.clicked.connect(self.drc_panel._waive_selected)
        self.locate_button.clicked.connect(
            lambda: self.locate_in_step2_requested.emit(self._selected_endpoint())
        )
        self.view_source_button.clicked.connect(self._view_source)

        self.apply_theme(current_palette())
        self.retranslate_ui()
        self.refresh(None, None)

    def refresh(self, project, report):
        if project is not self._project:
            self.drc_panel.table.clearSelection()
        self._project = project
        self._report = report
        self.drc_panel.refresh(project, report)
        self._update_summary()
        self._update_actions()
        for button in (self.run_button, self.manage_waivers_button, self.next_button):
            button.setEnabled(project is not None)

    def apply_theme(self, palette):
        self._palette = palette if palette is not None else current_palette()
        self.drc_panel.apply_theme(self._palette)
        self._update_summary()

    def retranslate_ui(self):
        self.drc_panel.retranslate_ui()
        for button, label in (
            (self.run_button, "▶ Run DRC"),
            (self.manage_waivers_button, "Manage Waivers..."),
            (self.next_button, "Next: Generate Wrapper →"),
            (self.tie_off_button, "Tie-off 0"),
            (self.input_from_top_button, "Pull to Wrapper Input"),
            (self.output_to_top_button, "Export to Wrapper Output"),
            (self.waive_button, "Waive..."),
            (self.locate_button, "Locate in Step 2"),
            (self.view_source_button, "View RTL Source"),
        ):
            button.setText(tr(label))
        self._update_summary()

    def _update_summary(self):
        report = self._report
        errors = report.error_count if report is not None else 0
        warnings = report.warning_count if report is not None else 0
        waived = report.waived_count if report is not None else 0
        palette = self._palette
        error_color = palette.status_error if errors else palette.status_connected
        error_bg = palette.banner_error_bg if errors else palette.banner_ok_bg
        for label, text, count, color, background in (
            (self.errors_label, "Errors: {count}", errors, error_color, error_bg),
            (self.warnings_label, "Warnings: {count}", warnings, palette.status_warning, palette.banner_warn_bg),
            (self.waived_label, "Waived: {count}", waived, palette.text_secondary, palette.bg_group),
        ):
            label.setText(tr(text, count=count))
            label.setStyleSheet(
                f"color: {color}; background: {background}; border-radius: 8px; "
                "padding: 4px 8px; font-weight: bold;"
            )

    def _selected_endpoint(self):
        finding = self.drc_panel._selected_finding()
        return self.drc_panel._endpoint(finding) if finding is not None else ""

    def _update_actions(self):
        finding = self.drc_panel._selected_finding()
        endpoint = self.drc_panel._endpoint(finding) if finding is not None else ""
        rule = finding.rule_id if finding is not None else ""
        active = finding is not None and finding.severity != DrcSeverity.WAIVED
        unconnected = active and bool(endpoint) and rule == "UNCONNECTED_INPUT"
        floating = active and bool(endpoint) and rule == "FLOATING_OUTPUT"
        self.tie_off_button.setEnabled(unconnected and self._project is not None)
        self.input_from_top_button.setEnabled(unconnected)
        self.output_to_top_button.setEnabled(floating)
        self.waive_button.setEnabled(active and rule == "FLOATING_OUTPUT")
        self.locate_button.setEnabled(bool(endpoint) and rule in ("UNCONNECTED_INPUT", "FLOATING_OUTPUT"))
        file_path, line = self.drc_panel._source(finding) if finding is not None else ("", 0)
        self.view_source_button.setEnabled(bool(file_path and line > 0))

    def _tie_off(self):
        endpoint = self._selected_endpoint()
        port = self._project.get_endpoint(endpoint)
        width = port.width if port is not None else None
        self.quick_tie_off_requested.emit(endpoint, f"{width or 1}'b0")

    def _view_source(self):
        finding = self.drc_panel._selected_finding()
        file_path, line = self.drc_panel._source(finding)
        self.view_source_requested.emit(file_path, line)
