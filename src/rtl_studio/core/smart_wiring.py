"""Build deterministic connection previews and apply selected proposals."""

import re
from collections import defaultdict
from copy import copy
from dataclasses import dataclass, field
from typing import Iterable

from .connection_engine import ConnectionEngine, type_compatibility
from .models import PortDirection, PortInfo, TopPort, WidthMapping, make_inst_ref, make_top_ref
from .project import Project


@dataclass
class ProposedConnection:
    source: str
    destination: str
    rule: str
    width_mapping: str = "FULL"
    confidence: str = "high"
    reason: str = ""
    valid: bool = True
    conflict_reason: str = ""


@dataclass
class BatchWiringPlan:
    proposals: list[ProposedConnection] = field(default_factory=list)
    skipped: list[ProposedConnection] = field(default_factory=list)
    replace_existing: bool = False
    width_mismatches: list[ProposedConnection] = field(default_factory=list)

    @property
    def valid_count(self) -> int:
        return sum(proposal.valid for proposal in self.proposals)

    @property
    def skipped_count(self) -> int:
        return len(self.skipped) + len(self.proposals) - self.valid_count

    def summary(self) -> str:
        return f"{self.valid_count} ready, {self.skipped_count} skipped"


CLOCK_PATTERNS = (r"(^|_)p?clk(_|$)", r"^clock$")
RESET_PATTERNS = (r"(^|_)(a|s|p)?rst(_?n)?$", r"^presetn$", r"^reset(_?n)?$")
_BUS_SIGNALS = {
    "apb": frozenset("paddr pwrite pwdata prdata pslverr psel penable pready pstrb pprot".split()),
    "sram": frozenset("req we addr wdata rdata ready".split()),
    "fifo": frozenset("wr_en rd_en din dout empty full".split()),
    "axi": frozenset(
        f"{channel}{suffix}"
        for channels, suffixes in (
            (("aw", "ar"), "id addr len size burst lock cache prot qos region user valid ready"),
            (("w",), "id data strb last user valid ready"),
            (("b",), "id resp user valid ready"),
            (("r",), "id data resp last user valid ready"),
        )
        for channel in channels
        for suffix in suffixes.split()
    ),
}


@dataclass(frozen=True)
class _Pin:
    owner: str
    port: PortInfo | TopPort

    @property
    def ref(self) -> str:
        if self.owner == "TOP":
            return make_top_ref(self.port.port_name)
        return make_inst_ref(self.owner, self.port.port_name)

    @property
    def drives(self) -> bool:
        return self.port.direction == (
            PortDirection.INPUT if self.owner == "TOP" else PortDirection.OUTPUT
        )

    @property
    def receives(self) -> bool:
        return self.port.direction == (
            PortDirection.OUTPUT if self.owner == "TOP" else PortDirection.INPUT
        )


def _pins(project: Project, *, include_top=True) -> list[_Pin]:
    pins = [
        _Pin(owner, port)
        for owner, instance in project.instances.items()
        for port in instance.resolved_ports
    ]
    if include_top:
        pins.extend(_Pin("TOP", port) for port in project.top_ports.values())
    return sorted(pins, key=lambda pin: pin.ref)


def _validation_engine(project, replace_existing):
    if not replace_existing or not project.tie_offs:
        return project.connection_engine
    # The connection engine checks tie-offs separately from incoming connections.
    preview = copy(project)
    preview.tie_offs = {}
    return ConnectionEngine(preview)


def _skip(plan, source, destination, rule, message):
    proposal = ProposedConnection(
        source, destination, rule, reason=message, valid=False, conflict_reason=message,
    )
    plan.skipped.append(proposal)
    return proposal


def allowed_width_mappings(source, target):
    """Return the selectable mappings for a resolved directional width mismatch."""
    if (source is None or target is None
            or not isinstance(source.width, int) or not isinstance(target.width, int)
            or not source.type_ok or not target.type_ok
            or PortDirection.INOUT in (source.direction, target.direction)
            or source.width == target.width):
        return []
    if type_compatibility(source, target, WidthMapping.FULL)[0]:
        return []
    if source.width < target.width:
        return [WidthMapping.EXTEND_ZERO, WidthMapping.EXTEND_SIGN, WidthMapping.EXTEND_CUSTOM]
    mappings = [WidthMapping.TRUNCATE, WidthMapping.PART_SELECT]
    if target.width == 1:
        mappings.append(WidthMapping.BIT_SELECT)
    return mappings


def _propose(plan, engine, sources, sink, rule, reason, *, confidence="high"):
    results = [
        (source, engine.validate(source, sink, replace_existing=plan.replace_existing))
        for source in sorted(set(sources))
    ]
    matches = [source for source, verdict in results if verdict.ok]
    if len(matches) == 1:
        plan.proposals.append(ProposedConnection(
            matches[0], sink, rule, reason=reason, confidence=confidence,
        ))
    elif matches:
        _skip(plan, ", ".join(matches), sink, rule, "Ambiguous multiple drivers")
    elif results:
        fallback = _skip(plan, results[0][0], sink, rule, results[0][1].message)
        target_port = engine.project.get_endpoint(sink)
        for source, verdict in results:
            if (verdict.error_code == "WIDTH_MISMATCH"
                    and allowed_width_mappings(engine.project.get_endpoint(source), target_port)):
                proposal = fallback if source == fallback.source else _skip(
                    plan, source, sink, rule, verdict.message,
                )
                plan.width_mismatches.append(proposal)


def _match(project, pins, source_key, target_key, rule, *, replace_existing, confidence="high"):
    plan = BatchWiringPlan(replace_existing=replace_existing)
    engine = _validation_engine(project, replace_existing)
    drivers = defaultdict(list)
    for pin in pins:
        if pin.drives and (stem := source_key(pin)) is not None:
            drivers[stem].append(pin.ref)
    for pin in pins:
        if pin.receives and (stem := target_key(pin)) is not None:
            _propose(plan, engine, drivers.get(stem, ()), pin.ref, rule,
                     f"Matching signal {stem}", confidence=confidence)
    return plan


def plan_exact_name_match(
    project: Project, *, instances: Iterable[str] | None = None, include_top: bool = True,
    replace_existing: bool = False,
) -> BatchWiringPlan:
    """Match by case-sensitive port name. Instance selection limits the recipients."""
    owners = None if instances is None else {instances} if isinstance(instances, str) else set(instances)

    def target_key(pin):
        if pin.owner != "TOP" and (owners is None or pin.owner in owners):
            return pin.port.port_name
        return None

    return _match(project, _pins(project, include_top=include_top),
                  lambda pin: pin.port.port_name, target_key, "Exact name match",
                  replace_existing=replace_existing)


def plan_regex_prefix_match(
    project: Project, *, source_pattern: str, target_pattern: str, source_owner: str | None = None,
    target_owner: str | None = None, replace_existing: bool = False,
) -> BatchWiringPlan:
    """Match the first capture group or the suffix following a matched prefix."""
    def key(pattern, owner):
        regex = re.compile(pattern)

        def stem(pin):
            if owner is not None and pin.owner != owner:
                return None
            name = pin.port.port_name
            if match := regex.search(name):
                if regex.groups:
                    return match[1]
                return name[match.end():] if match.start() == 0 and match.end() < len(name) else match[0]
            return None

        return stem

    return _match(project, _pins(project), key(source_pattern, source_owner),
                  key(target_pattern, target_owner), "Regex / prefix match",
                  replace_existing=replace_existing)


def plan_clock_reset_broadcast(
    project: Project, *, clock_source: str | None = None, reset_source: str | None = None,
    clock_patterns=CLOCK_PATTERNS, reset_patterns=RESET_PATTERNS, replace_existing: bool = False,
) -> BatchWiringPlan:
    """Prefer dedicated generators, then top inputs, then other matching drivers."""
    pins = _pins(project)
    by_ref = {pin.ref: pin for pin in pins}
    plan = BatchWiringPlan(replace_existing=replace_existing)
    engine = _validation_engine(project, replace_existing)
    proposed_sinks = set()
    for explicit, patterns, preferred, top_hint, rule in (
        (clock_source, clock_patterns, ("clk_out", "clk_in"), "clk", "Clock broadcast"),
        (reset_source, reset_patterns, ("srst_n", "rst_n"), "rst", "Reset broadcast"),
    ):
        regexes = [re.compile(pattern, re.IGNORECASE) for pattern in patterns]
        matching = [pin for pin in pins if pin.port.width == 1
                    and any(regex.search(pin.port.port_name) for regex in regexes)]
        if explicit is None:
            def rank(pin):
                name = pin.port.port_name.lower()
                priority = preferred.index(name) if name in preferred else len(preferred)
                return priority, pin.owner != "TOP", pin.ref

            candidates = matching + [
                pin for pin in pins if pin.owner == "TOP" and pin.port.width == 1
                and top_hint in pin.port.port_name.lower()
            ]
            driver = min((pin for pin in candidates if pin.drives and pin.port.type_ok), key=rank, default=None)
            if driver is None:
                continue
            source = driver.ref
        else:
            source = explicit
            driver = by_ref.get(source)
            if driver is None or not driver.drives or driver.port.width != 1 or not driver.port.type_ok:
                _skip(plan, source, "", rule, "Source must be a resolved one-bit driver")
                continue

        for sink in matching:
            if sink.owner not in ("TOP", driver.owner) and sink.receives and sink.ref not in proposed_sinks:
                before = len(plan.proposals)
                _propose(plan, engine, [source], sink.ref, rule, rule)
                if len(plan.proposals) > before:
                    proposed_sinks.add(sink.ref)
    return plan


def _bus_groups(pins):
    groups = defaultdict(dict)
    for pin in pins:
        name = pin.port.port_name.lower()
        for protocol, signals in _BUS_SIGNALS.items():
            for split in (0, *(match.end() for match in re.finditer("_", name))):
                stem = name[split:]
                if protocol == "axi":
                    stem = stem.replace("_", "")
                if stem in signals:
                    groups[pin.owner, protocol, name[:split]][pin.ref] = stem
                    break
    detected = {}
    for key, signals in sorted(groups.items()):
        stems = set(signals.values())
        if len(stems) < 2:
            continue
        # These data signals alone cannot distinguish AXI from SRAM.
        if key[1] in ("sram", "axi") and stems <= {"wdata", "rdata"}:
            continue
        detected[key] = signals
    return detected


def detect_bus_groups(project: Project) -> list[dict]:
    """Return protocol, owner, prefix and endpoint refs for each detected bundle."""
    return [
        {"owner": owner, "protocol": protocol, "prefix": prefix, "ports": list(signals)}
        for (owner, protocol, prefix), signals in _bus_groups(_pins(project)).items()
    ]


def plan_bus_bundle_match(
    project: Project, *, source_owner: str, target_owner: str,
    source_prefix: str = "", target_prefix: str = "", replace_existing: bool = False,
) -> BatchWiringPlan:
    """Match stripped signals in both directions, including TOP boundary ports."""
    plan = BatchWiringPlan(replace_existing=replace_existing)
    if source_owner == target_owner:
        return plan
    pins = [pin for pin in _pins(project) if pin.owner in (source_owner, target_owner)]
    by_owner = {source_owner: source_prefix.lower(), target_owner: target_prefix.lower()}
    groups = _bus_groups(pins)
    keys = defaultdict(set)
    for pin in pins:
        prefix = by_owner[pin.owner]
        name = pin.port.port_name.lower()
        if name.startswith(prefix) and (stem := name[len(prefix):].lstrip("_")):
            keys[pin.ref].add(("", stem))
    for (owner, protocol, prefix), signals in groups.items():
        if not by_owner[owner] or prefix.rstrip("_") == by_owner[owner].rstrip("_"):
            for ref, stem in signals.items():
                keys[ref].add((protocol, stem))

    index = defaultdict(set)
    for pin in pins:
        if pin.drives:
            for key in keys[pin.ref]:
                index[pin.owner, key].add(pin.ref)

    engine = _validation_engine(project, replace_existing)
    for pin in pins:
        if pin.receives:
            peer = target_owner if pin.owner == source_owner else source_owner
            # Prefer explicit or exact name matches over inferred protocol aliases.
            direct = {source for key in keys[pin.ref] if not key[0] for source in index[peer, key]}
            inferred = {source for key in keys[pin.ref] if key[0] for source in index[peer, key]}
            _propose(plan, engine, direct or inferred, pin.ref, "Bus / interface bundle",
                     "Matching bundle signal", confidence="high" if direct else "medium")
    return plan


def apply_wiring_plan(
    project: Project, plan: BatchWiringPlan, *, label: str = "Smart batch connect",
) -> tuple[int, list[str]]:
    """Revalidate against live state before committing the selected batch."""
    engine = project.connection_engine
    connected = 0
    errors = []
    with project.transaction(label):
        for proposal in plan.proposals:
            if not proposal.valid:
                continue
            source, sink = proposal.source, proposal.destination
            validator = _validation_engine(project, plan.replace_existing)
            verdict = validator.validate(
                source, sink, proposal.width_mapping, replace_existing=plan.replace_existing,
            )
            if not verdict.ok:
                errors.append(f"{source} → {sink}: {verdict.message}")
                continue
            if plan.replace_existing and sink in project.tie_offs:
                engine.clear_tie_off(sink)
            engine.connect(source, sink, proposal.width_mapping, replace_existing=plan.replace_existing)
            connected += 1
    return connected, errors
