"""Filter DRC findings and navigate to the relevant project or RTL locations."""

from collections import Counter
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QHeaderView, QHBoxLayout, QLabel, QMenu, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from rtl_studio.checker.drc import DrcSeverity
from rtl_studio.core.models import make_inst_ref, make_top_ref, parse_endpoint_ref
from rtl_studio.gui.i18n_panels import tr


class DrcPanelWidget(QWidget):
    run_drc_requested = Signal()
    locate_requested = Signal(str)
    view_source_requested = Signal(str, int)
    waive_finding_requested = Signal(object)
    manage_waivers_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._project = None
        self._findings = []
        self._visible_findings = []

        layout = QVBoxLayout(self)
        self.header = QLabel()
        self.summary = QLabel()
        layout.addWidget(self.header)
        layout.addWidget(self.summary)
        toolbar = QHBoxLayout()
        layout.addLayout(toolbar)

        self.run_button = QPushButton()
        self.run_button.setObjectName("primaryButton")
        toolbar.addWidget(self.run_button)
        self.filter_buttons = {}
        for severity in DrcSeverity:
            button = QPushButton()
            button.setCheckable(True)
            button.setChecked(True)
            button.toggled.connect(self._render)
            self.filter_buttons[severity] = button
            toolbar.addWidget(button)
        toolbar.addStretch()
        self.waive_button = QPushButton()
        self.waivers_button = QPushButton()
        toolbar.addWidget(self.waive_button)
        toolbar.addWidget(self.waivers_button)

        self.table = QTableWidget(0, 8)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        layout.addWidget(self.table)

        self.run_button.clicked.connect(self.run_drc_requested)
        self.waivers_button.clicked.connect(self.manage_waivers_requested)
        self.waive_button.clicked.connect(self._waive_selected)
        self.table.cellClicked.connect(self._locate_row)
        self.table.cellDoubleClicked.connect(self._locate_row)
        self.table.itemSelectionChanged.connect(self._update_waive_button)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.apply_theme(None)
        self.refresh(None, None)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.header.setText(tr("DESIGN RULE CHECK"))
        self.run_button.setText(tr("▶ Run DRC"))
        self.waive_button.setText(tr("Waive Selected..."))
        self.waivers_button.setText(tr("Waivers..."))
        self.table.setHorizontalHeaderLabels([
            tr("Severity"), "Rule ID", "Instance", "Port", "Net", tr("Description"),
            tr("Source File"), tr("Source Line"),
        ])
        self._update_counts()

    def refresh(self, project, report):
        self._project = project
        self._findings = list(report.findings) if report is not None else []
        self._update_counts()
        self._render()

    def _update_counts(self):
        counts = Counter(finding.severity for finding in self._findings)
        errors, warnings, info, waived = (counts[severity] for severity in DrcSeverity)
        self.summary.setText(tr(
            "{errors} error(s) · {warnings} warning(s) · {info} info · {waived} waived",
            errors=errors, warnings=warnings, info=info, waived=waived,
        ))
        for severity, button in self.filter_buttons.items():
            button.setText(tr(severity.name.title() + " {count}", count=counts[severity]))

    @staticmethod
    def _endpoint(finding):
        if finding.endpoint:
            return finding.endpoint
        if finding.instance not in ("", "*") and finding.port not in ("", "*"):
            if finding.instance == "TOP":
                return make_top_ref(finding.port)
            return make_inst_ref(finding.instance, finding.port)
        return ""

    def _source(self, finding):
        file_path = getattr(finding, "source_file", "")
        line = getattr(finding, "source_line", 0) or 0
        if file_path:
            return str(file_path), line
        if self._project is None:
            return "", 0
        ref = self._endpoint(finding)
        owner, port_name = finding.instance, finding.port
        if ref:
            try:
                _, owner, port_name = parse_endpoint_ref(ref)
            except ValueError:
                pass
        instance = self._project.instances.get(owner)
        module = self._project.modules.get(instance.module_name) if instance else None
        if module is None or not module.source_file:
            return "", 0
        endpoint = self._project.get_endpoint(ref)
        declared = next((port for port in module.ports if port.port_name == port_name), None)
        line = getattr(endpoint, "source_line", 0) or getattr(declared, "source_line", 0) or module.source_line
        return str(module.source_file), line

    def _render(self):
        selected = self._selected_finding()
        vertical = self.table.verticalScrollBar()
        horizontal = self.table.horizontalScrollBar()
        scroll = vertical.value(), horizontal.value()
        self.table.clearSelection()
        self._visible_findings = [
            finding for finding in self._findings if self.filter_buttons[finding.severity].isChecked()
        ]
        self.table.setRowCount(len(self._visible_findings))
        for row, finding in enumerate(self._visible_findings):
            severity = finding.severity
            label = severity.name
            if severity == DrcSeverity.WAIVED and finding.original_severity is not None:
                label = f"{finding.original_severity.name} (WAIVED)"
            file_path, line = self._source(finding)
            values = (
                label, finding.rule_id, finding.instance, finding.port, finding.net,
                finding.description, Path(file_path).name if file_path else "", str(line) if line else "",
            )
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col == 0:
                    item.setForeground(QColor(self._colors[severity]))
                    item.setToolTip(finding.waiver_reason)
                elif col == 5:
                    item.setToolTip(finding.description)
                elif col == 6:
                    item.setToolTip(file_path)
                self.table.setItem(row, col, item)
        if selected is not None and selected in self._visible_findings:
            with QSignalBlocker(self.table):
                self.table.selectRow(self._visible_findings.index(selected))
        self.table.doItemsLayout()
        vertical.setValue(scroll[0])
        horizontal.setValue(scroll[1])
        self._update_waive_button()

    def _selected_finding(self):
        rows = self.table.selectionModel().selectedRows()
        return self._visible_findings[rows[0].row()] if rows else None

    def _update_waive_button(self):
        finding = self._selected_finding()
        self.waive_button.setEnabled(finding is not None and finding.severity != DrcSeverity.WAIVED)

    def _waive_selected(self):
        finding = self._selected_finding()
        if finding and finding.severity != DrcSeverity.WAIVED:
            self.waive_finding_requested.emit(finding)

    def _locate_row(self, row, _column):
        endpoint = self._endpoint(self._visible_findings[row])
        if endpoint:
            self.locate_requested.emit(endpoint)

    def _build_context_menu(self, position) -> QMenu | None:
        row = self.table.rowAt(position.y())
        if row < 0:
            return
        self.table.selectRow(row)
        finding = self._visible_findings[row]
        endpoint = self._endpoint(finding)
        file_path, line = self._source(finding)
        menu = QMenu(self)
        locate = menu.addAction(tr("Locate Affected Port"))
        locate.setEnabled(bool(endpoint))
        locate.triggered.connect(lambda: self.locate_requested.emit(endpoint))
        view_source = menu.addAction(tr("View RTL Source..."))
        view_source.setEnabled(bool(file_path))
        view_source.triggered.connect(lambda: self.view_source_requested.emit(file_path, max(1, line)))
        waive = menu.addAction(tr("Waive This Finding..."))
        waive.setEnabled(finding.severity != DrcSeverity.WAIVED)
        waive.triggered.connect(self._waive_selected)
        copy = menu.addAction(tr("Copy Description"))
        copy.triggered.connect(lambda: QApplication.clipboard().setText(finding.description))
        return menu

    def _context_menu(self, position):
        if menu := self._build_context_menu(position):
            menu.exec(self.table.viewport().mapToGlobal(position))
            menu.deleteLater()

    def apply_theme(self, palette):
        self._colors = {
            DrcSeverity.ERROR: getattr(palette, "status_error", "#c33d48"),
            DrcSeverity.WARNING: getattr(palette, "status_warning", "#ac6b16"),
            DrcSeverity.INFO: getattr(palette, "accent", "#2a6db1"),
            DrcSeverity.WAIVED: getattr(palette, "text_muted", "#727681"),
        }
        self.summary.setStyleSheet(f"color: {self._colors[DrcSeverity.WAIVED]};")
        for row, finding in enumerate(self._visible_findings):
            self.table.item(row, 0).setForeground(QColor(self._colors[finding.severity]))
