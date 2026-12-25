"""IP catalog, source hierarchy, and Wrapper Instance controls."""

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QTreeWidgetItemIterator,
    QVBoxLayout,
    QWidget,
)

from rtl_studio.core.models import IpPackage
from rtl_studio.core.project import Project
from rtl_studio.gui.theme import ThemePalette, build_stylesheet, current_palette
from rtl_studio.parser.hierarchy import HierarchyNode, HierarchyReport, analyze_hierarchy, analyze_project_hierarchy

from . import _local_file_paths
from .i18n_guided import tr

_DROP_SUFFIXES = frozenset({".f", ".sv", ".v", ".rtlis", ".ldrit"})
_KEY = Qt.ItemDataRole.UserRole
_HIERARCHY_NODE = _KEY + 1


class Step1IpHierarchyPage(QWidget):
    """Request project edits while keeping source and Wrapper Instances in separate trees."""

    import_ip_filelist_requested = Signal()
    import_ip_folder_requested = Signal()
    import_rtl_files_requested = Signal()
    files_dropped = Signal(list)
    ip_top_changed = Signal(str, str)
    instantiate_module_requested = Signal(str)
    remove_ip_requested = Signal(str)
    reverse_import_top_requested = Signal(str)
    edit_instance_requested = Signal(str)
    remove_instance_requested = Signal(str)
    next_step_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("step1IpHierarchy")
        self.setAcceptDrops(True)
        self._project: Project | None = None
        self._hierarchy_report: HierarchyReport | None = None
        self._legacy_tops: set[str] = set()
        self._palette = current_palette()

        self.catalog_title = QLabel()
        self.import_filelist_button = QPushButton()
        self.import_folder_button = QPushButton()
        self.import_rtl_button = QPushButton()
        self.catalog_tree = QTreeWidget()
        self.top_module_label = QLabel()
        self.top_module_combo = QComboBox()
        self.top_module_label.setBuddy(self.top_module_combo)
        self.add_to_wrapper_button = QPushButton()
        self.remove_ip_button = QPushButton()

        self.hierarchy_title = QLabel()
        self.scope_label = QLabel()
        self.scope_combo = QComboBox()
        self.scope_combo.addItems(["", ""])
        self.scope_label.setBuddy(self.scope_combo)
        self.hierarchy_summary_label = QLabel()
        self.refresh_hierarchy_button = QPushButton()
        self.reverse_import_top_button = QPushButton()
        self.hierarchy_tree = QTreeWidget()

        self.instances_title = QLabel()
        self.instances_tree = QTreeWidget()
        self.instances_tree.setColumnCount(2)
        self.instances_tree.setHeaderHidden(True)
        self.instances_tree.setRootIsDecorated(False)
        self.instances_tree.setMaximumHeight(104)
        self.edit_instance_button = QPushButton()
        self.remove_instance_button = QPushButton()
        self.next_button = QPushButton()
        self.import_filelist_button.setObjectName("primaryButton")
        self.next_button.setObjectName("primaryButton")

        self._build_layout()
        self.import_filelist_button.clicked.connect(self.import_ip_filelist_requested.emit)
        self.import_folder_button.clicked.connect(self.import_ip_folder_requested.emit)
        self.import_rtl_button.clicked.connect(self.import_rtl_files_requested.emit)
        self.next_button.clicked.connect(self.next_step_requested.emit)
        self.catalog_tree.currentItemChanged.connect(self._catalog_selection_changed)
        self.top_module_combo.currentTextChanged.connect(self._request_top_change)
        self.add_to_wrapper_button.clicked.connect(self._request_instantiate)
        self.remove_ip_button.clicked.connect(self._request_remove_ip)
        self.scope_combo.currentIndexChanged.connect(self._refresh_hierarchy)
        self.refresh_hierarchy_button.clicked.connect(self._refresh_hierarchy)
        self.hierarchy_tree.currentItemChanged.connect(self._update_reverse_action)
        self.reverse_import_top_button.clicked.connect(self._request_reverse_import)
        self.instances_tree.currentItemChanged.connect(self._update_instance_actions)
        self.edit_instance_button.clicked.connect(self._request_edit_instance)
        self.remove_instance_button.clicked.connect(self._request_remove_instance)

        self.apply_theme(self._palette)
        self.refresh(None)

    def _build_layout(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        catalog = QWidget()
        left = QVBoxLayout(catalog)
        left.setContentsMargins(0, 0, 8, 0)
        left.addWidget(self.catalog_title)
        imports = QHBoxLayout()
        imports.addWidget(self.import_filelist_button)
        imports.addWidget(self.import_folder_button)
        imports.addWidget(self.import_rtl_button)
        imports.addStretch()
        left.addLayout(imports)
        left.addWidget(self.catalog_tree, 1)
        top = QHBoxLayout()
        top.addWidget(self.top_module_label)
        top.addWidget(self.top_module_combo, 1)
        left.addLayout(top)
        actions = QHBoxLayout()
        actions.addWidget(self.add_to_wrapper_button)
        actions.addWidget(self.remove_ip_button)
        actions.addStretch()
        left.addLayout(actions)

        hierarchy = QWidget()
        right = QVBoxLayout(hierarchy)
        right.setContentsMargins(8, 0, 0, 0)
        heading = QHBoxLayout()
        heading.addWidget(self.hierarchy_title, 1)
        heading.addWidget(self.scope_label)
        heading.addWidget(self.scope_combo)
        right.addLayout(heading)
        self.hierarchy_summary_label.setWordWrap(True)
        right.addWidget(self.hierarchy_summary_label)
        actions = QHBoxLayout()
        actions.addWidget(self.refresh_hierarchy_button)
        actions.addWidget(self.reverse_import_top_button)
        actions.addStretch()
        right.addLayout(actions)
        right.addWidget(self.hierarchy_tree, 1)

        splitter.addWidget(catalog)
        splitter.addWidget(hierarchy)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)

        for title in (self.catalog_title, self.hierarchy_title, self.instances_title):
            title.setProperty("guidedHeading", True)
        for tree in (self.catalog_tree, self.hierarchy_tree, self.instances_tree):
            tree.setUniformRowHeights(True)
            tree.setAlternatingRowColors(True)
            tree.setAllColumnsShowFocus(True)

        instances = QWidget()
        instances.setObjectName("wrapperInstancesStrip")
        strip = QVBoxLayout(instances)
        strip.setContentsMargins(12, 8, 12, 8)
        strip.addWidget(self.instances_title)
        instance_actions = QHBoxLayout()
        instance_actions.addWidget(self.instances_tree, 1)
        instance_actions.addWidget(self.edit_instance_button)
        instance_actions.addWidget(self.remove_instance_button)
        instance_actions.addWidget(self.next_button)
        strip.addLayout(instance_actions)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.addWidget(splitter, 1)
        layout.addWidget(instances)

    def refresh(self, project: Project | None) -> None:
        self._project = project
        self.next_button.setEnabled(project is not None)
        self.retranslate_ui()
        self._refresh_hierarchy()

    def retranslate_ui(self) -> None:
        for widget, label in (
            (self.catalog_title, "IP LIBRARY"),
            (self.import_filelist_button, "+ Import filelist.f..."),
            (self.import_folder_button, "+ Import IP Folder..."),
            (self.import_rtl_button, "+ Import RTL Files..."),
            (self.top_module_label, "Top Module"),
            (self.add_to_wrapper_button, "+ Add to Wrapper Canvas"),
            (self.remove_ip_button, "Remove IP"),
            (self.hierarchy_title, "DESIGN HIERARCHY"),
            (self.scope_label, "Scope"),
            (self.refresh_hierarchy_button, "Refresh Hierarchy"),
            (self.reverse_import_top_button, "Reverse-Import Top as Wrapper"),
            (self.edit_instance_button, "Edit Params..."),
            (self.remove_instance_button, "Remove"),
            (self.next_button, "Next: IP Interconnect →"),
        ):
            widget.setText(tr(label))
        self.catalog_tree.setHeaderLabels([tr(s) for s in ("IP Name", "Top Module", "Files / Internal", "Status")])
        self.hierarchy_tree.setHeaderLabels([tr(s) for s in ("Hierarchy", "Module", "Parameters", "Ports")])
        self.scope_combo.setItemText(0, tr("Selected IP"))
        self.scope_combo.setItemText(1, tr("Full Project"))
        self._populate_catalog()
        self._populate_instances()
        self._sync_catalog_actions()
        self._update_hierarchy_summary()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.setStyleSheet(build_stylesheet(palette) + f"""
            #step1IpHierarchy QLabel {{ color: {palette.text_primary}; }}
            #step1IpHierarchy QLabel[guidedHeading="true"] {{ font-weight: 700; }}
            #wrapperInstancesStrip {{
                background: {palette.bg_panel_alt}; border: 1px solid {palette.border}; border-radius: 6px;
            }}
        """)
        for item in QTreeWidgetItemIterator(self.hierarchy_tree):
            row = item.value()
            if row.data(0, _HIERARCHY_NODE).is_blackbox:
                row.setForeground(1, QColor(palette.status_warning))

    @staticmethod
    def _current_key(tree: QTreeWidget) -> str | None:
        item = tree.currentItem()
        return item.data(0, _KEY) if item is not None else None

    def _populate_catalog(self) -> None:
        tree = self.catalog_tree
        selected = self._current_key(tree)
        with QSignalBlocker(tree):
            tree.clear()
            if self._project and self._project.ip_packages:
                for ip in sorted(self._project.ip_packages.values(), key=lambda ip: ip.ip_name):
                    status = "No Top Module"
                    if ip.top_module in self._project.modules:
                        status = "Review diagnostics" if ip.diagnostics else "Top Module ready"
                    counts = f"{len(ip.rtl_files)} / {len(ip.internal_modules)}"
                    item = QTreeWidgetItem(tree, [ip.ip_name, ip.top_module, counts, tr(status)])
                    item.setData(0, _KEY, ip.ip_name)
                    item.setToolTip(0, ip.filelist_path or ip.ip_name)
                    item.setToolTip(1, ip.top_module)
                    item.setToolTip(2, "\n".join(ip.rtl_files))
                    item.setToolTip(3, "\n".join(ip.diagnostics))
                    if ip.ip_name == selected:
                        tree.setCurrentItem(item)
                if tree.currentItem() is None:
                    tree.setCurrentItem(tree.topLevelItem(0))
            elif self._project and self._project.modules:
                group = QTreeWidgetItem(tree, [tr("Loaded Modules (Legacy / Direct RTL)")])
                group.setFirstColumnSpanned(True)
                group.setFlags(Qt.ItemFlag.ItemIsEnabled)
                for module in sorted(self._project.modules.values(), key=lambda module: module.module_name):
                    item = QTreeWidgetItem(group, [module.module_name, "", "", str(module.parse_status)])
                    item.setData(0, _KEY, module.module_name)
                    item.setToolTip(0, module.source_file)
                    if module.module_name == selected:
                        tree.setCurrentItem(item)
                group.setExpanded(True)
            else:
                hint = QTreeWidgetItem(tree, [tr("Import filelist.f, an IP folder, or RTL files to populate the IP library.")])
                hint.setFirstColumnSpanned(True)
                hint.setFlags(Qt.ItemFlag.ItemIsEnabled)

    def _populate_instances(self) -> None:
        tree = self.instances_tree
        selected = self._current_key(tree)
        instances = self._project.instances if self._project is not None else {}
        self.instances_title.setText(tr("WRAPPER IP INSTANCES ({count})", count=len(instances)))
        with QSignalBlocker(tree):
            tree.clear()
            for name, instance in instances.items():
                overrides = instance.parameter_overrides
                badge = tr("{count} override(s)", count=len(overrides)) if overrides else ""
                item = QTreeWidgetItem(tree, [f"{name} : {instance.module_name}", badge])
                item.setData(0, _KEY, name)
                item.setToolTip(1, "\n".join(f"{key}={value}" for key, value in overrides.items()))
                if name == selected:
                    tree.setCurrentItem(item)
        tree.resizeColumnToContents(0)
        self._update_instance_actions()

    def _selected_ip(self) -> IpPackage | None:
        if self._project is not None:
            return self._project.ip_packages.get(self._current_key(self.catalog_tree))
        return None

    def wrapper_modules(self) -> set[str]:
        if self._project is None:
            return set()
        packages = self._project.ip_packages.values()
        boundaries = {ip.top_module for ip in packages} if packages else self._legacy_tops
        return self._project.modules.keys() & boundaries

    def _selected_wrapper_module(self) -> str:
        ip = self._selected_ip()
        selected = ip.top_module if ip is not None else self._current_key(self.catalog_tree)
        return selected if selected in self.wrapper_modules() else ""

    def _sync_catalog_actions(self) -> None:
        ip = self._selected_ip()
        with QSignalBlocker(self.scope_combo):
            if ip is None:
                self.scope_combo.setCurrentIndex(1)
            elif not self.scope_combo.isEnabled():
                self.scope_combo.setCurrentIndex(0)
            self.scope_combo.setEnabled(ip is not None)
        with QSignalBlocker(self.top_module_combo):
            self.top_module_combo.clear()
            if ip is not None:
                self.top_module_combo.addItems(ip.candidate_tops)
                if ip.top_module and ip.top_module not in ip.candidate_tops:
                    self.top_module_combo.addItem(ip.top_module)
                self.top_module_combo.setCurrentIndex(self.top_module_combo.findText(ip.top_module))
        self.top_module_combo.setEnabled(self.top_module_combo.count() > 0)
        self.add_to_wrapper_button.setEnabled(bool(self._selected_wrapper_module()))
        self.remove_ip_button.setEnabled(ip is not None)

    def _catalog_selection_changed(self) -> None:
        was_scoped = self.scope_combo.currentIndex() == 0
        self._sync_catalog_actions()
        if was_scoped or self.scope_combo.currentIndex() == 0:
            self._refresh_hierarchy()

    def _request_top_change(self, top: str) -> None:
        ip = self._selected_ip()
        if ip is not None and top in ip.candidate_tops and top != ip.top_module:
            self.ip_top_changed.emit(ip.ip_name, top)

    def _request_instantiate(self) -> None:
        if module := self._selected_wrapper_module():
            self.instantiate_module_requested.emit(module)

    def _request_remove_ip(self) -> None:
        if ip := self._selected_ip():
            self.remove_ip_requested.emit(ip.ip_name)

    def _refresh_hierarchy(self) -> None:
        project = self._project
        ip = self._selected_ip() if self.scope_combo.currentIndex() == 0 else None
        self._legacy_tops.clear()
        if project is None:
            report = None
        elif ip is not None:
            report = analyze_hierarchy(
                ip.rtl_files, include_paths=ip.include_paths, defines=ip.defines,
                top_modules=[ip.top_module] if ip.top_module else [],
            )
        else:
            report = analyze_project_hierarchy(project)
            if not project.ip_packages:
                # Persisted definitions can still establish legacy boundaries when RTL is missing.
                children = {dep for module in project.modules.values() for dep in module.dependencies}
                offline_tops = project.modules.keys() - set(report.all_modules) - children
                self._legacy_tops = set(report.top_candidates) | offline_tops

        tree = self.hierarchy_tree
        selected = self._current_key(tree)
        expanded = {item.value().data(0, _KEY): item.value().isExpanded() for item in QTreeWidgetItemIterator(tree)}
        with QSignalBlocker(tree):
            tree.clear()
            if report is not None:
                for root in report.roots:
                    self._add_hierarchy_node(tree, root, selected, expanded)
        self._hierarchy_report = report
        self._update_hierarchy_summary()
        self._update_reverse_action()
        self.add_to_wrapper_button.setEnabled(bool(self._selected_wrapper_module()))

    def _add_hierarchy_node(
        self, parent: QTreeWidget | QTreeWidgetItem, node: HierarchyNode,
        selected: str | None, expanded: dict[str, bool],
    ) -> None:
        params = ", ".join(f"{name}={value}" for name, value in node.parameters.items())
        module = f"{node.module_name} [blackbox]" if node.is_blackbox else node.module_name
        item = QTreeWidgetItem(parent, [node.instance_name, module, params, str(node.port_count)])
        item.setData(0, _KEY, node.hierarchical_path)
        item.setData(0, _HIERARCHY_NODE, node)
        item.setToolTip(0, node.hierarchical_path)
        if node.source_file:
            item.setToolTip(1, f"{node.source_file}:{node.source_line}")
        item.setToolTip(2, params)
        if node.is_blackbox:
            item.setForeground(1, QColor(self._palette.status_warning))
        for child in node.children:
            self._add_hierarchy_node(item, child, selected, expanded)
        item.setExpanded(expanded.get(node.hierarchical_path, isinstance(parent, QTreeWidget)))
        if node.hierarchical_path == selected:
            self.hierarchy_tree.setCurrentItem(item)

    def _update_hierarchy_summary(self) -> None:
        report = self._hierarchy_report
        roots, nodes, depth = (len(report.roots), report.total_instances, report.max_depth) if report else (0, 0, 0)
        self.hierarchy_summary_label.setText(tr("{roots} top(s) · {inst} node(s) · depth {d}", roots=roots, inst=nodes, d=depth))
        self.hierarchy_summary_label.setToolTip("\n".join(report.diagnostics) if report else "")

    def _reverse_target(self) -> str:
        item = self.hierarchy_tree.currentItem()
        node = item.data(0, _HIERARCHY_NODE) if item is not None else None
        return node.module_name if node is not None and not node.is_blackbox else ""

    def _update_reverse_action(self) -> None:
        self.reverse_import_top_button.setEnabled(bool(self._reverse_target()))

    def _request_reverse_import(self) -> None:
        if target := self._reverse_target():
            self.reverse_import_top_requested.emit(target)

    def _update_instance_actions(self) -> None:
        selected = self._current_key(self.instances_tree) is not None
        self.edit_instance_button.setEnabled(selected)
        self.remove_instance_button.setEnabled(selected)

    def _request_edit_instance(self) -> None:
        if name := self._current_key(self.instances_tree):
            self.edit_instance_requested.emit(name)

    def _request_remove_instance(self) -> None:
        if name := self._current_key(self.instances_tree):
            self.remove_instance_requested.emit(name)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if _local_file_paths(event.mimeData(), _DROP_SUFFIXES):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = _local_file_paths(event.mimeData(), _DROP_SUFFIXES)
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)
        else:
            event.ignore()
