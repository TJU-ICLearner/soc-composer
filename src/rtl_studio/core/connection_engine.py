"""Validate and edit the connection graph."""

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import uuid4

from . import sv_interface
from .models import (
    ConcatBinding,
    Connection,
    ConnectionStatus,
    ConnectionType,
    InterfaceBinding,
    Net,
    NetType,
    PortDirection,
    PortTypeStatus,
    WidthMapping,
    make_inst_ref,
    make_top_ref,
    parse_endpoint_ref,
)
from .naming import (
    suggest_inout_net_name,
    suggest_net_name,
    suggest_top_port_name,
)
from .width_mapping import validate_literal, validate_width_mapping


@dataclass
class ValidationResult:
    ok: bool
    error_code: str = ""
    title: str = ""
    message: str = ""
    warnings: list[str] = field(default_factory=list)
    normalized_custom_pad: str = ""


class ConnectionValidationError(ValueError):
    def __init__(self, result: ValidationResult):
        self.result = result
        super().__init__(f"{result.title}: {result.message}")


_PLAIN_TYPE = re.compile(
    r"(?:(?:wire|reg|logic|bit|integer|int|byte|shortint|longint|time|signed|unsigned)\b\s*)*"
    r"(?:\[[^]]+\]\s*)*"
)


def _named_type(port):
    canonical = getattr(port, "canonical_type", "").strip()
    return canonical if not _PLAIN_TYPE.fullmatch(canonical) else ""


def type_compatibility(source, destination, width_mapping):
    """Return a named-type error, if any, and connection warnings."""
    warnings = []
    source_type, target_type = _named_type(source), _named_type(destination)
    if source_type and target_type and source_type != target_type:
        return f"Type {source_type} differs from {target_type}", warnings
    if bool(source_type) != bool(target_type):
        warnings.append("Connection crosses between a named type and a plain vector")
    if width_mapping == WidthMapping.FULL and source.signed != destination.signed:
        warnings.append("Full width connection has mismatched signedness")
    return "", warnings


class ConnectionIndex:
    """An endpoint and occupancy index for a planning or batch-edit operation."""

    def __init__(self, project):
        self.ports = {make_top_ref(name): port for name, port in project.top_ports.items()}
        self.ports.update(
            (make_inst_ref(owner, port.port_name), port)
            for owner, instance in project.instances.items() for port in instance.resolved_ports
        )
        self.incoming = defaultdict(list)
        self.driver_nets = {}
        self.sink_nets = defaultdict(list)
        self.nc = project.intentional_float_endpoints()
        for conn in project.connections.values():
            self.incoming[conn.destination].append(conn)
        for net in project.nets.values():
            if net.driver:
                self.driver_nets.setdefault(net.driver, net)
            for sink in net.sinks:
                self.sink_nets[sink].append(net)


class ConnectionEngine:
    def __init__(self, project):
        self.project = project

    def validate(
        self, src, dst, width_mapping=WidthMapping.FULL, msb=None, lsb=None, custom_pad="",
        *, replace_existing=False, ignore_connection_id=None, check_existing=True, invert=False,
        index=None, ignore_tie_off=False,
    ) -> ValidationResult:
        def fail(error_code, title, message):
            return ValidationResult(False, error_code, title, message)

        if not isinstance(width_mapping, str) or width_mapping not in WidthMapping:
            return fail("WIDTH_MISMATCH", "Invalid Width Mapping", f"Unknown width mapping {width_mapping!r}")

        get_endpoint = index.ports.get if index is not None else self.project.get_endpoint
        source = get_endpoint(src)
        if source is None:
            return fail("UNKNOWN_ENDPOINT", "Unknown Source Endpoint", f"Source endpoint {src!r} does not exist")
        destination = get_endpoint(dst)
        if destination is None:
            return fail("UNKNOWN_ENDPOINT", "Unknown Target Endpoint", f"Target endpoint {dst!r} does not exist")
        if src == dst:
            return fail("DIRECTION_MISMATCH", "Direction Mismatch", "An endpoint cannot connect to itself")
        conn_type = self._connection_type(src, dst, source, destination)
        if conn_type is None:
            return fail("DIRECTION_MISMATCH", "Direction Mismatch", f"Cannot connect {src} to {dst}")
        inout = source.direction == PortDirection.INOUT
        if inout and invert:
            return fail("INOUT_CONFLICT", "Inout Conflict", "Inout connections cannot be inverted")

        for ref, port in ((src, source), (dst, destination)):
            if (ref in index.nc if index is not None else self.project.is_intentionally_floating(ref)):
                return fail("INTENTIONAL_NC", "Intentional NC", f"{ref} is marked as intentionally unconnected")
            if sv_interface.parse_interface_port(port):
                return fail("UNRESOLVED_TYPE", "Unresolved Type", f"{ref} requires an interface binding")
            if not port.type_ok:
                status = getattr(port, "type_status", PortTypeStatus.OK)
                if status in (PortTypeStatus.OK, PortTypeStatus.UNKNOWN):
                    return fail("UNKNOWN_WIDTH", "Unknown Width", f"{ref} has no usable width")
                reason = port.type_reason or status
                return fail("UNRESOLVED_TYPE", "Unresolved Type", f"{ref}: {reason}")

        if dst in self.project.tie_offs and not ignore_tie_off:
            return fail("TIE_OFF_CONFLICT", "Tie-off Conflict", f"{dst} already has a tie-off")
        if dst in self.project.concats and not replace_existing:
            return fail("MULTIPLE_DRIVERS", "Multiple Drivers", f"{dst} already has a concatenation")
        if check_existing:
            connections = index.incoming.get(dst, ()) if index is not None else self.project.connections.values()
            incoming = [
                conn for conn in connections
                if conn.destination == dst and conn.conn_id != ignore_connection_id
            ]
            if not inout and any(conn.source != src for conn in incoming) and not replace_existing:
                return fail("MULTIPLE_DRIVERS", "Multiple Drivers", f"{dst} already has a driver")
            if any(conn.source == src for conn in incoming):
                return fail("ALREADY_CONNECTED", "Already Connected", f"{src} already connects to {dst}")
            if index is not None and not inout and index.sink_nets.get(dst) and not replace_existing:
                return fail("MULTIPLE_DRIVERS", "Multiple Drivers", f"{dst} already has a driver")
            if inout:
                source_net = self._find_inout_net(src)
                if source_net is not None and dst in source_net.inout_members:
                    return fail("ALREADY_CONNECTED", "Already Connected", f"{src} and {dst} share an inout net")

        if inout and width_mapping != WidthMapping.FULL:
            return fail("INOUT_CONFLICT", "Inout Conflict", "Inout connections require full width mapping")
        error, warnings = type_compatibility(source, destination, width_mapping)
        if error:
            return fail("TYPE_MISMATCH", "Type Mismatch", error)
        valid, error, pad = validate_width_mapping(
            width_mapping, source.width, destination.width, msb, lsb, custom_pad,
        )
        if not valid:
            return fail("WIDTH_MISMATCH", "Width Mismatch", error)

        return ValidationResult(True, warnings=warnings, normalized_custom_pad=pad)

    def connection_type(self, src, dst):
        source = self.project.get_endpoint(src)
        destination = self.project.get_endpoint(dst)
        return self._connection_type(src, dst, source, destination)

    @staticmethod
    def _connection_type(src, dst, source, destination):
        if source is None or destination is None:
            return None
        src_top, _, _ = parse_endpoint_ref(src)
        dst_top, _, _ = parse_endpoint_ref(dst)
        directions = (source.direction, destination.direction)
        if directions == (PortDirection.INOUT, PortDirection.INOUT):
            return ConnectionType.TOP_INOUT_TO_INOUT if src_top or dst_top else ConnectionType.INOUT_TO_INOUT
        return {
            (False, False, PortDirection.OUTPUT, PortDirection.INPUT): ConnectionType.OUTPUT_TO_INPUT,
            (True, False, PortDirection.INPUT, PortDirection.INPUT): ConnectionType.TOP_INPUT_TO_INPUT,
            (False, True, PortDirection.OUTPUT, PortDirection.OUTPUT): ConnectionType.OUTPUT_TO_TOP_OUTPUT,
        }.get((src_top, dst_top, *directions))

    @staticmethod
    def _require(result):
        if not result.ok:
            raise ConnectionValidationError(result)

    def _find_inout_net(self, ref):
        return next((net for net in self.project.nets.values() if ref in net.inout_members), None)

    def _create_net(self, name, src, *, inout=False):
        port = self.project.get_endpoint(src)
        net = Net(
            uuid4().hex, self.project._available_generated_name(name), port.width, port.data_type, port.signed,
            driver=None if inout else src,
            net_type=NetType.INOUT if inout else NetType.NORMAL,
        )
        self.project.nets[net.net_id] = net
        return net

    def _join_inout(self, src, dst):
        src_net = self._find_inout_net(src)
        dst_net = self._find_inout_net(dst)
        net = src_net or dst_net or self._create_net(
            suggest_inout_net_name(self.project, src, dst), src, inout=True,
        )
        if src_net is not None and dst_net is not None:
            net.inout_members.extend(dst_net.inout_members)
            for conn in self.project.connections.values():
                if conn.net_id == dst_net.net_id:
                    conn.net_id = net.net_id
            del self.project.nets[dst_net.net_id]
        for ref in (src, dst):
            if ref not in net.inout_members:
                net.inout_members.append(ref)
        return net

    def connect(
        self, src, dst, width_mapping=WidthMapping.FULL, msb=None, lsb=None, custom_pad="",
        replace_existing=False, *, invert: bool = False, index=None,
    ):
        with self.project.transaction("Connect endpoints"):
            result = self.validate(
                src, dst, width_mapping, msb, lsb, custom_pad, replace_existing=replace_existing, invert=invert,
                index=index,
            )
            self._require(result)
            source = self.project.get_endpoint(src)
            if source.direction == PortDirection.INOUT:
                net = self._join_inout(src, dst)
            else:
                if replace_existing:
                    self.clear_concat(dst)
                    for conn in list(self.project.connections.values()):
                        if conn.destination == dst:
                            self.disconnect(conn.conn_id)
                existing_net = index.driver_nets.get(src) if index is not None else self.project.find_net_by_driver(src)
                net = existing_net or self._create_net(
                    suggest_net_name(self.project, src, dst), src,
                )
                net.sinks.append(dst)
            conn = Connection(
                uuid4().hex, src, dst, net.net_id, WidthMapping(width_mapping), msb, lsb,
                result.normalized_custom_pad, self.connection_type(src, dst), invert=invert,
            )
            self.project.connections[conn.conn_id] = conn
            if index is not None:
                index.incoming[dst].append(conn)
                if source.direction != PortDirection.INOUT:
                    index.driver_nets[src] = net
                    index.sink_nets[dst].append(net)
        return conn

    def _prune_net(self, net):
        remaining = [conn for conn in self.project.connections.values() if conn.net_id == net.net_id]
        if not remaining:
            del self.project.nets[net.net_id]
            return
        if net.net_type == NetType.NORMAL:
            net.sinks = [conn.destination for conn in remaining]
            if net.net_name in self.project.top_ports and make_top_ref(net.net_name) not in [net.driver, *net.sinks]:
                name = suggest_net_name(self.project, net.driver, remaining[0].destination)
                net.net_name = self.project._available_generated_name(name)
            return

        # Connections form the edges of the bidirectional net. Removing a bridge
        # can leave two separate groups, each of which needs its own net.
        groups = []
        for conn in remaining:
            members = {conn.source, conn.destination}
            attached = [group for group in groups if group & members]
            for group in attached:
                members.update(group)
                groups.remove(group)
            groups.append(members)
        refs = dict.fromkeys(net.inout_members)
        for conn in remaining:
            refs.update(dict.fromkeys((conn.source, conn.destination)))
        positions = {ref: index for index, ref in enumerate(refs)}
        groups.sort(key=lambda group: min(positions[ref] for ref in group))
        for index, group in enumerate(groups):
            members = sorted(group, key=positions.__getitem__)
            group_net = net
            if index:
                first, second = members[:2]
                name = suggest_inout_net_name(self.project, first, second)
                group_net = Net(
                    uuid4().hex, self.project._available_generated_name(name), net.width,
                    net.data_type, net.signed, net_type=NetType.INOUT, status=net.status,
                )
                self.project.nets[group_net.net_id] = group_net
            group_net.inout_members = members
            if group_net.net_name in self.project.top_ports and make_top_ref(group_net.net_name) not in group:
                name = suggest_inout_net_name(self.project, *members[:2])
                group_net.net_name = self.project._available_generated_name(name)
            for conn in remaining:
                if conn.source in group:
                    conn.net_id = group_net.net_id

    def disconnect(self, conn_id):
        with self.project.transaction("Disconnect"):
            conn = self.project.connections.pop(conn_id, None)
            if conn is not None and conn.net_id in self.project.nets:
                self._prune_net(self.project.nets[conn.net_id])
        return conn

    def connect_interface(
        self, source: str, destination: str, *, instance_name: str = "", replace_existing: bool = False,
    ) -> InterfaceBinding:
        return sv_interface.connect_interface(
            self.project, source, destination, instance_name=instance_name, replace_existing=replace_existing,
        )

    def disconnect_interface(self, binding_id: str) -> InterfaceBinding | None:
        return sv_interface.disconnect_interface(self.project, binding_id)

    def disconnect_endpoint(self, ref):
        with self.project.transaction("Disconnect endpoint"):
            affected = {}
            for conn in list(self.project.connections.values()):
                if ref in (conn.source, conn.destination):
                    del self.project.connections[conn.conn_id]
                    if conn.net_id in self.project.nets:
                        affected[conn.net_id] = self.project.nets[conn.net_id]
            for net in affected.values():
                self._prune_net(net)
            for binding in list(self.project.interface_bindings.values()):
                if ref in (binding.source, binding.destination):
                    self.disconnect_interface(binding.binding_id)
            self.clear_tie_off(ref)
            for binding in list(self.project.concats.values()):
                if ref == binding.target or ref in binding.sources:
                    self.clear_concat(binding.target)

    def update_connection_mapping(self, conn_id, width_mapping, msb=None, lsb=None, custom_pad=""):
        with self.project.transaction("Update connection mapping"):
            conn = self.project.connections[conn_id]
            result = self.validate(
                conn.source, conn.destination, width_mapping, msb, lsb, custom_pad,
                ignore_connection_id=conn_id, check_existing=False, invert=conn.invert,
            )
            self._require(result)
            conn.width_mapping = WidthMapping(width_mapping)
            conn.mapping_msb = msb
            conn.mapping_lsb = lsb
            conn.mapping_custom = result.normalized_custom_pad
            self.project.refresh_connection_states()
        return conn

    def rename_net(self, net_id_or_name: str, new_name: str) -> Net:
        with self.project.transaction("Rename net"):
            net = self.project.nets.get(net_id_or_name) or next(
                (item for item in self.project.nets.values() if item.net_name == net_id_or_name), None,
            )
            if net is None:
                raise KeyError(net_id_or_name)
            refs = [net.driver, *net.sinks, *net.inout_members]
            allow_top_port = new_name if make_top_ref(new_name) in refs else None
            if not self.project._scope_name_available(
                new_name, allow_top_port=allow_top_port, ignore_net_id=net.net_id,
            ):
                raise ValueError(f"Invalid or unavailable net name: {new_name!r}")
            net.net_name = new_name
        return net

    def set_tie_off(self, ref, expr):
        with self.project.transaction("Set tie-off"):
            port = self.project.get_endpoint(ref)
            if (port is None or parse_endpoint_ref(ref)[0] or port.direction != PortDirection.INPUT
                    or not port.type_ok or sv_interface.parse_interface_port(port)):
                raise ValueError("Tie-offs require an instance input with a resolved type")
            if ref in self.project.concats or any(conn.destination == ref for conn in self.project.connections.values()):
                raise ValueError(f"Tie-off Conflict: {ref} already has a driver")
            valid, message = validate_literal(expr, port.width, self.project.settings.wrapper_language)
            if not valid:
                raise ValueError(f"Invalid tie-off for {ref}: {message}")
            self.project.tie_offs[ref] = expr.strip()

    def clear_tie_off(self, ref):
        with self.project.transaction("Clear tie-off"):
            self.project.tie_offs.pop(ref, None)

    def validate_concat(self, target: str, sources: Sequence[str]) -> ValidationResult:
        if not sources or isinstance(sources, str):
            return ValidationResult(False, "INVALID_CONCAT", "Invalid Concatenation", "Expected at least one source")

        widths = []
        for ref, is_source in [(target, False), *((source, True) for source in sources)]:
            port = self.project.get_endpoint(ref)
            if port is None:
                return ValidationResult(False, "UNKNOWN_ENDPOINT", "Unknown Endpoint", f"{ref!r} does not exist")
            if self.project.is_intentionally_floating(ref):
                return ValidationResult(False, "INTENTIONAL_NC", "Intentional NC", f"{ref} is intentionally unconnected")
            top, _, _ = parse_endpoint_ref(ref)
            expects_input = top if is_source else not top
            expected = PortDirection.INPUT if expects_input else PortDirection.OUTPUT
            if port.direction != expected:
                role = "source" if is_source else "target"
                return ValidationResult(
                    False, "DIRECTION_MISMATCH", "Direction Mismatch", f"{ref} cannot be a concatenation {role}",
                )
            if not port.type_ok or sv_interface.parse_interface_port(port):
                return ValidationResult(False, "UNKNOWN_WIDTH", "Unknown Width", f"{ref} has no usable width")
            widths.append(port.width)

        if target in self.project.tie_offs or any(
            conn.destination == target for conn in self.project.connections.values()
        ):
            return ValidationResult(False, "MULTIPLE_DRIVERS", "Multiple Drivers", f"{target} already has a driver")
        target_width, *source_widths = widths
        source_width = sum(source_widths)
        if target_width != source_width:
            return ValidationResult(
                False, "WIDTH_MISMATCH", "Width Mismatch",
                f"Concatenation has {source_width} bits but {target} requires {target_width}",
            )
        return ValidationResult(True)

    def set_concat(self, target: str, sources: Sequence[str], *, comment: str = "") -> ConcatBinding:
        with self.project.transaction("Set concatenation"):
            self._require(self.validate_concat(target, sources))
            binding = ConcatBinding(target, list(sources), comment)
            self.project.concats[target] = binding
        return binding

    def clear_concat(self, target: str) -> ConcatBinding | None:
        with self.project.transaction("Clear concatenation"):
            return self.project.concats.pop(target, None)

    def _export_endpoint(self, ref, direction):
        port = self.project.get_endpoint(ref)
        if port is None:
            raise ValueError(f"Unknown endpoint {ref!r}")
        is_top, owner, port_name = parse_endpoint_ref(ref)
        if is_top or port.direction != direction or not port.type_ok:
            raise ValueError(f"Expected a resolved instance {direction.lower()}: {ref}")
        name = self.project._available_generated_name(suggest_top_port_name(self.project, owner, port_name))
        return self.project.add_top_port(
            name, direction, width=port.width, range=port.range, data_type=port.data_type, signed=port.signed,
        )

    def output_to_top_port(self, src_ref):
        with self.project.transaction("Export output to top port"):
            for conn in self.project.connections.values():
                if conn.source == src_ref and conn.connection_type == ConnectionType.OUTPUT_TO_TOP_OUTPUT:
                    port = self.project.get_endpoint(conn.destination)
                    if port is not None and port.direction == PortDirection.OUTPUT:
                        return port
            port = self._export_endpoint(src_ref, PortDirection.OUTPUT)
            self.connect(src_ref, make_top_ref(port.port_name))
        return port

    def input_from_top_port(self, dst_ref, replace_existing=False):
        with self.project.transaction("Connect input from top port"):
            port = self._export_endpoint(dst_ref, PortDirection.INPUT)
            self.connect(make_top_ref(port.port_name), dst_ref, replace_existing=replace_existing)
        return port
