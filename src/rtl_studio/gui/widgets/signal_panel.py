"""Read-only project views for signal endpoints and connection intents."""

from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Literal

from PySide6.QtCore import QItemSelectionModel, QPoint, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPushButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from rtl_studio.core.models import (
    Connection, ConnectionStatus, Net, NetStatus, NetType, PortDirection, PortInfo,
    TopPort, make_inst_ref, make_top_ref,
)
from rtl_studio.core.project import Project
from rtl_studio.gui.i18n_signals import get_language, tr


_COLUMNS = {
    "output": ("Count", "Connected Targets"),
    "input": ("Connected Source",),
    "inout": ("Net", "Net Members"),
}
_COLUMN_WIDTHS = {
    "output": (80, 68, 82, 42, 48, 42, None, 86),
    "input": (80, 72, 84, 42, 48, None, 86),
    "inout": (80, 68, 72, 42, 48, 64, None, 86),
}
_TOP_DIRECTIONS = {"output": PortDirection.INPUT, "input": PortDirection.OUTPUT, "inout": PortDirection.INOUT}
_FILTERS = ("All", "Connected", "Unconnected", "STALE", "TIED", "OPEN", "UNKNOWN", "CONFLICT")
_GROUPS = ("By Instance", "By Module", "No Grouping")
_STATUS_ORDER = {status: index for index, status in enumerate(
    ("UNCONNECTED", "OPEN", "UNKNOWN", "CONFLICT", "STALE", "TIED", "CONNECTED")
)}
_CONNECTED = {"CONNECTED", "TIED"}
_REF_ROLE = Qt.ItemDataRole.UserRole
_GROUP_ROLE = Qt.ItemDataRole.UserRole + 1
_TOP_ACTIONS = {"output": "Output to Top Port", "input": "Input from Top Port"}
_CLICK_HINTS = {
    "output": "Click an output signal to select the source, then click a target in Input Signals.",
    "input": "Select a source in Output Signals, then click an input signal to connect it.",
    "inout": "Click an inout signal to select it, then click another inout signal to connect them.",
}
_CLICK_HINT_OFF = (
    "Click Connect is OFF — click a row to inspect it. Turn on Click Connect (top bar) to connect by clicking."
)


@dataclass(frozen=True)
class _SignalRow:
    ref: str
    cells: tuple[str, ...]
    type_ok: bool
    width: int | None
    net_id: str | None
    can_disconnect: bool

    @property
    def status(self) -> str:
        return self.cells[-1]


class SignalPanelWidget(QWidget):
    endpoint_clicked = Signal(str)
    view_details_requested = Signal(str)
    output_to_top_requested = Signal(str)
    input_from_top_requested = Signal(str)
    connect_with_mapping_requested = Signal(str)
    disconnect_requested = Signal(list)
    rename_net_requested = Signal(str)
    set_tie_off_requested = Signal(str)
    clear_tie_off_requested = Signal(str)
    select_inout_source_requested = Signal(str)
    add_top_inout_requested = Signal()

    def __init__(
        self, mode: Literal["output", "input", "inout"], parent: QWidget | None = None,
        *, project: Project | None = None,
    ):
        super().__init__(parent)
        if mode not in _COLUMNS:
            raise ValueError(f"Unknown signal panel mode: {mode!r}")
        self.mode = mode
        self.project = project
        self._columns = ("Instance", "Module", "Port", "Width", "Type", *_COLUMNS[mode], "Status")
        self._rows: dict[str, _SignalRow] = {}
        self._items: dict[str, QTreeWidgetItem] = {}
        self._collapsed_groups: set[tuple[str, str]] = set()
        self._sort_col = 0
        self._sort_asc = True
        self._active_ref: str | None = None
        self._theme = None
        self._click_connect_enabled = False

        self.title_label = QLabel()
        font = self.title_label.font()
        font.setBold(True)
        self.title_label.setFont(font)
        self.summary_label = QLabel()
        self.search_edit = QLineEdit()
        self.search_edit.setClearButtonEnabled(True)
        self.filter_combo = QComboBox()
        for key in _FILTERS:
            self.filter_combo.addItem(key, key)
        self.group_combo = QComboBox()
        for key in _GROUPS:
            self.group_combo.addItem(key, key)
        self.group_combo.setVisible(mode != "inout")

        header_layout = QHBoxLayout()
        header_layout.addWidget(self.title_label)
        header_layout.addWidget(self.summary_label)
        header_layout.addStretch()
        filters = QHBoxLayout()
        filters.addWidget(self.search_edit, 1)
        filters.addWidget(self.filter_combo)
        filters.addWidget(self.group_combo)
        self.action_button = None
        if mode != "inout":
            self.action_button = QPushButton()
            self.action_button.clicked.connect(self._emit_top_request)
            header_layout.addWidget(self.action_button)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(self._columns))
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(42)
        for column, width in enumerate(_COLUMN_WIDTHS[mode]):
            if width is None:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
            else:
                header.resizeSection(column, width)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)

        self.hint_label = QLabel()
        self.hint_label.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addLayout(header_layout)
        layout.addLayout(filters)
        layout.addWidget(self.tree, 1)
        layout.addWidget(self.hint_label)

        self.search_edit.textChanged.connect(self._rebuild_tree)
        self.filter_combo.currentIndexChanged.connect(self._rebuild_tree)
        self.group_combo.currentIndexChanged.connect(self._rebuild_tree)
        header.sectionClicked.connect(self._sort_clicked)
        self.tree.itemExpanded.connect(self._remember_group)
        self.tree.itemCollapsed.connect(self._remember_group)
        self.tree.itemSelectionChanged.connect(self._update_action)
        self.tree.itemClicked.connect(self._emit_endpoint_clicked)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        self.retranslate_ui()
        self.refresh()

    def retranslate_ui(self):
        self.title_label.setText(tr(f"{self.mode.upper()} SIGNALS"))
        search = f"Search signals for {self.mode}" if get_language() == "zh" else "Search signals"
        self.search_edit.setPlaceholderText(tr(search))
        self.filter_combo.setAccessibleName(tr("Status filter"))
        self.group_combo.setAccessibleName(tr("Signal grouping"))
        for combo in (self.filter_combo, self.group_combo):
            with QSignalBlocker(combo):
                for index in range(combo.count()):
                    key = combo.itemData(index)
                    combo.setItemText(index, key if key in _STATUS_ORDER else tr(key))
        # Sort and row logic continue to use the original column names.
        for index, column in enumerate(self._columns):
            label = tr(column) if column in {"Count", "Connected Targets", "Connected Source", "Net Members"} else column
            self.tree.headerItem().setText(index, label)
        if self.action_button is not None:
            self.action_button.setText(tr(_TOP_ACTIONS[self.mode]))
        self.set_click_connect_enabled(self._click_connect_enabled)
        self._update_summary()

    def refresh(self, project: Project | None = None):
        if project is not None:
            self.project = project
        self._rows = {row.ref: row for row in self._collect_rows()}
        self._rebuild_tree()

    def _collect_rows(self) -> Iterator[_SignalRow]:
        if self.project is None:
            return
        by_source = defaultdict(list)
        by_target = defaultdict(list)
        by_net = defaultdict(list)
        for conn in self.project.connections.values():
            by_source[conn.source].append(conn)
            by_target[conn.destination].append(conn)
            by_net[conn.net_id].append(conn)

        normal_nets = {}
        inout_nets = {}
        for net in self.project.nets.values():
            if net.net_type == NetType.INOUT:
                for ref in net.inout_members:
                    inout_nets.setdefault(ref, net)
            else:
                if net.driver is not None:
                    normal_nets.setdefault(net.driver, net)
                for ref in net.sinks:
                    normal_nets.setdefault(ref, net)

        for ref, instance, module, port in self._endpoints(self.project):
            normal = normal_nets.get(ref)
            tie_value = self.project.tie_offs.get(ref)
            conflict = False
            if self.mode == "output":
                connections = by_source.get(ref, ())
                detail = (str(len(connections)), ", ".join(conn.destination for conn in connections))
                net = normal
            elif self.mode == "input":
                connections = by_target.get(ref, ())
                sources = ", ".join(conn.source for conn in connections)
                detail = (tie_value if tie_value is not None else sources,)
                net = normal
            else:
                net = inout_nets.get(ref)
                conflict = normal is not None
                connections = by_net.get(net.net_id, ()) if net else ()
                detail = (net.net_name, ", ".join(net.inout_members)) if net else ("", "")

            if connections and net is None:
                net = self.project.nets.get(connections[0].net_id)
            status = self._status(port.type_ok, net, connections, tie_value, conflict)
            width = str(port.width) if port.width is not None else "—"
            data_type = getattr(port, "canonical_type", "") or port.data_type
            action_net = net or normal
            yield _SignalRow(
                ref, (instance, module, port.port_name, width, data_type, *detail, status),
                port.type_ok, port.width, action_net.net_id if action_net else None,
                bool(connections or action_net),
            )

    def _endpoints(self, project: Project) -> Iterator[tuple[str, str, str, PortInfo | TopPort]]:
        direction = PortDirection(self.mode.upper())
        for instance in project.instances.values():
            for port in instance.resolved_ports:
                if port.direction == direction:
                    ref = make_inst_ref(instance.instance_name, port.port_name)
                    yield ref, instance.instance_name, instance.module_name, port
        for port in project.top_ports.values():
            if port.direction == _TOP_DIRECTIONS[self.mode]:
                yield make_top_ref(port.port_name), "TOP", project.settings.top_module_name, port

    def _status(
        self, type_ok: bool, net: Net | None, connections: Sequence[Connection],
        tie_value: str | None, conflict: bool,
    ) -> str:
        if not type_ok:
            return "UNKNOWN"
        if conflict:
            return "CONFLICT"
        if self.mode == "input" and tie_value is not None:
            return "TIED"
        if (net and net.status == NetStatus.STALE) or any(conn.status == ConnectionStatus.STALE for conn in connections):
            return "STALE"
        if self.mode == "inout" and net is not None:
            return "OPEN" if len(net.inout_members) < 2 else "CONNECTED"
        return "CONNECTED" if connections else "UNCONNECTED"

    def _visible(self, row: _SignalRow, tokens: list[str], status_filter: str) -> bool:
        if status_filter == "Connected":
            matches_status = row.status in _CONNECTED
        else:
            matches_status = status_filter == "All" or row.status == status_filter.upper()
        searchable = " ".join((*row.cells, row.ref)).casefold()
        return matches_status and all(token in searchable for token in tokens)

    def _sort_key(self, row: _SignalRow):
        column = self._columns[self._sort_col]
        if column == "Status":
            return _STATUS_ORDER.get(row.status, 20), row.status, row.ref
        if column == "Width":
            return (row.width if row.width is not None else -1), row.ref
        value = row.cells[self._sort_col]
        return (int(value) if column == "Count" else value.casefold()), row.ref

    def _grouping(self) -> str:
        return "By Instance" if self.mode == "inout" else self.group_combo.currentData()

    def _remember_group(self, item: QTreeWidgetItem):
        name = item.data(0, _GROUP_ROLE)
        if name is not None:
            key = (self._grouping(), name)
            if item.isExpanded():
                self._collapsed_groups.discard(key)
            else:
                self._collapsed_groups.add(key)

    def _rebuild_tree(self):
        vertical = self.tree.verticalScrollBar()
        horizontal = self.tree.horizontalScrollBar()
        scroll_y, scroll_x = vertical.value(), horizontal.value()
        selected_refs = self._selected_refs()
        current_ref = self._item_ref(self.tree.currentItem())
        tokens = self.search_edit.text().casefold().split()
        status_filter = self.filter_combo.currentData()
        visible_rows = [row for row in self._rows.values() if self._visible(row, tokens, status_filter)]
        visible_rows.sort(key=self._sort_key, reverse=not self._sort_asc)
        grouping = self._grouping()

        with QSignalBlocker(self.tree):
            self.tree.clear()
            self._items.clear()
            self.tree.setRootIsDecorated(grouping != "No Grouping")
            if grouping == "No Grouping":
                for row in visible_rows:
                    self._add_row(self.tree, row)
            else:
                groups = defaultdict(list)
                for row in visible_rows:
                    groups[row.cells[0 if grouping == "By Instance" else 1]].append(row)
                for name in sorted(groups, key=str.casefold):
                    rows = groups[name]
                    group = QTreeWidgetItem(self.tree, [f"{name} · {len(rows)}"])
                    group.setData(0, _GROUP_ROLE, name)
                    group.setFlags(group.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                    font = group.font(0)
                    font.setBold(True)
                    group.setFont(0, font)
                    self._style_group(group)
                    for row in rows:
                        self._add_row(group, row)
                    group.setExpanded((grouping, name) not in self._collapsed_groups)
            if current_ref in self._items:
                self.tree.setCurrentItem(self._items[current_ref], 0, QItemSelectionModel.SelectionFlag.NoUpdate)
            for ref in selected_refs:
                if ref in self._items:
                    self._items[ref].setSelected(True)
            self.tree.doItemsLayout()
            vertical.setValue(min(scroll_y, vertical.maximum()))
            horizontal.setValue(min(scroll_x, horizontal.maximum()))

        self._update_summary()
        self._update_action()

    def _update_summary(self):
        connected = sum(row.status in _CONNECTED for row in self._rows.values())
        summary = tr("{total} rows · {connected} connected", total=len(self._rows), connected=connected)
        if self.search_edit.text().split() or self.filter_combo.currentData() != "All":
            summary += tr(" · {shown} shown", shown=len(self._items))
        self.summary_label.setText(summary)

    def _add_row(self, parent, row: _SignalRow):
        item = QTreeWidgetItem(parent, row.cells)
        item.setData(0, _REF_ROLE, row.ref)
        self._items[row.ref] = item
        self._style_row(row.ref)

    def _color(self, attribute: str, default: str | QColor) -> QColor:
        color = QColor(getattr(self._theme, attribute, default) or default)
        return color if color.isValid() else QColor(default)

    def _style_group(self, group: QTreeWidgetItem):
        background = self._color("bg_group", QColor())
        foreground = self._color("text_secondary", QColor())
        group.setForeground(0, QBrush(foreground) if foreground.isValid() else QBrush())
        for col in range(len(self._columns)):
            group.setBackground(col, QBrush(background) if background.isValid() else QBrush())

    def _style_row(self, ref: str):
        item = self._items[ref]
        active = ref == self._active_ref
        accent = self._color("accent", "#3b82f6")
        accent.setAlpha(55)
        background = QBrush(self._color("bg_source_active", accent)) if active else QBrush()
        for col in range(len(self._columns)):
            item.setBackground(col, background)
            font = item.font(col)
            font.setBold(active)
            item.setFont(col, font)

        status = self._rows[ref].status
        if status == "CONNECTED":
            color = self._color("status_connected", "#22804b")
        elif status == "TIED":
            color = self._color("status_tied", "#2863ae")
        elif status == "STALE":
            color = self._color("status_stale", "#ba3636")
        elif status in {"CONFLICT", "UNKNOWN"}:
            color = self._color("status_error", "#ba3636")
        elif status == "UNCONNECTED" and self.mode == "input":
            color = QColor("#f77d71" if getattr(self._theme, "mode", None) == "dark" else "#c24e43")
        else:
            color = self._color("status_warning", "#ac6d13")
        item.setForeground(len(self._columns) - 1, QBrush(color))

    def _sort_clicked(self, col: int):
        self._set_sort(col, not self._sort_asc if col == self._sort_col else True)
        self._rebuild_tree()

    def _set_sort(self, col: int, asc: bool):
        self._sort_col, self._sort_asc = col, asc
        self.tree.header().setSortIndicator(col, Qt.SortOrder.AscendingOrder if asc else Qt.SortOrder.DescendingOrder)

    @staticmethod
    def _item_ref(item: QTreeWidgetItem | None) -> str | None:
        return item.data(0, _REF_ROLE) if item is not None else None

    def _selected_refs(self) -> list[str]:
        return [ref for item in self.tree.selectedItems() if (ref := self._item_ref(item)) is not None]

    def _emit_endpoint_clicked(self, item: QTreeWidgetItem, _column: int):
        ref = self._item_ref(item)
        if ref is not None:
            self.endpoint_clicked.emit(ref)

    def _can_use_top_action(self, ref: str) -> bool:
        return not ref.startswith("TOP:") and self._rows[ref].type_ok

    def _update_action(self):
        if self.action_button is not None:
            refs = self._selected_refs()
            self.action_button.setEnabled(len(refs) == 1 and self._can_use_top_action(refs[0]))

    def _emit_top_request(self):
        refs = self._selected_refs()
        if len(refs) == 1 and self._can_use_top_action(refs[0]):
            self._top_request().emit(refs[0])

    def _top_request(self):
        return self.output_to_top_requested if self.mode == "output" else self.input_from_top_requested

    def _context_menu(self, item: QTreeWidgetItem | None) -> QMenu:
        menu = QMenu(self)
        chinese = get_language() == "zh"
        ref = self._item_ref(item)
        if ref is not None:
            row = self._rows[ref]
            details = "View Details"
            if chinese and self.mode == "input":
                details = "View Driver and Net"
            elif chinese and self.mode == "output" and int(row.cells[self._columns.index("Count")]) > 1:
                details = "View All Sinks..."
            menu.addAction(tr(details), lambda: self.view_details_requested.emit(ref))
            if self.action_button is not None and self._can_use_top_action(ref):
                top_action = _TOP_ACTIONS[self.mode]
                label = tr(f"{top_action} (auto-create)" if chinese else top_action)
                menu.addAction(label, lambda: self._top_request().emit(ref))
            if self.mode == "input":
                if row.type_ok:
                    label = "Connect with Width Mapping (menu)" if chinese else "Connect with Width Mapping"
                    menu.addAction(tr(label), lambda: self.connect_with_mapping_requested.emit(ref))
                if self.project is not None and ref in self.project.tie_offs:
                    menu.addAction(tr("Clear Tie-off"), lambda: self.clear_tie_off_requested.emit(ref))
                elif self._can_use_top_action(ref) and not row.can_disconnect:
                    menu.addAction(tr("Set Tie-off"), lambda: self.set_tie_off_requested.emit(ref))
            if self.mode == "inout" and row.type_ok:
                menu.addAction(tr("Select Inout Source"), lambda: self.select_inout_source_requested.emit(ref))
            if row.net_id is not None:
                menu.addAction(tr("Rename Net"), lambda: self.rename_net_requested.emit(row.net_id))
            refs = self._selected_refs() if self.mode == "output" and item.isSelected() else [ref]
            disconnect = [selected for selected in refs if self._rows[selected].can_disconnect]
            if disconnect:
                single_label = "Disconnect from Net" if chinese and self.mode == "inout" else "Disconnect"
                label = "Disconnect All ({n})" if len(disconnect) > 1 else single_label
                menu.addAction(tr(label, n=len(disconnect)), lambda: self.disconnect_requested.emit(disconnect))
        if self.mode == "inout":
            menu.addAction(tr("Add Top Inout"), self.add_top_inout_requested.emit)
        return menu

    def _show_context_menu(self, pos: QPoint):
        menu = self._context_menu(self.tree.itemAt(pos))
        if not menu.isEmpty():
            menu.exec(self.tree.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def set_click_connect_enabled(self, enabled: bool):
        self._click_connect_enabled = enabled
        self.hint_label.setText(tr(_CLICK_HINTS[self.mode] if enabled else _CLICK_HINT_OFF))

    def set_active_source(self, ref: str | None):
        previous, self._active_ref = self._active_ref, ref
        for endpoint in (previous, ref):
            if endpoint in self._items:
                self._style_row(endpoint)

    def locate_endpoint(self, ref: str) -> bool:
        with QSignalBlocker(self.search_edit), QSignalBlocker(self.filter_combo):
            self.search_edit.clear()
            self.filter_combo.setCurrentIndex(self.filter_combo.findData("All"))
        self._rebuild_tree()
        item = self._items.get(ref)
        if item is None:
            return False
        parent = item.parent()
        if parent is not None and not parent.isExpanded():
            if self.mode == "inout":
                parent.setExpanded(True)
            else:
                self.group_combo.setCurrentIndex(self.group_combo.findData("No Grouping"))
                item = self._items[ref]
        self.tree.setCurrentItem(item, 0, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self.tree.scrollToItem(item)
        return True

    def export_view_state(self) -> dict:
        return {
            "filter": self.filter_combo.currentData(),
            "group": self._grouping(),
            "sort": [self._sort_col, self._sort_asc],
        }

    def restore_view_state(self, state: dict):
        status = state.get("filter")
        group = state.get("group")
        with QSignalBlocker(self.filter_combo), QSignalBlocker(self.group_combo):
            # Status-specific filters have always reopened as All for saved projects.
            filter_key = status if status in _FILTERS[:3] else "All"
            group_key = group if group in _GROUPS and self.mode != "inout" else "By Instance"
            self.filter_combo.setCurrentIndex(self.filter_combo.findData(filter_key))
            self.group_combo.setCurrentIndex(self.group_combo.findData(group_key))
        sort = state.get("sort")
        if isinstance(sort, (list, tuple)) and len(sort) == 2:
            col, asc = sort
            if type(col) is int and 0 <= col < len(self._columns) and isinstance(asc, bool):
                self._set_sort(col, asc)
        self._rebuild_tree()

    def apply_theme(self, palette):
        self._theme = palette
        if self._grouping() != "No Grouping":
            for index in range(self.tree.topLevelItemCount()):
                self._style_group(self.tree.topLevelItem(index))
        for ref in self._items:
            self._style_row(ref)
