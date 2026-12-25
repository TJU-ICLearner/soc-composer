"""Preview and selectively apply smart batch connections."""

import re
from dataclasses import replace

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from rtl_studio.core.models import PortDirection, make_inst_ref, make_top_ref
from rtl_studio.core.project import Project
from rtl_studio.core.smart_wiring import (
    BatchWiringPlan,
    apply_wiring_plan,
    plan_bus_bundle_match,
    plan_clock_reset_broadcast,
    plan_exact_name_match,
    plan_regex_prefix_match,
)
from rtl_studio.gui.i18n_signals import get_language, tr

from ..theme import ThemePalette, build_stylesheet, current_palette


_MODES = ("Exact Name Match", "Clock / Reset Broadcast", "Regex / Prefix Match", "Bus / Interface Bundle")


class SmartWiringDialog(QDialog):
    def __init__(self, project: Project, parent: QWidget | None = None):
        super().__init__(parent)
        self.project = project
        self.applied_count = 0
        self._plan = BatchWiringPlan()
        self._form_labels: list[tuple[QLabel, str]] = []
        self._status_message: tuple[str, dict] = ("", {})
        self.resize(900, 540)

        self.mode_combo = QComboBox()
        self.mode_combo.addItems(_MODES)
        self.options = QStackedWidget()
        self.include_top = QCheckBox()
        self.include_top.setChecked(True)
        self._add_options(("", self.include_top))

        drivers = sorted([
            make_top_ref(port.port_name) for port in project.top_ports.values()
            if port.direction == PortDirection.INPUT and port.width == 1 and port.type_ok
        ] + [
            make_inst_ref(owner, port.port_name)
            for owner, instance in project.instances.items() for port in instance.resolved_ports
            if port.direction == PortDirection.OUTPUT and port.width == 1 and port.type_ok
        ])
        self.clock_source = self._selector(drivers, automatic="Detect automatically")
        self.reset_source = self._selector(drivers, automatic="Detect automatically")
        self._add_options(("Clock source", self.clock_source), ("Reset source", self.reset_source))

        self.source_pattern = QLineEdit(r"^m_(.+)$")
        self.target_pattern = QLineEdit(r"^s_(.+)$")
        owners = ["TOP", *sorted(project.instances)]
        self.regex_source_owner = self._selector(owners, automatic="Any owner")
        self.regex_target_owner = self._selector(owners, automatic="Any owner")
        self._add_options(
            ("Source pattern", self.source_pattern), ("Target pattern", self.target_pattern),
            ("Source owner", self.regex_source_owner), ("Target owner", self.regex_target_owner),
        )

        self.bus_source_owner = self._selector(owners)
        self.bus_target_owner = self._selector(owners)
        if len(owners) > 1:
            self.bus_target_owner.setCurrentIndex(1)
        self.source_prefix = QLineEdit()
        self.target_prefix = QLineEdit()
        self._add_options(
            ("Source owner", self.bus_source_owner), ("Target owner", self.bus_target_owner),
            ("Source prefix", self.source_prefix), ("Target prefix", self.target_prefix),
        )

        self.table = QTableWidget(0, 6)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)

        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.preview_button = QPushButton()
        self.preview_button.setDefault(True)
        self.apply_button = QPushButton()
        self.apply_button.setObjectName("primaryButton")
        self.close_button = QPushButton()
        buttons = QHBoxLayout()
        buttons.addWidget(self.preview_button)
        buttons.addStretch()
        buttons.addWidget(self.close_button)
        buttons.addWidget(self.apply_button)
        header = QFormLayout()
        header.addRow("Wiring mode", self.mode_combo)
        self._form_labels.append((header.labelForField(self.mode_combo), "Wiring mode"))
        layout = QVBoxLayout(self)
        layout.addLayout(header)
        layout.addWidget(self.options)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.status)
        layout.addLayout(buttons)

        self.mode_combo.currentIndexChanged.connect(self.options.setCurrentIndex)
        for combo in (self.mode_combo, self.clock_source, self.reset_source, self.regex_source_owner,
                      self.regex_target_owner, self.bus_source_owner, self.bus_target_owner):
            combo.currentIndexChanged.connect(self._clear_preview)
        for edit in (self.source_pattern, self.target_pattern, self.source_prefix, self.target_prefix):
            edit.textChanged.connect(self._clear_preview)
        self.include_top.toggled.connect(self._clear_preview)
        self.preview_button.clicked.connect(self.preview_plan)
        self.apply_button.clicked.connect(self.apply_selected)
        self.close_button.clicked.connect(self.reject)
        self.table.itemChanged.connect(self._update_apply_button)
        self.retranslate_ui()
        self.apply_theme(None)

    def retranslate_ui(self):
        self.setWindowTitle(tr("Smart Wiring"))
        with QSignalBlocker(self.mode_combo):
            for index, mode in enumerate(_MODES):
                self.mode_combo.setItemText(index, tr(mode))
        self.include_top.setText(tr("Use top-level inputs as drivers"))
        for label, text in self._form_labels:
            label.setText(tr(text))
        for selectors, label in (
            ((self.clock_source, self.reset_source), "Detect automatically"),
            ((self.regex_source_owner, self.regex_target_owner), "Any owner"),
        ):
            for selector in selectors:
                with QSignalBlocker(selector):
                    selector.setItemText(0, tr(label))
        self.table.setHorizontalHeaderLabels([
            tr("Apply"), "Source", "Destination", "Mapping", tr("Rule"), tr("Status/Reason"),
        ])
        self.preview_button.setText(tr("Preview Plan"))
        self.close_button.setText(tr("Cancel") if get_language() == "zh" else "Close")
        self._update_preview_labels()
        self._set_status(*self._status_message)
        self._update_apply_button()

    @staticmethod
    def _selector(values, *, automatic=None):
        selector = QComboBox()
        if automatic is not None:
            selector.addItem(automatic, None)
        for value in values:
            selector.addItem(value, value)
        return selector

    def _add_options(self, *fields):
        page = QWidget()
        layout = QFormLayout(page)
        for label, widget in fields:
            layout.addRow(label, widget)
            if label:
                self._form_labels.append((layout.labelForField(widget), label))
        self.options.addWidget(page)

    def _build_plan(self):
        match self.mode_combo.currentIndex():
            case 0:
                return plan_exact_name_match(self.project, include_top=self.include_top.isChecked())
            case 1:
                return plan_clock_reset_broadcast(
                    self.project, clock_source=self.clock_source.currentData(), reset_source=self.reset_source.currentData(),
                )
            case 2:
                return plan_regex_prefix_match(
                    self.project, source_pattern=self.source_pattern.text(), target_pattern=self.target_pattern.text(),
                    source_owner=self.regex_source_owner.currentData(), target_owner=self.regex_target_owner.currentData(),
                )
            case 3:
                source = self.bus_source_owner.currentData()
                target = self.bus_target_owner.currentData()
                if source == target:
                    raise ValueError("Choose two different bundle owners.")
                return plan_bus_bundle_match(
                    self.project, source_owner=source, target_owner=target,
                    source_prefix=self.source_prefix.text().strip(), target_prefix=self.target_prefix.text().strip(),
                )

    def _clear_preview(self):
        self._plan = BatchWiringPlan()
        self.table.setRowCount(0)
        self._set_status("")
        self._update_apply_button()

    def _set_status(self, message: str, values: dict | None = None):
        self._status_message = (message, values or {})
        self.status.setText(tr(message, **self._status_message[1]))

    def preview_plan(self):
        self._clear_preview()
        try:
            self._plan = self._build_plan()
        except (ValueError, re.error) as error:
            self._set_status(str(error))
            return

        rows = self._plan.proposals + self._plan.skipped
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(rows))
            for index, proposal in enumerate(rows):
                check = QTableWidgetItem()
                if proposal.valid:
                    check.setFlags(check.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    check.setCheckState(Qt.CheckState.Checked)
                else:
                    check.setFlags(check.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                self.table.setItem(index, 0, check)
                for column, value in enumerate((proposal.source, proposal.destination, proposal.width_mapping), 1):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    self.table.setItem(index, column, item)
                self.table.setItem(index, 4, QTableWidgetItem())
                self.table.setItem(index, 5, QTableWidgetItem())
        self._update_preview_labels()
        self._paint_rows()
        self._set_status("{ready} ready, {skipped} skipped", {
            "ready": self._plan.valid_count, "skipped": self._plan.skipped_count,
        })
        self._update_apply_button()

    def _update_preview_labels(self):
        with QSignalBlocker(self.table):
            for row, proposal in enumerate(self._plan.proposals + self._plan.skipped):
                detail = proposal.reason if proposal.valid else (proposal.conflict_reason or proposal.reason)
                prefix = "Matching signal "
                if detail.startswith(prefix):
                    detail = tr("Matching signal {signal}", signal=detail[len(prefix):])
                else:
                    detail = tr(detail)
                status = tr("Ready" if proposal.valid else "Skipped")
                if detail:
                    status += f" · {detail}"
                for column, value in ((4, tr(proposal.rule)), (5, status)):
                    item = self.table.item(row, column)
                    item.setText(value)
                    item.setToolTip(value)

    def _selected(self):
        return [
            proposal for index, proposal in enumerate(self._plan.proposals)
            if proposal.valid and self.table.item(index, 0).checkState() == Qt.CheckState.Checked
        ]

    def _update_apply_button(self):
        count = len(self._selected())
        self.apply_button.setText(tr("Apply Selected ({n})", n=count))
        self.apply_button.setEnabled(count > 0)

    def apply_selected(self):
        selected = self._selected()
        if selected:
            count, errors = apply_wiring_plan(self.project, replace(self._plan, proposals=selected, skipped=[]))
            self.applied_count += count
            if errors:
                self._clear_preview()
                self._set_status("Connected {n}\n{errors}", {"n": count, "errors": "\n".join(errors)})
            else:
                self.accept()

    def _paint_rows(self):
        with QSignalBlocker(self.table):
            for index, proposal in enumerate(self._plan.proposals + self._plan.skipped):
                foreground = self._palette.status_connected if proposal.valid else self._palette.status_warning
                background = self._palette.banner_ok_bg if proposal.valid else self._palette.banner_warn_bg
                for column in range(self.table.columnCount()):
                    item = self.table.item(index, column)
                    item.setBackground(QColor(background))
                    if column == self.table.columnCount() - 1:
                        item.setForeground(QColor(foreground))

    def apply_theme(self, palette: ThemePalette | None):
        self._palette = palette or current_palette()
        self.setStyleSheet(build_stylesheet(self._palette))
        self._paint_rows()
