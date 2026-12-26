"""Compatibility adapters for the desktop, CLI and legacy wiring callers."""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Iterable

from .bus_templates import (
    BusProtocolTemplate,
    NamingConvention,
    apply_custom_net_name,
    recognize_interfaces_with_templates,
    resolve_bus_templates,
    resolve_naming_convention,
)
from .connection_engine import ConnectionIndex, type_compatibility
from .models import WidthMapping, parse_endpoint_ref
from .naming import CLOCK_PATTERNS, RESET_PATTERNS, TimingSignal, endpoint_drives, endpoint_receives
from .project import Project
from .stitch_plan import (_build, _scope, bus_decisions, evaluate_candidates, indexed_candidates)
from .width_mapping import allowed_width_mappings as _allowed_width_mappings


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


def _adapt(decisions, replace_existing):
    plan = BatchWiringPlan(replace_existing=replace_existing)
    reported = set()
    for decision in decisions:
        row = decision.row
        approved = row["status"] == "ready"
        proposal = ProposedConnection(
            row["source"], row["target"], row["rule"], confidence=row["confidence"], reason=row["reason"],
            valid=approved, conflict_reason="" if approved else row["reason"],
        )
        if approved:
            plan.proposals.append(proposal)
        elif proposal.destination not in reported:
            plan.skipped.append(proposal)
            reported.add(proposal.destination)
        if row["status"] == "width":
            plan.width_mismatches.append(proposal)
    return plan


def allowed_width_mappings(source, target):
    """Return selectable mappings when types and directions permit conversion."""
    mappings = _allowed_width_mappings(source, target)
    return mappings if mappings and not type_compatibility(source, target, WidthMapping.FULL)[0] else []


def plan_exact_name_match(
    project: Project, *, instances: Iterable[str] | None = None, include_top: bool = True,
    replace_existing: bool = False,
) -> BatchWiringPlan:
    """Match case-sensitive names. Instance selection limits the recipients."""
    owners = set(project.instances if instances is None else [instances] if isinstance(instances, str) else instances)
    _, decisions, _ = _build(
        project, _scope(project, {"mode": "exact"}), include_top=include_top,
        target_owners=owners, replace_existing=replace_existing,
    )
    return _adapt(decisions, replace_existing)


def plan_regex_prefix_match(
    project: Project, *, source_pattern: str, target_pattern: str, source_owner: str | None = None,
    target_owner: str | None = None, replace_existing: bool = False,
) -> BatchWiringPlan:
    """Match the first capture group or the suffix following a matched prefix."""
    index = ConnectionIndex(project)

    def key(pattern, owner):
        regex = re.compile(pattern)

        def stems(ref):
            _, pin_owner, name = parse_endpoint_ref(ref)
            if owner is not None and pin_owner != owner:
                return ()
            if match := regex.search(name):
                if regex.groups:
                    return (match[1],) if match[1] is not None else ()
                return (name[match.end():] or match[0],) if match.start() == 0 else (match[0],)
            return ()

        return stems

    drivers = [ref for ref, port in index.ports.items() if endpoint_drives(ref, port)]
    sinks = [ref for ref, port in index.ports.items() if endpoint_receives(ref, port)]
    candidates = indexed_candidates(
        drivers, sinks, key(source_pattern, source_owner), key(target_pattern, target_owner), "Regex / prefix match",
    )
    return _adapt(evaluate_candidates(project, index, candidates, replace_existing=replace_existing), replace_existing)


def plan_clock_reset_broadcast(
    project: Project, *, clock_source: str | None = None, reset_source: str | None = None,
    clock_patterns=CLOCK_PATTERNS, reset_patterns=RESET_PATTERNS, replace_existing: bool = False,
) -> BatchWiringPlan:
    """Preview a timing broadcast without selecting among competing generators."""
    scope = _scope(project, {"mode": "clk-rst"})

    def custom_classification(ports):
        patterns = (("clock", clock_patterns, CLOCK_PATTERNS), ("reset", reset_patterns, RESET_PATTERNS))
        return {
            ref: TimingSignal(kind, "default", "active_low" if kind == "reset" and port.port_name.endswith("n")
                              else "active_high" if kind == "reset" else "")
            for kind, supplied, defaults in patterns if supplied != defaults
            for ref, port in ports.items() if any(re.search(pattern, port.port_name, re.I) for pattern in supplied)
        }

    index, decisions, _ = _build(
        project, scope, target_owners=set(project.instances),
        explicit_timing={"clock": clock_source, "reset": reset_source}, timing_override=custom_classification,
        replace_existing=replace_existing,
    )
    plan = _adapt(decisions, replace_existing)
    for ref, rule in ((clock_source, "Clock broadcast"), (reset_source, "Reset broadcast")):
        if ref is not None:
            port = index.ports.get(ref)
            if port is None or not port.type_ok or port.width != 1 or not endpoint_drives(ref, port):
                reason = "Source must be a resolved one-bit driver"
                plan.skipped.append(ProposedConnection(ref, "", rule, reason=reason, valid=False, conflict_reason=reason))
    return plan


def detect_bus_groups(
    project: Project,
    *,
    custom_templates: Sequence[BusProtocolTemplate] | None = None,
) -> list[dict]:
    """Return stable interface IDs and structured member metadata for each bundle."""
    templates = resolve_bus_templates(project, custom_templates)
    by_name = {tpl.name: tpl for tpl in templates}
    groups = []
    for group in recognize_interfaces_with_templates(ConnectionIndex(project).ports, templates):
        entry = {
            "interfaceId": group.interface_id, "owner": group.owner, "protocol": group.protocol,
            "role": group.role, "prefix": group.prefix,
            "ports": [member.endpoint for member in group.members],
            "members": [asdict(member) for member in group.members],
            "missing": list(group.missing), "duplicates": list(group.duplicates),
        }
        tpl = by_name.get(group.protocol)
        if tpl is not None:
            entry["displayName"] = tpl.display_name or tpl.name
            entry["signalClass"] = tpl.signal_class
            if tpl.color_hex is not None:
                entry["colorHex"] = tpl.color_hex
            entry["custom"] = True
        groups.append(entry)
    return groups


def plan_bus_bundle_match(
    project: Project, *, source_owner: str, target_owner: str,
    source_prefix: str = "", target_prefix: str = "", replace_existing: bool = False,
    custom_templates: Sequence[BusProtocolTemplate] | None = None,
) -> BatchWiringPlan:
    """Match interface members and explicitly selected prefix bundles bidirectionally."""
    if source_owner == target_owner:
        return BatchWiringPlan(replace_existing=replace_existing)
    index = ConnectionIndex(project)
    prefixes = {0: source_prefix.lower().rstrip("_"), 1: target_prefix.lower().rstrip("_")}
    templates = resolve_bus_templates(project, custom_templates)
    interfaces = recognize_interfaces_with_templates(index.ports, templates)

    def refs(owner, prefix):
        bundles = [group for group in interfaces if group.owner == owner]
        plain_protocols = {group.protocol for group in bundles if not group.prefix} if not prefix else set()
        excluded = {
            member.endpoint for group in bundles for member in group.members
            if group.prefix and group.protocol in plain_protocols
        }
        return [
            ref for ref, port in index.ports.items()
            if parse_endpoint_ref(ref)[1] == owner and ref not in excluded and (
                not prefix or port.port_name.lower().startswith(prefix)
            )
        ]

    decisions = bus_decisions(
        project, index, refs(source_owner, prefixes[0]), refs(target_owner, prefixes[1]),
        prefixes=prefixes, replace_existing=replace_existing, recognized_only=not any(prefixes.values()),
        custom_templates=templates,
    )
    return _adapt(decisions, replace_existing)


def apply_wiring_plan(
    project: Project, plan: BatchWiringPlan, *, label: str = "Smart batch connect",
    naming: NamingConvention | None = None,
    custom_templates: Sequence[BusProtocolTemplate] | None = None,
) -> tuple[int, list[str]]:
    """Revalidate desktop selections while preserving the legacy per-row error report."""
    selected = [proposal for proposal in plan.proposals if proposal.valid]
    if not selected:
        return 0, []
    engine = project.connection_engine
    index = None if plan.replace_existing else ConnectionIndex(project)
    effective_naming = resolve_naming_convention(project, naming)
    interfaces = (
        recognize_interfaces_with_templates(
            (index or ConnectionIndex(project)).ports,
            resolve_bus_templates(project, custom_templates),
        )
        if effective_naming is not None else None
    )
    occurrences = Counter(proposal.destination for proposal in selected)
    connected = 0
    errors = []
    with project.transaction(label):
        for proposal in selected:
            source, sink = proposal.source, proposal.destination
            if occurrences[sink] > 1:
                errors.append(f"{source} → {sink}: Ambiguous multiple drivers")
                continue
            verdict = engine.validate(
                source, sink, proposal.width_mapping, replace_existing=plan.replace_existing,
                ignore_tie_off=plan.replace_existing, index=index,
            )
            if not verdict.ok:
                errors.append(f"{source} → {sink}: {verdict.message}")
                continue
            if plan.replace_existing and sink in project.tie_offs:
                engine.clear_tie_off(sink)
            before_nets = set(project.nets)
            conn = engine.connect(source, sink, proposal.width_mapping, replace_existing=plan.replace_existing, index=index)
            apply_custom_net_name(project, conn, before_nets, effective_naming, interfaces=interfaces)
            connected += 1
    return connected, errors
