"""Project-level design rules, diagnostics and scoped waivers."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field, replace
from enum import IntEnum

from rtl_studio.checker.cdc import analyze_clock_domains
from rtl_studio.core.connection_engine import type_compatibility
from rtl_studio.core.models import (
    ConnectionStatus, ConnectionType, InstanceStatus, NetType, PortDirection, PortTypeStatus,
    WidthMapping, make_inst_ref, make_top_ref, parse_endpoint_ref,
)
from rtl_studio.core.width_mapping import validate_literal, validate_width_mapping


class DrcSeverity(IntEnum):
    ERROR = 0
    WARNING = 1
    INFO = 2
    WAIVED = 3


@dataclass(frozen=True)
class DrcFinding:
    rule_id: str
    severity: DrcSeverity
    description: str
    endpoint: str = ""
    instance: str = ""
    port: str = ""
    net_id: str = ""
    net: str = ""
    original_severity: DrcSeverity | None = None
    waiver_reason: str = ""

    def to_dict(self) -> dict:
        return {
            **asdict(self),
            "severity": self.severity.name,
            "original_severity": self.original_severity.name if self.original_severity is not None else None,
        }


@dataclass
class DrcReport:
    findings: list[DrcFinding] = field(default_factory=list)

    @property
    def error_count(self):
        return self._count(DrcSeverity.ERROR)

    @property
    def warning_count(self):
        return self._count(DrcSeverity.WARNING)

    @property
    def info_count(self):
        return self._count(DrcSeverity.INFO)

    @property
    def waived_count(self):
        return self._count(DrcSeverity.WAIVED)

    def _count(self, severity):
        return sum(finding.severity == severity for finding in self.findings)

    @property
    def passed(self):
        return self.error_count == 0

    def to_dict(self) -> dict:
        return {
            "passed": self.passed, "error_count": self.error_count, "warning_count": self.warning_count,
            "info_count": self.info_count, "waived_count": self.waived_count,
            "findings": [finding.to_dict() for finding in self.findings],
        }

    def format_table(self) -> str:
        if not self.findings:
            return ""
        rows = [("Severity", "Rule", "Location", "Description")]
        rows.extend(
            (
                finding.severity.name, finding.rule_id,
                finding.endpoint or finding.instance or finding.net or "-",
                f"{finding.description} (waived: {finding.waiver_reason})"
                if finding.waiver_reason else finding.description,
            )
            for finding in self.findings
        )
        widths = [max(map(len, column)) for column in zip(*rows)]
        return "\n".join(
            "  ".join(value.ljust(width) for value, width in zip(row, widths)).rstrip()
            for row in rows
        )


_ERROR = DrcSeverity.ERROR
_WARNING = DrcSeverity.WARNING
_INOUT_TYPES = {ConnectionType.INOUT_TO_INOUT, ConnectionType.TOP_INOUT_TO_INOUT}
_UNRESOLVED = {
    PortTypeStatus.UNRESOLVED_TYPE, PortTypeStatus.UNSUPPORTED_INTERFACE, PortTypeStatus.UNSUPPORTED_TYPE,
}


def _finding(rule, description, endpoint="", net=None, *, instance="", severity=_ERROR):
    port = ""
    if endpoint:
        try:
            _, instance, port = parse_endpoint_ref(endpoint)
        except ValueError:
            pass
    return DrcFinding(
        rule, severity, description, endpoint, instance, port,
        net.net_id if net else "", net.net_name if net else "",
    )


class DrcChecker:
    @staticmethod
    def run(project, *, language=None) -> DrcReport:
        audit = _Audit(project, language or project.settings.wrapper_language)
        findings = list(dict.fromkeys(
            audit.endpoints() + audit.nets() + audit.connections() + audit.concats() + audit.tie_offs()
        ))
        findings.extend(audit.cdc())
        for index, finding in enumerate(findings):
            if finding.rule_id in {"INVALID_TIE_OFF", "UNKNOWN_PARAMETER", "INTENTIONAL_NC_CONFLICT"}:
                continue
            waiver = project.find_waiver(finding.rule_id, finding.instance or "*", finding.port or "*")
            if waiver:
                findings[index] = replace(
                    finding, severity=DrcSeverity.WAIVED, original_severity=finding.severity,
                    waiver_reason=waiver.reason,
                )
        findings.sort(key=lambda item: (item.severity, item.rule_id, item.instance, item.port, item.description))
        return DrcReport(findings)


class _Audit:
    def __init__(self, project, language):
        self.project = project
        self.language = language
        self.nc = project.intentional_float_endpoints()
        self.destinations = set(project.concats)
        self.concat_sources = {ref for binding in project.concats.values() for ref in binding.sources}
        self.normal_incoming = defaultdict(list)
        self.driver_nets = defaultdict(list)
        self.normal_nets = defaultdict(list)
        self.sink_nets = defaultdict(list)
        self.inout_nets = defaultdict(list)
        for conn in project.connections.values():
            self.destinations.add(conn.destination)
            if not self._is_inout(conn):
                self.normal_incoming[conn.destination].append(conn)
        for net in project.nets.values():
            if net.net_type == NetType.INOUT:
                for ref in dict.fromkeys(net.inout_members):
                    self.inout_nets[ref].append(net)
            else:
                if net.driver:
                    self.driver_nets[net.driver].append(net)
                    self.normal_nets[net.driver].append(net)
                for ref in dict.fromkeys(net.sinks):
                    self.normal_nets[ref].append(net)
                    self.sink_nets[ref].append(net)

    def _is_inout(self, conn):
        net = self.project.nets.get(conn.net_id)
        pairing = (self.project.get_endpoint(conn.source), self.project.get_endpoint(conn.destination))
        return (
            conn.connection_type in _INOUT_TYPES or (net is not None and net.net_type == NetType.INOUT)
            or all(port is not None and port.direction == PortDirection.INOUT for port in pairing)
        )

    def endpoints(self):
        findings = []
        for instance in self.project.instances.values():
            module = self.project.modules.get(instance.module_name)
            unknown = (module.unknown_parameter_overrides(instance.parameter_overrides)
                       if module is not None else sorted(instance.parameter_overrides))
            if unknown:
                findings.append(_finding(
                    "UNKNOWN_PARAMETER", f"Unknown or non-overridable parameter(s): {', '.join(unknown)}",
                    instance=instance.instance_name,
                ))
            if instance.status != InstanceStatus.OK:
                findings.append(_finding(
                    "INSTANCE_ERROR", instance.status_message or "Instance elaboration failed",
                    instance=instance.instance_name,
                ))
            for port in instance.resolved_ports:
                ref = make_inst_ref(instance.instance_name, port.port_name)
                if port.direction == PortDirection.INPUT and port.type_ok:
                    if ref not in self.destinations and ref not in self.project.tie_offs:
                        findings.append(_finding("UNCONNECTED_INPUT", "Input has no driver or tie-off", ref))
                if port.direction == PortDirection.OUTPUT and not self.driver_nets[ref] and ref not in self.concat_sources:
                    findings.append(_finding("FLOATING_OUTPUT", "Output has no sinks", ref, severity=_WARNING))
                if not port.type_ok and port.type_status == PortTypeStatus.UNKNOWN:
                    findings.append(_finding("UNKNOWN_WIDTH", port.type_reason or "Port width is unknown", ref))
                if port.type_status in _UNRESOLVED or port.type_status not in PortTypeStatus:
                    findings.append(_finding("UNRESOLVED_TYPE", port.type_reason or str(port.type_status), ref))
                if port.direction == PortDirection.INOUT and ref not in self.inout_nets:
                    findings.append(_finding("UNCONNECTED_INOUT", "Inout port has no inout net", ref))
        for port in self.project.top_ports.values():
            ref = make_top_ref(port.port_name)
            used = {
                PortDirection.INPUT: ref in self.concat_sources or any(net.sinks for net in self.driver_nets[ref]),
                PortDirection.OUTPUT: ref in self.destinations,
                PortDirection.INOUT: ref in self.inout_nets,
            }[port.direction]
            if not used:
                findings.append(_finding("TOP_PORT_UNUSED", "Top port is unused", ref, severity=_WARNING))
        for ref in self.nc:
            port = self.project.get_endpoint(ref)
            if port is None or ref.startswith("TOP:") or port.direction != PortDirection.OUTPUT:
                findings.append(_finding("INTENTIONAL_NC_CONFLICT", "Intentional NC requires an instance output", ref))
            elif self.normal_nets[ref] or ref in self.concat_sources:
                findings.append(_finding("INTENTIONAL_NC_CONFLICT", "Intentional NC output has a binding", ref))
        return findings

    def tie_offs(self):
        findings = []
        for ref, literal in self.project.tie_offs.items():
            port = self.project.get_endpoint(ref)
            if port is None or ref.startswith("TOP:") or port.direction != PortDirection.INPUT or not port.type_ok:
                findings.append(_finding("INVALID_TIE_OFF", "Tie-off requires a resolved instance input", ref))
                continue
            valid, message = validate_literal(literal, port.width, self.language)
            if message:
                rule = "TIE_OFF_WIDTH" if valid else "INVALID_TIE_OFF"
                findings.append(_finding(rule, message, ref, severity=_WARNING if valid else _ERROR))
        return findings

    def nets(self):
        findings = []
        for net in self.project.nets.values():
            if net.net_type == NetType.INOUT:
                findings.extend(self._inout_net(net))
                continue
            driver = self.project.get_endpoint(net.driver)
            if driver is None:
                findings.append(_finding("NO_DRIVER", "Normal net has no valid driver", net.driver or "", net))
            else:
                top, _, _ = parse_endpoint_ref(net.driver)
                expected = PortDirection.INPUT if top else PortDirection.OUTPUT
                if driver.direction != expected:
                    findings.append(_finding("DIRECTION_MISMATCH", "Normal net has an invalid driver direction", net.driver, net))
            if net.driver and not net.sinks and net.driver not in self.concat_sources:
                findings.append(_finding("FLOATING_OUTPUT", "Output has no sinks", net.driver, net, severity=_WARNING))
        for ref, nets in self.sink_nets.items():
            if len(nets) > 1:
                findings.append(_finding("MULTIPLE_DRIVERS", "Sink belongs to multiple normal nets", ref))
        for ref, nets in self.driver_nets.items():
            if len(nets) > 1:
                findings.append(_finding("MULTIPLE_DRIVERS", "Driver owns multiple normal nets", ref))
        for ref, nets in self.inout_nets.items():
            if len(nets) > 1:
                findings.append(_finding("INOUT_CONFLICT", "Endpoint belongs to multiple inout nets", ref))
            if self.normal_nets[ref]:
                findings.append(_finding("INOUT_CONFLICT", "Endpoint belongs to both normal and inout nets", ref))
        return findings

    def _inout_net(self, net):
        findings = []
        members = list(dict.fromkeys(net.inout_members))
        if len(members) < 2:
            findings.append(_finding("INOUT_CONFLICT", "Inout net requires at least two members", net=net))
        widths = {}
        for ref in members:
            port = self.project.get_endpoint(ref)
            if port is None or port.direction != PortDirection.INOUT:
                findings.append(_finding("INOUT_CONFLICT", "Inout net member is missing or has invalid direction", ref, net))
            elif port.type_ok:
                widths[ref] = port.width
        if widths:
            counts = Counter(widths.values())
            expected = net.width if counts[net.width] == max(counts.values()) else counts.most_common(1)[0][0]
            findings.extend(
                _finding("WIDTH_MISMATCH", f"Inout member width {width} differs from net width {expected}", ref, net)
                for ref, width in widths.items() if width != expected
            )
        return findings

    def connections(self):
        findings = []
        for conn in self.project.connections.values():
            findings.extend(self._connection(conn))
        return findings

    def cdc(self):
        findings = []
        for crossing in analyze_clock_domains(self.project).crossings:
            _, instance, port = parse_endpoint_ref(crossing.target_endpoint)
            findings.append(DrcFinding(
                crossing.rule_id, _WARNING,
                f"Clock domain crossing ({crossing.source_domain} -> {crossing.target_domain}): {crossing.suggestion}",
                crossing.target_endpoint, instance, port, crossing.net_id, crossing.net_name,
            ))
        return findings

    def concats(self):
        findings = []
        for target, binding in self.project.concats.items():
            if target != binding.target:
                findings.append(_finding("INVALID_CONCAT", "Concatenation target disagrees with its key", target))
                continue
            result = self.project.connection_engine.validate_concat(target, binding.sources)
            if not result.ok:
                findings.append(_finding(result.error_code, result.message, target))
        return findings

    def _connection(self, conn):
        findings = []
        src, dst = conn.source, conn.destination
        net = self.project.nets.get(conn.net_id)
        source = self.project.get_endpoint(src)
        target = self.project.get_endpoint(dst)
        inout = self._is_inout(conn)

        def add(rule, message, *, endpoint=dst, severity=_ERROR):
            findings.append(_finding(rule, message, endpoint, net, severity=severity))

        if len(self.normal_incoming[dst]) > 1 and not inout:
            add("MULTIPLE_DRIVERS", "Destination has multiple incoming connections")
        if dst in self.project.tie_offs:
            add("MULTIPLE_DRIVERS", "Destination has both a connection and a tie-off")
        if net is None:
            add("STALE_CONNECTION", f"Connection net {conn.net_id!r} is missing")
        elif net.net_type == NetType.NORMAL and src != net.driver:
            add("MULTIPLE_DRIVERS", f"Connection source {src} does not match the normal net driver")
        if source is None:
            add("STALE_CONNECTION", "Connection source no longer exists", endpoint=src)
        if target is None:
            add("STALE_CONNECTION", "Connection destination no longer exists")
        if inout:
            if conn.invert:
                add("INOUT_CONFLICT", "Inout connections cannot be inverted")
            if conn.width_mapping != WidthMapping.FULL:
                add("INOUT_CONFLICT", "Inout connections require full width mapping")
            if net is not None and (
                net.net_type != NetType.INOUT or not {src, dst}.issubset(net.inout_members)
            ):
                add("INOUT_CONFLICT", "Connection endpoints do not share its inout net")
        if source is not None and target is not None:
            actual = self.project.connection_engine.connection_type(src, dst)
            valid_directions = actual in _INOUT_TYPES if inout else actual is not None and actual not in _INOUT_TYPES
            if src == dst or not valid_directions:
                add("DIRECTION_MISMATCH", f"Invalid direction pairing from {src} to {dst}")
            if source.type_ok and target.type_ok:
                if inout:
                    if source.width != target.width:
                        add("WIDTH_MISMATCH", f"Inout widths differ ({source.width} and {target.width})")
                else:
                    valid, message, _ = validate_width_mapping(
                        conn.width_mapping, source.width, target.width,
                        conn.mapping_msb, conn.mapping_lsb, conn.mapping_custom,
                    )
                    if not valid:
                        add("WIDTH_MISMATCH", message)
                error, warnings = type_compatibility(source, target, conn.width_mapping)
                if error:
                    add("TYPE_MISMATCH", error)
                for warning in warnings:
                    add("TYPE_MISMATCH", warning, severity=_WARNING)
        if conn.status == ConnectionStatus.STALE and not findings:
            add("STALE_CONNECTION", conn.status_message or "Connection is stale")
        return findings
