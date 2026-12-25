"""Build a drawable schematic from the project's editable connectivity."""

from collections import defaultdict
from dataclasses import replace

from rtl_studio.core.models import (
    Connection,
    ConnectionStatus,
    ConnectionType,
    InstanceStatus,
    NetStatus,
    NetType,
    PortDirection,
    PortInfo,
    TopPort,
    WidthMapping,
    make_inst_ref,
    make_top_ref,
)
from rtl_studio.core.project import Project

from .layout import layout_graph
from .models import SchematicBlock, SchematicGraph, SchematicPin, SchematicWire
from .router import route_wires

_INOUT_CONNECTION_TYPES = {ConnectionType.INOUT_TO_INOUT, ConnectionType.TOP_INOUT_TO_INOUT}
_APB_SIGNALS = {
    "pclk", "presetn", "paddr", "pprot", "psel", "penable", "pwrite", "pwdata",
    "pstrb", "pready", "prdata", "pslverr", "pwakeup", "pauser", "pwuser", "pruser", "pbuser",
}


def _pin(port: PortInfo | TopPort, endpoint: str, block_id: str, side: str) -> SchematicPin:
    return SchematicPin(endpoint, block_id, port.port_name, str(port.direction), port.width,
                        port.data_type, connected=False, side=side)


def _blocks(project: Project) -> list[SchematicBlock]:
    top_blocks = {}
    top_ports = sorted(project.top_ports.values(), key=lambda port: port.order)
    for direction, title, side in (
        (PortDirection.INPUT, "Top Inputs", "right"),
        (PortDirection.INOUT, "Top Inouts", "right"),
        (PortDirection.OUTPUT, "Top Outputs", "left"),
    ):
        kind = f"TOP_{direction}"
        block_id = f"{kind}S"
        pins = [_pin(port, make_top_ref(port.port_name), block_id, side)
                for port in top_ports if port.direction == direction]
        if pins:
            top_blocks[direction] = SchematicBlock(block_id, title, f"{len(pins)} ports", kind, pins=pins)

    blocks = [top_blocks[direction] for direction in (PortDirection.INPUT, PortDirection.INOUT)
              if direction in top_blocks]
    for instance in project.instances.values():
        block_id = instance.instance_name
        pins = [
            _pin(port, make_inst_ref(block_id, port.port_name), block_id,
                 "right" if port.direction == PortDirection.OUTPUT else "left")
            for port in sorted(instance.resolved_ports, key=lambda port: port.declaration_order)
        ]
        is_error = instance.status == InstanceStatus.ERROR
        subtitle = f"{instance.module_name} · ERROR" if is_error else instance.module_name
        blocks.append(SchematicBlock(block_id, block_id, subtitle, "INSTANCE", is_error=is_error, pins=pins))
    if PortDirection.OUTPUT in top_blocks:
        blocks.append(top_blocks[PortDirection.OUTPUT])
    return blocks


def _mapping_label(connection: Connection) -> str:
    mapping = connection.width_mapping
    msb = connection.mapping_msb if connection.mapping_msb is not None else "?"
    lsb = connection.mapping_lsb if connection.mapping_lsb is not None else "?"
    match mapping:
        case WidthMapping.FULL:
            return ""
        case WidthMapping.EXTEND_CUSTOM:
            return f"{mapping}[{connection.mapping_custom}]"
        case WidthMapping.PART_SELECT:
            return f"{mapping}[{msb}:{lsb}]"
        case WidthMapping.BIT_SELECT:
            bit = lsb if connection.mapping_lsb is not None else msb
            return f"{mapping}[{bit}]"
        case _:
            return str(mapping)


def _inout_tree(
    members: list[str], wires: list[SchematicWire],
) -> tuple[list[SchematicWire], list[tuple[str, str]]]:
    if len(members) < 2:
        return [], []

    # Keep explicit connections where possible, then link members that only
    # appear in the net record or whose connection to the net was invalid.
    parents = {member: member for member in members}

    def root(member: str) -> str:
        while member != parents[member]:
            parents[member] = parents[parents[member]]
            member = parents[member]
        return member

    tree = []
    for wire in wires:
        left, right = root(wire.source), root(wire.destination)
        if left != right:
            parents[right] = left
            tree.append(wire)
    anchor = members[0]
    anchor_root = root(anchor)
    return tree, [(anchor, member) for member in members if member != anchor_root and member == root(member)]


def _bus_prefix(name: str) -> str:
    prefix, separator, suffix = name.lower().partition("_")
    if prefix and separator and suffix:
        return prefix
    return "apb" if prefix in _APB_SIGNALS else ""


def _fold_buses(graph: SchematicGraph) -> None:
    pairs: dict[tuple[str, str], list[SchematicWire]] = defaultdict(list)
    pins = graph.pins_by_endpoint
    for wire in graph.wires:
        if not wire.is_stale and not wire.is_inout:
            pairs[pins[wire.source].owner_id, pins[wire.destination].owner_id].append(wire)

    replacements: dict[str, SchematicWire] = {}
    folded_ids: set[str] = set()

    def fold(prefix: str, members: list[SchematicWire]) -> None:
        first = members[0]
        count = len(members)
        bundle = replace(first, wire_id=f"bundle:{first.wire_id}", mapping_label=f"{prefix} ({count} signals)",
                         is_bundle=True, bundle_count=count, bundle_nets=[wire.net_name for wire in members],
                         points=[])
        graph._bundle_members[bundle.wire_id] = members
        replacements[first.wire_id] = bundle
        folded_ids.update(wire.wire_id for wire in members)

    for wires in pairs.values():
        prefixes: dict[str, list[SchematicWire]] = defaultdict(list)
        for wire in wires:
            names = (wire.net_name, pins[wire.source].port_name, pins[wire.destination].port_name)
            for prefix in dict.fromkeys(map(_bus_prefix, names)):
                if prefix:
                    prefixes[prefix].append(wire)
        for prefix, candidates in sorted(prefixes.items(), key=lambda group: -len(group[1])):
            members = [wire for wire in candidates if wire.wire_id not in folded_ids]
            if len(members) >= 2:
                fold(prefix, members)
        remaining = [wire for wire in wires if wire.wire_id not in folded_ids]
        if len(remaining) >= 3:
            fold("bus", remaining)

    graph.wires = [replacements.get(wire.wire_id, wire) for wire in graph.wires
                   if wire.wire_id in replacements or wire.wire_id not in folded_ids]


def _set_pin_states(graph: SchematicGraph, project: Project, stale_reasons: dict[str, dict[str, None]]) -> None:
    connected = {ref for endpoints in graph._endpoints_for_nets().values() for ref in endpoints}
    for ref, pin in graph.pins_by_endpoint.items():
        pin.tie_off = project.tie_offs.get(ref, "")
        reasons = stale_reasons.get(ref)
        pin.stale = bool(reasons)
        pin.connected = not pin.tie_off and (ref in connected or pin.stale)
        if pin.tie_off:
            state = f"Tie-off ({pin.tie_off})"
        elif reasons:
            state = "STALE (" + ", ".join(reasons) + ")"
        else:
            state = "Connected" if pin.connected else "Unconnected"
        width = pin.width if pin.width is not None else "Unknown"
        pin.tooltip = (
            f"Endpoint: {ref}\nOwner: {pin.owner_id}\nDirection: {pin.direction}\n"
            f"Width: {width}\nType: {pin.data_type}\nState: {state}"
        )


def build_schematic_graph(project: Project, *, bundle_buses: bool = False) -> SchematicGraph:
    """Place and route project blocks, optionally folding groups of related signals."""
    blocks = _blocks(project)
    pins = {pin.endpoint: pin for block in blocks for pin in block.pins}
    graph = SchematicGraph(blocks, [], pins, bundle_mode=bundle_buses)
    colors = {net_id: index for index, net_id in enumerate(project.nets)}
    inout_wires: dict[str, list[SchematicWire]] = {
        net_id: [] for net_id, net in project.nets.items() if net.net_type == NetType.INOUT
    }
    instance_edges = []
    stale_reasons: dict[str, dict[str, None]] = defaultdict(dict)
    for conn in project.connections.values():
        net = project.nets.get(conn.net_id)
        reason = ""
        if conn.status == ConnectionStatus.STALE:
            reason = conn.status_message or "Connection marked stale"
        elif net and net.status == NetStatus.STALE:
            reason = "Net marked stale"
        if reason:
            for ref in (conn.source, conn.destination):
                stale_reasons[ref][reason] = None
        if conn.source not in pins or conn.destination not in pins:
            graph.skipped_connections += 1
            continue

        is_inout = conn.net_id in inout_wires or conn.connection_type in _INOUT_CONNECTION_TYPES
        wire = SchematicWire(
            conn.conn_id, conn.net_id, net.net_name if net else conn.net_id, conn.source, conn.destination,
            is_inout=is_inout, is_stale=bool(reason), mapping_label=_mapping_label(conn),
            color_index=colors.setdefault(conn.net_id, len(colors)),
        )
        if is_inout:
            inout_wires.setdefault(conn.net_id, []).append(wire)
        else:
            graph.wires.append(wire)
            if conn.connection_type == ConnectionType.OUTPUT_TO_INPUT:
                instance_edges.append((pins[conn.source].owner_id, pins[conn.destination].owner_id))

    for net_id, wires in inout_wires.items():
        net = project.nets.get(net_id)
        refs = dict.fromkeys(ref for ref in (net.inout_members if net else ()) if ref in pins)
        for wire in wires:
            refs.update(dict.fromkeys((wire.source, wire.destination)))
        is_stale = bool(net and net.status == NetStatus.STALE)
        if is_stale:
            for ref in refs:
                stale_reasons[ref]["Net marked stale"] = None
        tree, missing_pairs = _inout_tree(list(refs), wires)
        graph.wires.extend(tree)
        graph.wires.extend(
            SchematicWire(f"inout:{net_id}:{index}", net_id, net.net_name if net else net_id, source, destination,
                          is_inout=True, is_stale=is_stale, color_index=colors[net_id])
            for index, (source, destination) in enumerate(missing_pairs)
        )

    _set_pin_states(graph, project, stale_reasons)
    if bundle_buses:
        _fold_buses(graph)
    layout_graph(graph, instance_edges)
    route_wires(graph)
    return graph
