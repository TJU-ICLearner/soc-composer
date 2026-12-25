"""Project navigation and commands for files, modules, and instances."""

from collections import Counter
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from rtl_studio.core.models import InstanceStatus
from rtl_studio.core.project import Project
from rtl_studio.gui.i18n import tr
from rtl_studio.gui.theme import ThemePalette, current_palette


_KEY_ROLE = Qt.ItemDataRole.UserRole
_ERROR_ROLE = Qt.ItemDataRole.UserRole + 1
_SECTIONS = {
    "files": ("RTL FILES", "(no RTL imported)"),
    "modules": ("MODULES", "(no modules parsed)"),
    "instances": ("INSTANCES", "(no instances)"),
}


class ProjectExplorerWidget(QWidget):
    add_instance_requested = Signal(str)
    instantiate_module_requested = Signal(str)
    edit_instance_requested = Signal(str)
    rename_instance_requested = Signal(str)
    remove_instance_requested = Signal(str)
    locate_instance_requested = Signal(str)
    remove_rtl_file_requested = Signal(str)
    settings_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._palette = current_palette()

        self.title_label = QLabel()
        self.title_label.setObjectName("projectExplorerTitle")
        self.instance_count_label = QLabel()
        self.instance_count_label.setObjectName("projectExplorerCount")
        header = QHBoxLayout()
        header.addWidget(self.title_label)
        header.addStretch()
        header.addWidget(self.instance_count_label)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.tree.setHorizontalScrollMode(QTreeWidget.ScrollMode.ScrollPerPixel)
        self.tree.setVerticalScrollMode(QTreeWidget.ScrollMode.ScrollPerPixel)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        self.tree.itemDoubleClicked.connect(self._activate_item)
        self.tree.itemSelectionChanged.connect(self._update_remove_button)

        self.add_button = QPushButton()
        self.add_button.setObjectName("primaryButton")
        self.add_button.clicked.connect(self._add_instance)
        self.remove_button = QPushButton()
        self.remove_button.setObjectName("dangerButton")
        self.remove_button.clicked.connect(self._remove_instance)
        self.settings_button = QPushButton()
        self.settings_button.clicked.connect(self.settings_requested.emit)
        actions = QHBoxLayout()
        actions.addWidget(self.add_button)
        actions.addWidget(self.remove_button)
        actions.addStretch()
        actions.addWidget(self.settings_button)

        layout = QVBoxLayout(self)
        layout.addLayout(header)
        layout.addWidget(self.tree)
        layout.addLayout(actions)
        self.refresh(Project())
        self.retranslate_ui()

    def retranslate_ui(self):
        self.title_label.setText(tr("PROJECT EXPLORER"))
        self.tree.setHeaderLabels([tr("Name"), tr("Summary")])
        self.add_button.setText(tr("+ Instance"))
        self.remove_button.setText(tr("Remove"))
        self.settings_button.setText(tr("Settings"))
        for index in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(index)
            kind, _ = self._item_key(group)
            self._translate_section(group, kind)

    def _translate_section(self, group, kind):
        label, placeholder = _SECTIONS[kind]
        empty = self._item_key(group.child(0)) is None
        count = 0 if empty else group.childCount()
        group.setText(0, f"{tr(label)} ({count})")
        if empty:
            group.child(0).setText(0, tr(placeholder))
        if kind == "instances":
            self.instance_count_label.setText(tr("{count} inst", count=count))

    @staticmethod
    def _item_key(item):
        return item.data(0, _KEY_ROLE) if item is not None else None

    def _selected_key(self, section):
        current = self.tree.currentItem()
        if current is not None and current.isSelected():
            key = self._item_key(current)
            if key and key[0] == section:
                return key[1]
        for item in self.tree.selectedItems():
            key = self._item_key(item)
            if key and key[0] == section:
                return key[1]
        return ""

    def _add_instance(self):
        self.add_instance_requested.emit(self._selected_key("modules"))

    def _remove_instance(self):
        name = self._selected_key("instances")
        if name:
            self.remove_instance_requested.emit(name)

    def _update_remove_button(self):
        self.remove_button.setEnabled(bool(self._selected_key("instances")))

    def _activate_item(self, item, _column):
        kind, key = self._item_key(item) or ("", "")
        if kind == "modules" and key:
            self.instantiate_module_requested.emit(key)
        elif kind == "instances" and key:
            self.locate_instance_requested.emit(key)

    def _build_context_menu(self, position) -> QMenu:
        kind, key = self._item_key(self.tree.itemAt(position)) or ("", "")
        menu = QMenu(self)
        if kind == "files" and key:
            menu.addAction(tr("Copy File Path"), lambda: QApplication.clipboard().setText(key))
            menu.addAction(tr("Remove File From Project"), lambda: self.remove_rtl_file_requested.emit(key))
        elif kind == "modules" and key:
            menu.addAction(tr("Instantiate Module..."), lambda: self.instantiate_module_requested.emit(key))
            menu.addAction(tr("Copy Module Name"), lambda: QApplication.clipboard().setText(key))
        elif kind == "instances" and key:
            menu.addAction(tr("Locate in Signals"), lambda: self.locate_instance_requested.emit(key))
            menu.addAction(tr("Rename Instance..."), lambda: self.rename_instance_requested.emit(key))
            menu.addAction(tr("Edit Parameters..."), lambda: self.edit_instance_requested.emit(key))
            menu.addAction(tr("Remove Instance"), lambda: self.remove_instance_requested.emit(key))
        else:
            add_action = menu.addAction(tr("Add Instance..."), lambda: self.add_instance_requested.emit(""))
            add_action.setEnabled(self.add_button.isEnabled())
            menu.addAction(tr("Project Settings..."), self.settings_requested.emit)
        return menu

    def _show_context_menu(self, position):
        menu = self._build_context_menu(position)
        menu.exec(self.tree.viewport().mapToGlobal(position))
        menu.deleteLater()

    def refresh(self, project: Project) -> None:
        vertical = self.tree.verticalScrollBar()
        horizontal = self.tree.horizontalScrollBar()
        vertical_value, horizontal_value = vertical.value(), horizontal.value()
        current_key = self._item_key(self.tree.currentItem())
        current_column = self.tree.currentColumn()
        selected_keys = {self._item_key(item) for item in self.tree.selectedItems()}
        expanded_sections = {
            self._item_key(item): item.isExpanded()
            for index in range(self.tree.topLevelItemCount())
            if (item := self.tree.topLevelItem(index)) is not None
        }

        files = project.ordered_rtl_files()
        modules = project.modules
        instances = project.instances
        module_counts = Counter(
            str(Path(module.source_file).resolve()) for module in modules.values() if module.source_file
        )
        items = {}

        def add_section(kind, count):
            group = QTreeWidgetItem(self.tree)
            group.setData(0, _KEY_ROLE, (kind, None))
            group.setFlags(Qt.ItemFlag.ItemIsEnabled)
            items[(kind, None)] = group
            if not count:
                empty = QTreeWidgetItem(group)
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
            return group

        def add_row(group, kind, key, name, summary):
            item = QTreeWidgetItem(group, [name, summary])
            item.setData(0, _KEY_ROLE, (kind, key))
            items[(kind, key)] = item
            return item

        with QSignalBlocker(self.tree), QSignalBlocker(self.tree.selectionModel()):
            self.tree.clear()
            group = add_section("files", len(files))
            for path in files:
                item = add_row(group, "files", path, Path(path).name, f"{module_counts[path]} mod")
                item.setToolTip(0, path)

            group = add_section("modules", len(modules))
            for name, module in sorted(modules.items()):
                add_row(group, "modules", name, name, f"{len(module.ports)}p / {len(module.parameters)}par")

            group = add_section("instances", len(instances))
            for name, instance in instances.items():
                summary = instance.module_name
                if instance.parameter_overrides:
                    summary += f" #({len(instance.parameter_overrides)})"
                has_error = instance.status != InstanceStatus.OK
                if has_error:
                    summary += " · ERROR"
                item = add_row(group, "instances", name, name, summary)
                if has_error:
                    item.setData(0, _ERROR_ROLE, True)
                    item.setToolTip(1, instance.status_message)

            for key, item in items.items():
                if key[1] is None:
                    self._translate_section(item, key[0])
                    item.setExpanded(expanded_sections.get(key, True))
                if key in selected_keys:
                    item.setSelected(True)
            if current_key in items:
                self.tree.setCurrentItem(
                    items[current_key], current_column, QItemSelectionModel.SelectionFlag.NoUpdate
                )

            self.apply_theme(self._palette)
            self.tree.doItemsLayout()
            vertical.setValue(min(vertical_value, vertical.maximum()))
            horizontal.setValue(min(horizontal_value, horizontal.maximum()))

        self.add_button.setEnabled(bool(modules))
        self._update_remove_button()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        for index in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(index)
            font = group.font(0)
            font.setBold(True)
            group.setFont(0, font)
            group.setForeground(0, QColor(palette.text_secondary))
            for column in range(self.tree.columnCount()):
                group.setBackground(column, QColor(palette.bg_group))
            for row in range(group.childCount()):
                item = group.child(row)
                if item.data(0, _ERROR_ROLE):
                    name_color = summary_color = palette.status_error
                else:
                    name_color = palette.text_primary if self._item_key(item) else palette.text_muted
                    summary_color = palette.text_secondary
                item.setForeground(0, QColor(name_color))
                item.setForeground(1, QColor(summary_color))
