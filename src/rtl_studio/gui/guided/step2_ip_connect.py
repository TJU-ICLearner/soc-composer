"""Guided IP-to-IP interconnect page."""

import re
from collections import defaultdict

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSizePolicy, QSplitter, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from rtl_studio.core.models import (
    ConnectionStatus, PortDirection, make_inst_ref, make_top_ref, parse_endpoint_ref,
)
from rtl_studio.core.project import Project
from rtl_studio.core.smart_wiring import CLOCK_PATTERNS, RESET_PATTERNS, detect_bus_groups
from rtl_studio.gui.schematic.dialog import SchematicPreviewWidget
from rtl_studio.gui.theme import build_stylesheet, current_palette
from rtl_studio.gui.widgets.connection_detail import ConnectionDetailWidget


_REF_ROLE = Qt.ItemDataRole.UserRole
_CLOCK_RESET = tuple(re.compile(pattern, re.IGNORECASE) for pattern in CLOCK_PATTERNS + RESET_PATTERNS)
_DIRECTIONS = {
    PortDirection.INPUT: ("IN", "accent"),
    PortDirection.OUTPUT: ("OUT", "status_connected"),
    PortDirection.INOUT: ("INOUT", "status_inout"),
}
_SUMMARY = "{inst} IPs · {conn} conn · {unconn} open inputs"
_ZH = {
    "✨ Smart IP Connect": "✨ 智能连接 IP",
    "+ Add Wrapper Top Port": "+ 添加 Wrapper 顶层端口",
    "Inspector": "检查器",
    "Toggle Inspector Drawer": "切换检查器",
    "Close Inspector": "关闭检查器",
    "Next: DRC & Fix →": "下一步：DRC 与修复 →",
    _SUMMARY: "{inst} 个 IP · {conn} 条连接 · {unconn} 个未连接输入",
    "TOP (Wrapper Ports)": "TOP（Wrapper 端口）",
    "IP instance": "IP 实例",
    "Search ports": "搜索端口",
    "Port": "端口",
    "Dir": "方向",
    "W": "位宽",
    "Connection": "连接",
    "Clock & Reset": "时钟与复位",
    "{protocol} Bus": "{protocol} 总线",
    "Other Ports": "其他端口",
    "→ Wrapper Top": "→ Wrapper 顶层",
    "Tie-off 0": "Tie-off 置 0",
    "Disconnect": "断开",
    "Unconnected": "未连接",
    "Tie-off expression": "Tie-off 表达式",
    "Apply Tie-off": "应用 Tie-off",
    "Clear Tie-off": "清除 Tie-off",
}


def _tr(text, **values):
    try:
        from .i18n_guided import tr as guided_tr
    except ImportError:
        localized = text
    else:
        localized = guided_tr(text)
    if localized == text:
        try:
            from rtl_studio.gui import i18n
        except ImportError:
            pass
        else:
            localized = i18n.tr(text)
            if localized == text and i18n.get_language() == "zh":
                localized = _ZH.get(text, text)
    return localized.format(**values) if values else localized


class Step2IpConnectPage(QWidget):
    """Display each IP's ports alongside the live schematic and connection inspector."""

    smart_connect_requested = Signal()
    add_top_port_requested = Signal()
    next_step_requested = Signal()
    connect_pins_requested = Signal(str, str)
    export_to_top_requested = Signal(str)
    import_from_top_requested = Signal(str)
    tie_off_requested = Signal(str, str)
    clear_tie_off_requested = Signal(str)
    disconnect_requested = Signal(str)
    rename_net_requested = Signal(str, str)
    apply_mapping_requested = Signal(str, str, object, object, str)
    disconnect_connection_requested = Signal(str)

    def __init__(self, project: Project | None = None, parent=None):
        super().__init__(parent)
        self._project = None
        self._selected_ref = None
        self._tree_owner = None
        self._items = {}
        self._bus_groups = defaultdict(list)
        self._connections = defaultdict(list)
        self._inout_peers = {}
        self._initial_split = True
        self._drawer_width = 380
        self.setObjectName("step2IpConnect")

        self.smart_connect_button = QPushButton()
        self.smart_connect_button.setObjectName("primaryButton")
        self.add_top_port_button = QPushButton()
        self.inspector_toggle = QPushButton()
        self.inspector_toggle.setObjectName("step2InspectorToggle")
        self.inspector_toggle.setCheckable(True)
        self.summary_label = QLabel()
        self.summary_label.setObjectName("step2Summary")
        self.next_button = QPushButton()
        actions = QHBoxLayout()
        for widget in (self.smart_connect_button, self.add_top_port_button, self.inspector_toggle):
            actions.addWidget(widget)
        actions.addStretch()
        actions.addWidget(self.summary_label)
        actions.addWidget(self.next_button)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self._build_port_card())
        self.schematic_widget = SchematicPreviewWidget()
        self.schematic_widget.setObjectName("step2Schematic")
        self.schematic_widget.bundle_buses_check.setChecked(True)
        self.splitter.addWidget(self.schematic_widget)
        self.drawer = self._build_drawer()
        self.splitter.addWidget(self.drawer)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)

        layout = QVBoxLayout(self)
        layout.addLayout(actions)
        layout.addWidget(self.splitter, 1)

        self.smart_connect_button.clicked.connect(self.smart_connect_requested)
        self.add_top_port_button.clicked.connect(self.add_top_port_requested)
        self.next_button.clicked.connect(self.next_step_requested)
        self.inspector_toggle.toggled.connect(self.set_drawer_visible)
        self.ip_combo.currentIndexChanged.connect(self._change_owner)
        self.search_edit.textChanged.connect(self._filter_ports)
        self.port_tree.currentItemChanged.connect(self._port_selected)
        self.port_tree.itemClicked.connect(self._reopen_inspector)
        self.wrapper_top_button.clicked.connect(self._connect_to_wrapper)
        self.tie_zero_button.clicked.connect(self._tie_zero)
        self.disconnect_button.clicked.connect(lambda: self.disconnect_requested.emit(self._selected_ref))
        self.schematic_widget.connect_pins_requested.connect(self.connect_pins_requested)
        self.schematic_widget.pin_selected.connect(self.select_endpoint)

        self.set_drawer_visible(False)
        self.apply_theme(current_palette())
        self.retranslate_ui()
        if project is not None:
            self.refresh(project)
        else:
            self._update_inspector()

    def _build_port_card(self):
        card = QWidget()
        card.setObjectName("step2PortCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        self.ip_combo = QComboBox()
        self.ip_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.search_edit = QLineEdit()
        self.search_edit.setClearButtonEnabled(True)
        self.port_tree = QTreeWidget()
        self.port_tree.setColumnCount(4)
        self.port_tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.port_tree.setIndentation(14)
        self.port_tree.setUniformRowHeights(True)
        header = self.port_tree.header()
        header.setMinimumSectionSize(0)
        header.setStretchLastSection(False)
        for column, mode in enumerate((
            QHeaderView.ResizeMode.Stretch, QHeaderView.ResizeMode.ResizeToContents,
            QHeaderView.ResizeMode.ResizeToContents, QHeaderView.ResizeMode.Stretch,
        )):
            header.setSectionResizeMode(column, mode)
        layout.addWidget(self.ip_combo)
        layout.addWidget(self.search_edit)
        layout.addWidget(self.port_tree, 1)

        actions = QHBoxLayout()
        self.wrapper_top_button = QPushButton()
        self.tie_zero_button = QPushButton()
        self.disconnect_button = QPushButton()
        for button in (self.wrapper_top_button, self.tie_zero_button, self.disconnect_button):
            actions.addWidget(button)
        layout.addLayout(actions)
        return card

    def _build_drawer(self):
        drawer = QWidget()
        drawer.setObjectName("step2Drawer")
        drawer.setMinimumWidth(290)
        layout = QVBoxLayout(drawer)
        header = QHBoxLayout()
        self.inspector_label = QLabel()
        self.inspector_label.setObjectName("step2InspectorTitle")
        self.close_drawer_button = QPushButton("×")
        self.close_drawer_button.clicked.connect(lambda: self.set_drawer_visible(False))
        header.addWidget(self.inspector_label)
        header.addStretch()
        header.addWidget(self.close_drawer_button)
        layout.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("step2DrawerContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        self.connection_detail = ConnectionDetailWidget()
        self._stack_connection_detail()
        self.connection_detail.rename_net_requested.connect(self.rename_net_requested)
        self.connection_detail.apply_mapping_requested.connect(self.apply_mapping_requested)
        self.connection_detail.disconnect_requested.connect(self.disconnect_connection_requested)
        body.addWidget(self.connection_detail)

        self.tie_off_edit = QLineEdit()
        self.apply_tie_off_button = QPushButton()
        self.clear_tie_off_button = QPushButton()
        self.tie_off_edit.textChanged.connect(self._update_tie_off_apply)
        self.tie_off_edit.returnPressed.connect(self.apply_tie_off_button.click)
        self.apply_tie_off_button.clicked.connect(
            lambda: self.tie_off_requested.emit(self._selected_ref, self.tie_off_edit.text().strip())
        )
        self.clear_tie_off_button.clicked.connect(lambda: self.clear_tie_off_requested.emit(self._selected_ref))
        body.addWidget(self.tie_off_edit)
        tie_actions = QHBoxLayout()
        tie_actions.addWidget(self.apply_tie_off_button)
        tie_actions.addWidget(self.clear_tie_off_button)
        body.addLayout(tie_actions)
        body.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        return drawer

    def _stack_connection_detail(self):
        detail = self.connection_detail
        layout = detail.layout()
        layout.setContentsMargins(0, 0, 0, 0)
        # The workbench inspector lays its two forms and mapping controls out horizontally.
        forms = layout.itemAt(2).layout()
        forms.setDirection(QHBoxLayout.Direction.TopToBottom)
        layout.takeAt(3)
        mapping = QGridLayout()
        for row, (label, field) in enumerate((
            (detail._width_mapping_label, detail.mapping_combo),
            (detail.msb_label, detail.msb_spin),
            (detail.lsb_label, detail.lsb_spin),
            (detail.pad_label, detail.pad_edit),
        )):
            mapping.addWidget(label, row, 0)
            mapping.addWidget(field, row, 1)
        mapping.addWidget(detail.apply_button, 4, 0)
        mapping.addWidget(detail.disconnect_button, 4, 1)
        layout.addLayout(mapping)
        for label in (
            detail.subtitle, detail.endpoint_label, detail.driver_label, detail.members_label,
            detail.source_label, detail.destination_label, detail.type_label, detail.mapping_label,
        ):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def showEvent(self, event):
        super().showEvent(event)
        if self._initial_split:
            self._initial_split = False
            width = self.splitter.width() - self.splitter.handleWidth()
            left = round(width * 0.26)
            drawer = 0 if self.drawer.isHidden() else self._drawer_width
            center = width - left - drawer - (self.splitter.handleWidth() if drawer else 0)
            self.splitter.setSizes([left, max(center, 1), drawer])
            self.schematic_widget.canvas.fit_all()

    def set_drawer_visible(self, visible: bool):
        """Show the current endpoint's inspector or return its space to the schematic."""
        with QSignalBlocker(self.inspector_toggle):
            self.inspector_toggle.setChecked(visible)
        if visible == (not self.drawer.isHidden()):
            return
        left, center, right = self.splitter.sizes()
        if visible:
            self._update_inspector()
            self.drawer.show()
            if center:
                width = min(self._drawer_width, max(
                    self.drawer.minimumWidth(),
                    center - self.schematic_widget.minimumSizeHint().width() - self.splitter.handleWidth(),
                ))
                self.splitter.setSizes([left, max(center - width - self.splitter.handleWidth(), 1), width])
        else:
            if right:
                self._drawer_width = right
            self.drawer.hide()
            self.splitter.setSizes([left, center + right, 0])

    def refresh(self, project: Project):
        """Refresh the project snapshot while retaining the selected owner and bundle preference."""
        if self._project is not project:
            self._selected_ref = None
            self.set_drawer_visible(False)
        self._project = project
        self._bus_groups.clear()
        for group in detect_bus_groups(project):
            self._bus_groups[group["owner"]].append(group)
        self._connections.clear()
        for conn in project.connections.values():
            self._connections[conn.source].append(conn)
            self._connections[conn.destination].append(conn)
        self._inout_peers = {
            ref: members for net in project.nets.values()
            if (members := set(net.inout_members))
            for ref in members
        }
        if self._selected_ref and project.get_endpoint(self._selected_ref) is None:
            self._selected_ref = None
        self._populate_owners()
        with QSignalBlocker(self.schematic_widget):
            self.schematic_widget.set_project(project)
            self.schematic_widget.canvas.select_endpoint(self._selected_ref)
        self._rebuild_port_tree()
        self._update_summary()
        self._update_inspector()

    def _populate_owners(self):
        owner = self.ip_combo.currentData()
        with QSignalBlocker(self.ip_combo):
            self.ip_combo.clear()
            if self._project is not None:
                for name, instance in self._project.instances.items():
                    self.ip_combo.addItem(f"{name} ({instance.module_name})", name)
                self.ip_combo.addItem(_tr("TOP (Wrapper Ports)"), "TOP")
            index = self.ip_combo.findData(owner)
            self.ip_combo.setCurrentIndex(max(index, 0))

    def _change_owner(self):
        self._selected_ref = None
        self._rebuild_port_tree()
        with QSignalBlocker(self.schematic_widget):
            self.schematic_widget.canvas.select_endpoint(None)
        self._update_inspector()

    def _grouped_ports(self):
        project, owner = self._project, self.ip_combo.currentData()
        if project is None:
            return
        if owner == "TOP":
            ports = {make_top_ref(port.port_name): port
                     for port in sorted(project.top_ports.values(), key=lambda port: port.order)}
        else:
            ports = {make_inst_ref(owner, port.port_name): port for port in sorted(
                project.instances[owner].resolved_ports, key=lambda port: port.declaration_order,
            )}
        clock_reset = [
            ref for ref, port in ports.items()
            if port.width == 1 and any(pattern.search(port.port_name) for pattern in _CLOCK_RESET)
        ]
        if clock_reset:
            yield _tr("Clock & Reset"), [(ref, ports.pop(ref)) for ref in clock_reset]
        for group in self._bus_groups.get(owner, ()):
            members = set(group["ports"])
            refs = [ref for ref in ports if ref in members]
            if refs:
                label = _tr("{protocol} Bus", protocol=group["protocol"].upper())
                if prefix := group["prefix"].rstrip("_"):
                    label = f"{label} ({prefix})"
                yield label, [(ref, ports.pop(ref)) for ref in refs]
        if ports:
            yield _tr("Other Ports"), ports.items()

    def _rebuild_port_tree(self):
        owner = self.ip_combo.currentData()
        collapsed = set()
        if owner == self._tree_owner:
            for index in range(self.port_tree.topLevelItemCount()):
                group = self.port_tree.topLevelItem(index)
                if not group.isExpanded():
                    collapsed.add(group.text(0))
        self._tree_owner = owner
        with QSignalBlocker(self.port_tree):
            self._items.clear()
            self.port_tree.clear()
            for name, ports in self._grouped_ports():
                group = QTreeWidgetItem(self.port_tree, [name])
                group.setFlags(group.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                group.setFirstColumnSpanned(True)
                group.setExpanded(name not in collapsed)
                for ref, port in ports:
                    direction, direction_color = _DIRECTIONS[port.direction]
                    connection, connection_color, tooltip = self._connection_status(ref, port.direction)
                    width = "?" if port.width is None else str(port.width)
                    item = QTreeWidgetItem(group, [port.port_name, direction, width, connection])
                    item.setData(0, _REF_ROLE, ref)
                    item.setToolTip(0, ref)
                    item.setToolTip(3, tooltip)
                    item.setForeground(1, QColor(getattr(self._palette, direction_color)))
                    item.setForeground(3, QColor(getattr(self._palette, connection_color)))
                    self._items[ref] = item
            self._filter_ports()
            self.port_tree.setCurrentItem(self._items.get(self._selected_ref))

    def _connection_status(self, ref, direction):
        connections = self._connections.get(ref, ())
        peers = {conn.destination if conn.source == ref else conn.source for conn in connections}
        peers.update(self._inout_peers.get(ref, ()))
        peers.discard(ref)
        peer_text = ", ".join(sorted(peers))
        stale = [conn.status_message for conn in connections if conn.status == ConnectionStatus.STALE]
        if stale:
            return "STALE", "status_stale", "\n".join(filter(None, [peer_text, *stale])) or "STALE"
        if expr := self._project.tie_offs.get(ref):
            return f"TIE: {expr}", "status_tied", f"TIE: {expr}"
        if peer_text:
            return peer_text, "status_connected", peer_text
        text = _tr("Unconnected")
        color = "status_error" if direction == PortDirection.INPUT else "status_warning"
        return text, color, text

    def _filter_ports(self):
        query = self.search_edit.text().strip().casefold()
        for index in range(self.port_tree.topLevelItemCount()):
            group = self.port_tree.topLevelItem(index)
            visible = False
            for child_index in range(group.childCount()):
                child = group.child(child_index)
                matches = query in child.text(0).casefold()
                child.setHidden(not matches)
                visible |= matches
            group.setHidden(not visible)
            if query and visible:
                group.setExpanded(True)

    def _update_summary(self):
        project = self._project
        inst = conn = unconn = 0
        if project is not None:
            inst, conn = len(project.instances), len(project.connections)
            assigned = {item.destination for item in project.connections.values()} | project.tie_offs.keys()
            unconn = sum(
                port.direction == PortDirection.INPUT and make_inst_ref(name, port.port_name) not in assigned
                for name, instance in project.instances.items() for port in instance.resolved_ports
            )
        self.summary_label.setText(_tr(_SUMMARY, inst=inst, conn=conn, unconn=unconn))

    def _port_selected(self, item):
        if item is not None and (ref := item.data(0, _REF_ROLE)):
            self.select_endpoint(ref)

    def _reopen_inspector(self, item):
        if self.drawer.isHidden():
            self._port_selected(item)

    def select_endpoint(self, ref: str):
        """Synchronize the schematic, IP card and Inspector for an endpoint reference."""
        if ref:
            if self._project is None or self._project.get_endpoint(ref) is None:
                return
            _, owner, _ = parse_endpoint_ref(ref)
            if owner != self.ip_combo.currentData():
                with QSignalBlocker(self.ip_combo):
                    self.ip_combo.setCurrentIndex(self.ip_combo.findData(owner))
                self._rebuild_port_tree()
            item = self._items[ref]
            if item.isHidden():
                self.search_edit.clear()
            item.parent().setExpanded(True)
        else:
            item = None
        self._selected_ref = ref or None
        with QSignalBlocker(self.port_tree):
            self.port_tree.setCurrentItem(item)
            if item is not None:
                self.port_tree.scrollToItem(item)
        with QSignalBlocker(self.schematic_widget):
            self.schematic_widget.canvas.select_endpoint(self._selected_ref)
        if ref and self.drawer.isHidden():
            self.set_drawer_visible(True)
        else:
            self._update_inspector()

    def _update_inspector(self):
        ref = self._selected_ref
        port = self._project.get_endpoint(ref) if ref else None
        connected = bool(self._connections.get(ref))
        tied = ref in self._project.tie_offs if ref else False
        instance_port = port is not None and not parse_endpoint_ref(ref)[0]
        resolved = instance_port and port.type_ok
        can_tie = resolved and port.direction == PortDirection.INPUT and not connected
        self.wrapper_top_button.setEnabled(resolved and port.direction != PortDirection.INOUT)
        self.tie_zero_button.setEnabled(can_tie and not tied)
        self.disconnect_button.setEnabled(connected)
        self.connection_detail.inspect_endpoint(self._project, ref)
        self.tie_off_edit.setEnabled(can_tie)
        self.tie_off_edit.setText(self._project.tie_offs[ref] if tied else "")
        self.clear_tie_off_button.setEnabled(tied)
        self._update_tie_off_apply()

    def _update_tie_off_apply(self):
        self.apply_tie_off_button.setEnabled(self.tie_off_edit.isEnabled() and bool(self.tie_off_edit.text().strip()))

    def _connect_to_wrapper(self):
        ref = self._selected_ref
        port = self._project.get_endpoint(ref)
        signal = self.export_to_top_requested if port.direction == PortDirection.OUTPUT else self.import_from_top_requested
        signal.emit(ref)

    def _tie_zero(self):
        ref = self._selected_ref
        self.tie_off_requested.emit(ref, f"{self._project.get_endpoint(ref).width}'b0")

    def apply_theme(self, palette):
        self._palette = palette if palette is not None else current_palette()
        p = self._palette
        self.setStyleSheet(build_stylesheet(p) + f"""
            QWidget#step2IpConnect, QWidget#step2Schematic {{ background: {p.bg_window}; }}
            QLabel {{ color: {p.text_primary}; }}
            QLabel#step2Summary {{
                color: {p.text_secondary}; background: {p.bg_panel_alt};
                border: 1px solid {p.border}; border-radius: 10px; padding: 4px 9px;
            }}
            QWidget#step2Drawer, QWidget#step2DrawerContent {{ background: {p.bg_panel}; }}
            QLabel#step2InspectorTitle {{ font-weight: 700; }}
            QPushButton#step2InspectorToggle:checked {{
                border-color: {p.accent}; background: {p.bg_source_active};
            }}
            QWidget#step2PortCard QPushButton {{ padding: 5px 4px; }}
            QWidget#step2PortCard QHeaderView::section {{ padding: 5px 4px; }}
        """)
        self.schematic_widget.reapply_theme(p)
        self.connection_detail.apply_theme(p)
        self._rebuild_port_tree()

    def retranslate_ui(self):
        for widget, text in (
            (self.smart_connect_button, "✨ Smart IP Connect"),
            (self.add_top_port_button, "+ Add Wrapper Top Port"),
            (self.inspector_toggle, "Inspector"),
            (self.inspector_label, "Inspector"),
            (self.next_button, "Next: DRC & Fix →"),
            (self.wrapper_top_button, "→ Wrapper Top"),
            (self.tie_zero_button, "Tie-off 0"),
            (self.disconnect_button, "Disconnect"),
            (self.apply_tie_off_button, "Apply Tie-off"),
            (self.clear_tie_off_button, "Clear Tie-off"),
        ):
            widget.setText(_tr(text))
        self.inspector_toggle.setToolTip(_tr("Toggle Inspector Drawer"))
        self.close_drawer_button.setAccessibleName(_tr("Close Inspector"))
        self.close_drawer_button.setToolTip(_tr("Close Inspector"))
        self.ip_combo.setAccessibleName(_tr("IP instance"))
        self.search_edit.setPlaceholderText(_tr("Search ports"))
        self.tie_off_edit.setPlaceholderText(_tr("Tie-off expression"))
        self.port_tree.setHeaderLabels([_tr(text) for text in ("Port", "Dir", "W", "Connection")])
        self._populate_owners()
        self._rebuild_port_tree()
        self._update_summary()
        self.schematic_widget.retranslate_ui()
        self.connection_detail.retranslate_ui()
