"""Infer clock domains and flag direct data crossings in the integration graph."""

import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field

from rtl_studio.core.connection_engine import ConnectionIndex
from rtl_studio.core.models import NetType, PortDirection, parse_endpoint_ref
from rtl_studio.core.naming import classify_timing, endpoint_drives
from rtl_studio.core.project import Project


@dataclass(frozen=True)
class CdcCrossing:
    source_endpoint: str
    target_endpoint: str
    source_domain: str
    target_domain: str
    net_id: str
    net_name: str
    conn_id: str
    rule_id: str = "CDC_CROSSING"
    suggestion: str = "Insert 2-FF synchronizer or Async FIFO"


@dataclass
class CdcReport:
    instance_domains: dict[str, list[str]] = field(default_factory=dict)
    crossings: list[CdcCrossing] = field(default_factory=list)


_BRIDGE = re.compile(r"sync|cdc|async_fifo|bridge", re.IGNORECASE)


def _clock_source_name(port_name):
    timing = classify_timing(port_name)
    if timing is None or timing.kind != "clock":
        return f"clk_{port_name.lower()}"
    if timing.domain == "default":
        return port_name.lower().replace("clock", "clk", 1)
    return f"clk_{timing.domain}"


def analyze_clock_domains(project: Project, *, explicit_domains: Mapping[str, str] | None = None) -> CdcReport:
    """Use the driving clock endpoints as domain roots and report single-domain crossings."""
    overrides = explicit_domains or {}
    index = ConnectionIndex(project)
    ports = index.ports
    timing = {
        ref: signal for ref, port in ports.items()
        if (signal := classify_timing(port.port_name)) is not None
    }
    clock_inputs = {
        ref for ref, signal in timing.items() if signal.kind == "clock" and ports[ref].width == 1
        and not ref.startswith("TOP:") and ports[ref].direction == PortDirection.INPUT
    }
    clock_drivers = defaultdict(set)

    def record_clock(source, target):
        if target not in clock_inputs:
            return
        port, signal = ports.get(source), timing.get(source)
        if port is not None and port.width == 1 and endpoint_drives(source, port):
            if signal is None or signal.kind == "clock":
                clock_drivers[parse_endpoint_ref(target)[1]].add(source)

    for net in project.nets.values():
        if net.net_type == NetType.NORMAL:
            for target in net.sinks:
                record_clock(net.driver, target)
    for connection in project.connections.values():
        record_clock(connection.source, connection.destination)
    for binding in project.concats.values():
        if len(binding.sources) == 1:
            record_clock(binding.sources[0], binding.target)

    source_names = {ref: _clock_source_name(ports[ref].port_name) for refs in clock_drivers.values() for ref in refs}
    name_counts = Counter(source_names.values())
    for ref, name in source_names.items():
        if name_counts[name] > 1:
            # Distinct clock outputs may have the same port name or normalized spelling.
            source_names[ref] = ref
    inferred = {
        instance: {source_names[ref] for ref in refs} for instance, refs in clock_drivers.items()
    }
    report = CdcReport({
        name: [overrides[name]] if name in overrides else sorted(inferred.get(name, ()))
        for name in project.instances
    })
    bridges = {name for name, instance in project.instances.items() if _BRIDGE.search(instance.module_name)}
    clock_sources = source_names.keys()

    def inspect(source, target, conn_id, net=None):
        if source in timing or target in timing or source in clock_sources:
            return
        driver, sink = ports.get(source), ports.get(target)
        if driver is None or sink is None or source.startswith("TOP:") or target.startswith("TOP:"):
            return
        if driver.direction != PortDirection.OUTPUT or sink.direction != PortDirection.INPUT:
            return
        source_inst, target_inst = parse_endpoint_ref(source)[1], parse_endpoint_ref(target)[1]
        if source_inst in bridges or target_inst in bridges:
            return
        source_domains = report.instance_domains[source_inst]
        target_domains = report.instance_domains[target_inst]
        if len(source_domains) != 1 or len(target_domains) != 1 or source_domains == target_domains:
            return
        domains = {source_domains[0], target_domains[0]}
        if domains.issubset(inferred.get(source_inst, ())) or domains.issubset(inferred.get(target_inst, ())):
            return
        report.crossings.append(CdcCrossing(
            source, target, source_domains[0], target_domains[0], net.net_id if net else "",
            net.net_name if net else "", conn_id,
        ))

    for connection in project.connections.values():
        inspect(connection.source, connection.destination, connection.conn_id, project.nets.get(connection.net_id))
    for binding in project.concats.values():
        for source in dict.fromkeys(binding.sources):
            inspect(source, binding.target, f"concat:{binding.target}", index.driver_nets.get(source))
    return report
