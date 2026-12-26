"""Plan wiring without editing a project and apply an explicitly selected batch."""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from .bus_templates import (
    BusProtocolTemplate,
    NamingConvention,
    apply_custom_net_name,
    recognize_interfaces_with_templates,
    resolve_bus_templates,
    resolve_naming_convention,
    suggest_custom_net_name,
)
from .connection_engine import ConnectionIndex, validate_literal
from .models import WidthMapping
from .naming import (
    classify_timing, endpoint_drives, endpoint_receives, explicit_signal_stem, signal_name,
)
from .project import Project
from .width_mapping import allowed_width_mappings


EXACT_RULE = "Exact name match"
BUS_RULE = "Bus / interface bundle"
CLOCK_RULE = "Clock broadcast"
RESET_RULE = "Reset broadcast"
_RULE_VERSION = 1
_MODES = {"auto", "exact", "clk-rst", "bus"}


class StitchPlanError(ValueError):
    def __init__(self, message, *, code=-32602):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class _Candidate:
    source: str
    target: str
    rule: str
    reason: str
    review: str = ""
    hard_block: bool = False
    explicit_timing: bool = False


@dataclass
class _Decision:
    row: dict
    selectable: bool


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value):
    return sha256(_json(value).encode()).hexdigest()


def _fingerprint(project):
    state = project.to_dict()
    state["settings"].pop("gui_state", None)
    extra_paths = [
        *state["settings"]["rtl_files"], *state["settings"]["file_order"], *state["settings"]["filelists"],
        *(module["source_file"] for module in state["modules"] if module["source_file"]),
        *(path for package in state["ip_packages"] for path in package["rtl_files"]),
    ]
    paths = dict.fromkeys([*state["source_fingerprints"], *extra_paths])
    base = project.path.parent if project.path else Path.cwd()
    dependencies = {}
    for path in paths:
        try:
            dependencies[path] = sha256((base / path).read_bytes()).hexdigest()
        except OSError:
            dependencies[path] = None
    return _digest((str(project.path or ""), state, dependencies))


def _scope(project, scope):
    if not isinstance(scope, dict) or scope.keys() - {"mode", "owners", "groups", "domains"}:
        raise StitchPlanError("Expected a stitch scope with mode, owners, groups and domains")
    mode = scope.get("mode", "auto")
    owners = scope.get("owners", [])
    groups = scope.get("groups")
    domains = scope.get("domains", {})
    available = {"TOP", *project.instances}
    if not isinstance(mode, str) or mode not in _MODES:
        raise StitchPlanError(f"Unknown stitch mode: {mode!r}")
    if (not isinstance(owners, list) or not all(isinstance(owner, str) and owner in available for owner in owners)):
        raise StitchPlanError("Stitch owners must be an array of instance names or TOP")
    if groups is not None and (
        mode not in {"auto", "bus", "clk-rst"} or not isinstance(groups, list) or len(groups) != 2
        or not all(isinstance(group, str) and group for group in groups) or groups[0] == groups[1]
    ):
        raise StitchPlanError("Choose two different stitch groups")
    if not isinstance(domains, dict) or not all(
        isinstance(key, str) and isinstance(value, str) and value.strip() for key, value in domains.items()
    ):
        raise StitchPlanError("Clock domains must map endpoint or owner names to nonempty domain names")
    return {"mode": mode, "owners": sorted(set(owners)), "groups": groups, "domains": domains}


def _plan_id(fingerprint, scope):
    # The scope travels with the ID so a JSON round trip can be revalidated
    # without trusting the supplied rows or keeping server-side plan state.
    encoded = urlsafe_b64encode(_json(scope).encode()).decode().rstrip("=")
    return f"{_digest((_RULE_VERSION, fingerprint, scope))}.{encoded}"


def _scope_from_id(plan_id):
    try:
        digest, encoded = plan_id.split(".", 1)
        if len(digest) != 64:
            raise ValueError
        return json.loads(urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    except (AttributeError, ValueError, UnicodeError) as error:
        raise StitchPlanError("Invalid stitch plan ID") from error


def _owner(ref):
    return "TOP" if ref.startswith("TOP:") else ref.split(".", 1)[0]


def _domain(ref, timing, domains):
    return domains.get(ref, domains.get(_owner(ref), timing.domain)).strip().lower()


def _timing_problem(source, target, source_timing, target_timing, domains, *, explicit=False):
    if source_timing is None and target_timing is None:
        return "", False
    if source_timing is None or target_timing is None or source_timing.kind != target_timing.kind:
        return "Clock/reset signal kind conflict", True
    if source_timing.polarity != target_timing.polarity:
        return f"Reset polarity conflict ({source_timing.polarity} to {target_timing.polarity})", True
    source_sync, target_sync = source_timing.synchronization, target_timing.synchronization
    if source_sync and target_sync and source_sync != target_sync:
        return f"Reset synchronization conflict ({source_sync} to {target_sync})", True
    left, right = _domain(source, source_timing, domains), _domain(target, target_timing, domains)
    if left != right and not explicit:
        return f"{source_timing.kind.capitalize()} domain conflict ({left} to {right})", True
    return "", False


def _timing_candidates(ports, drivers, sinks, timing, domains, explicit):
    by_kind = defaultdict(list)
    by_domain = defaultdict(list)
    for ref in drivers:
        signal = timing.get(ref)
        if signal is not None and ports[ref].width == 1:
            by_kind[signal.kind].append(ref)
            by_domain[signal.kind, _domain(ref, signal, domains)].append(ref)
    for target in sinks:
        signal = timing.get(target)
        if signal is None or ports[target].width != 1:
            continue
        choice = explicit.get(signal.kind)
        if choice is not None:
            sources = [choice] if choice in drivers and ports[choice].width == 1 else []
        else:
            sources = by_domain[signal.kind, _domain(target, signal, domains)] or by_kind[signal.kind]
        rule = CLOCK_RULE if signal.kind == "clock" else RESET_RULE
        for source in sources:
            if _owner(source) != _owner(target):
                yield _Candidate(source, target, rule, rule, explicit_timing=choice is not None)


def indexed_candidates(drivers, sinks, source_keys, target_keys, rule):
    by_key = defaultdict(list)
    for ref in drivers:
        for key in source_keys(ref):
            by_key[key].append(ref)
    for target in sinks:
        for key in target_keys(target):
            for source in by_key.get(key, ()):
                if _owner(source) != _owner(target):
                    yield _Candidate(source, target, rule, f"Matching signal {key}")


def _protocol_family(protocol):
    return "axi" if protocol in {"axi", "axi4", "axi-lite"} else protocol


def _bus_candidates(
    ports, drivers, sinks, interfaces, *, side_by_ref=None, prefixes=None, recognized_only=False, explicit_timing=False,
):
    members = {member.endpoint: (group, member) for group in interfaces for member in group.members}
    side_by_ref = side_by_ref or {}

    def key(ref):
        if ref in members:
            _, member = members[ref]
            return _protocol_family(member.protocol), member.stem
        if side_by_ref:
            if signal := classify_timing(ports[ref].port_name):
                return ("timing", signal.kind, signal.domain, signal.polarity) if recognized_only else ("timing", signal.kind)
            if recognized_only:
                return None
            name = signal_name(ports[ref].port_name)
            prefix = (prefixes or {}).get(side_by_ref[ref], "")
            if prefix:
                name = name[len(prefix):].lstrip("_")
            return "", explicit_signal_stem(name)
        return None

    keys = {ref: value for ref in ports if (value := key(ref)) is not None}
    if side_by_ref:
        sides = (defaultdict(list), defaultdict(list))
        for ref, value in keys.items():
            sides[side_by_ref[ref]][value].append(ref)
        for signal, left in sides[0].items():
            right = sides[1].get(signal, ())
            for a in left:
                for b in right:
                    if _owner(a) == _owner(b):
                        continue
                    source, target = (b, a) if b in drivers and a in sinks else (a, b)
                    review, hard_block = _bus_problem(source, target, members)
                    if len(left) > 1 or len(right) > 1:
                        review, hard_block = f"Duplicate bundled signal {signal[1]}", True
                    yield _Candidate(
                        source, target, BUS_RULE, f"Matching bundle signal {signal[1]}", review, hard_block,
                        explicit_timing=explicit_timing and signal[0] == "timing",
                    )
        return

    drivers_by_key = defaultdict(list)
    for source in drivers:
        if source in keys:
            drivers_by_key[keys[source]].append(source)
    for target in sinks:
        if target not in keys:
            continue
        signal = keys[target]
        for source in drivers_by_key.get(signal, ()):
            if _owner(source) == _owner(target):
                continue
            review, hard_block = _bus_problem(source, target, members)
            yield _Candidate(source, target, BUS_RULE, f"Matching bundle signal {signal[1]}", review, hard_block)


def _bus_problem(source, target, members):
    if source not in members or target not in members:
        return "", False
    left, driver = members[source]
    right, receiver = members[target]
    if driver.protocol != receiver.protocol and "axi" not in (driver.protocol, receiver.protocol):
        return f"Protocol conflict ({driver.protocol} to {receiver.protocol})", True
    if driver.stem in left.duplicates or receiver.stem in right.duplicates:
        return f"Duplicate interface member {driver.stem}", True
    if driver.role == "unknown" or receiver.role == "unknown":
        return "Interface role is unresolved", False
    if driver.role == receiver.role:
        return f"Interface role conflict ({driver.role} to {receiver.role})", True
    if driver.protocol != receiver.protocol:
        return "AXI subset has an unresolved protocol variant", False
    return "", False


def _decision(project, index, candidate, timing, domains, replace_existing):
    source, target = candidate.source, candidate.target
    driver, receiver = index.ports[source], index.ports[target]
    verdict = project.connection_engine.validate(
        source, target, index=index, replace_existing=replace_existing, ignore_tie_off=replace_existing,
    )
    mappings = allowed_width_mappings(driver, receiver) if verdict.error_code == "WIDTH_MISMATCH" else []
    status, reason, confidence, selectable = "ready", candidate.reason, "high", True
    if verdict.error_code == "ALREADY_CONNECTED":
        status, reason, selectable = "already", verdict.message, False
    elif not verdict.ok and not mappings:
        blocked_reason = (
            f"{candidate.review}: {verdict.message}"
            if verdict.error_code == "DIRECTION_MISMATCH" and candidate.review.startswith("Interface role conflict")
            else verdict.message
        )
        status, reason, confidence, selectable = "blocked", blocked_reason, "low", False
    else:
        concern, hard_block = _timing_problem(
            source, target, timing.get(source), timing.get(target), domains, explicit=candidate.explicit_timing,
        )
        if (source in timing or target in timing) and (driver.width != 1 or receiver.width != 1):
            concern, hard_block = "Clock and reset pins must be one bit wide", True
        if concern or candidate.review:
            selectable = not (hard_block or candidate.hard_block)
            status, reason, confidence = "review", concern or candidate.review, "low"
            if not selectable:
                mappings = []
        elif mappings:
            status, reason, confidence = "width", verdict.message, "medium"
        elif verdict.warnings:
            status, reason, confidence = "review", "; ".join(verdict.warnings), "medium"
    row = {
        "id": _digest((source, target, candidate.rule))[:24], "source": source, "target": target,
        "rule": candidate.rule, "reason": reason, "status": status, "confidence": confidence,
        "checked": status == "ready", "sourceWidth": driver.width, "targetWidth": receiver.width,
        "allowedMappings": [str(mapping) for mapping in mappings],
    }
    return _Decision(row, selectable)


def evaluate_candidates(project, index, candidates, *, domains=None, timing=None, replace_existing=False):
    """Deduplicate the same pair across rules and detect competing drivers per sink."""
    domains = domains or {}
    if timing is None:
        timing = {ref: signal for ref, port in index.ports.items() if (signal := classify_timing(port.port_name))}
    pairs = {}
    for candidate in candidates:
        pair = candidate.source, candidate.target
        before = pairs.get(pair)
        if before is None or candidate.hard_block or candidate.review and not before.review:
            pairs[pair] = candidate
    by_target = defaultdict(list)
    for candidate in pairs.values():
        decision = _decision(project, index, candidate, timing, domains, replace_existing)
        by_target[candidate.target].append(decision)
    for decisions in by_target.values():
        competing = [decision for decision in decisions if decision.selectable or decision.row["status"] == "review"]
        if len(competing) > 1:
            for decision in competing:
                row = decision.row
                reason = "Ambiguous multiple drivers"
                if row["status"] == "review":
                    reason += f". {row['reason']}"
                row.update(status="review", confidence="low", checked=False, reason=reason)
    return sorted((decision for group in by_target.values() for decision in group),
                  key=lambda decision: (decision.row["target"], decision.row["source"]))


def bus_decisions(
    project, index, left, right, *, prefixes=None, replace_existing=False, recognized_only=False,
    custom_templates: Sequence[BusProtocolTemplate] | None = None,
):
    sides = {ref: 0 for ref in left}
    sides.update((ref, 1) for ref in right)
    ports = {ref: port for ref, port in index.ports.items() if ref in sides}
    templates = resolve_bus_templates(project, custom_templates)
    interfaces = recognize_interfaces_with_templates(index.ports, templates)
    drivers = {ref for ref, port in ports.items() if endpoint_drives(ref, port)}
    sinks = {ref for ref, port in ports.items() if endpoint_receives(ref, port)}
    candidates = _bus_candidates(
        ports, drivers, sinks, interfaces, side_by_ref=sides, prefixes=prefixes, recognized_only=recognized_only,
        explicit_timing=not recognized_only,
    )
    return evaluate_candidates(project, index, candidates, replace_existing=replace_existing)


def _group_refs(handle, interfaces, ports, timing):
    logical = handle.removesuffix("::opposite").removesuffix(":out")
    owner, separator, group_name = logical.partition("::bus:")
    if separator and owner in {"TOP_INPUTS", "TOP_OUTPUTS", "TOP_INOUTS"}:
        owner = "TOP"
        logical = f"{owner}::bus:{group_name}"
    for group in interfaces:
        if group.interface_id == logical:
            return {member.endpoint for member in group.members}
    if separator and group_name in {"clock", "reset", "clk_rst"}:
        refs = {
            ref for ref in ports if _owner(ref) == owner and ref in timing
            and timing[ref].kind == ("clock" if group_name == "clk_rst" else group_name)
        }
        if refs:
            return refs
    raise StitchPlanError(f"Unknown stitch group: {handle!r}")


def _build(project, scope, *, include_top=True, target_owners=None, timing_override=None,
           explicit_timing=None, replace_existing=False,
           custom_templates: Sequence[BusProtocolTemplate] | None = None):
    index = ConnectionIndex(project)
    owners = set(scope["owners"])
    ports = {
        ref: port for ref, port in index.ports.items()
        if (not owners or _owner(ref) in owners) and (include_top or _owner(ref) != "TOP")
    }
    timing = {ref: signal for ref, port in ports.items() if (signal := classify_timing(port.port_name))}
    if timing_override:
        timing.update(timing_override(ports))
    mode, domains = scope["mode"], scope["domains"]
    templates = resolve_bus_templates(project, custom_templates)
    interfaces = recognize_interfaces_with_templates(ports, templates) if mode in {"auto", "bus"} else []
    sides = None
    if scope["groups"]:
        left, right = [_group_refs(handle, interfaces, ports, timing) for handle in scope["groups"]]
        if left & right:
            raise StitchPlanError("Choose two distinct logical groups")
        sides = {**dict.fromkeys(left, 0), **dict.fromkeys(right, 1)}
        ports = {ref: port for ref, port in ports.items() if ref in sides}
    drivers = {ref for ref, port in ports.items() if endpoint_drives(ref, port)}
    sinks = {
        ref for ref, port in ports.items() if endpoint_receives(ref, port)
        and (target_owners is None or _owner(ref) in target_owners)
    }
    candidates = []
    if mode in {"auto", "clk-rst"}:
        candidates.extend(_timing_candidates(ports, drivers, sinks, timing, domains, explicit_timing or {}))
    if mode in {"auto", "exact"}:
        def name(ref):
            return (ports[ref].port_name,)

        candidates.extend(indexed_candidates(drivers, sinks, name, name, EXACT_RULE))
    if mode in {"auto", "bus"}:
        candidates.extend(_bus_candidates(ports, drivers, sinks, interfaces, side_by_ref=sides))
    if sides is not None:
        candidates = [candidate for candidate in candidates if sides[candidate.source] != sides[candidate.target]]
    decisions = evaluate_candidates(
        project, index, candidates, domains=domains, timing=timing, replace_existing=replace_existing,
    )
    unmatched = (set(ports) if sides is not None else sinks) - {
        ref for decision in decisions for ref in (decision.row["source"], decision.row["target"])
    } - index.nc - index.incoming.keys() - index.sink_nets.keys() - project.tie_offs.keys() - project.concats.keys()
    return index, decisions, sorted(unmatched)


def plan_stitch(
    project: Project,
    scope: dict,
    *,
    custom_templates: Sequence[BusProtocolTemplate] | None = None,
    naming: NamingConvention | None = None,
) -> dict:
    """Return a deterministic, read-only wiring preview for the requested scope."""
    scope = _scope(project, scope)
    fingerprint = _fingerprint(project)
    index, decisions, unmatched = _build(project, scope, custom_templates=custom_templates)
    rows = [decision.row for decision in decisions]
    effective_naming = resolve_naming_convention(project, naming)
    if effective_naming is not None:
        templates = resolve_bus_templates(project, custom_templates)
        interfaces = recognize_interfaces_with_templates(index.ports, templates)
        for row in rows:
            row["netName"] = suggest_custom_net_name(
                project, effective_naming, row["source"], row["target"], interfaces=interfaces,
            )
    planned = sum(row["checked"] for row in rows)
    return {
        "planId": _plan_id(fingerprint, scope), "fingerprint": fingerprint, "rows": rows,
        "unmatched": unmatched, "planned": planned, "skipped": len(rows) - planned,
        "issues": [
            {"code": "STITCH_REVIEW" if row["status"] == "review" else "STITCH_BLOCKED",
             "severity": "warning" if row["status"] == "review" else "error",
             "message": row["reason"], "expression": f"{row['source']} -> {row['target']}"}
            for row in rows if row["status"] in {"review", "blocked"}
        ],
    }


def apply_stitch(
    project: Project,
    plan: dict,
    selected: list[dict],
    *,
    custom_templates: Sequence[BusProtocolTemplate] | None = None,
    naming: NamingConvention | None = None,
) -> dict:
    """Recompute the plan and commit the selected legal rows as one undoable edit."""
    if not isinstance(selected, list):
        raise StitchPlanError("Stitch selection must be an array")
    if not selected:
        return {"applied": 0}
    if not isinstance(plan, dict):
        raise StitchPlanError("Expected a stitch plan")
    fingerprint = _fingerprint(project)
    if plan.get("fingerprint") != fingerprint:
        raise StitchPlanError("Stitch plan is stale. Request a new preview.", code=-32010)
    scope = _scope(project, _scope_from_id(plan.get("planId")))
    if plan["planId"] != _plan_id(fingerprint, scope):
        raise StitchPlanError("Stitch plan ID does not match the current design and scope", code=-32010)
    index, decisions, _ = _build(project, scope, custom_templates=custom_templates)
    by_id = {decision.row["id"]: decision for decision in decisions}
    targets = set()
    bindings = []
    for choice in selected:
        if not isinstance(choice, dict) or choice.keys() - {"id", "widthMapping", "msb", "lsb", "customPad"}:
            raise StitchPlanError("Invalid stitch row selection")
        row_id = choice.get("id")
        if not isinstance(row_id, str) or row_id not in by_id:
            raise StitchPlanError(f"Unknown stitch row: {row_id!r}")
        decision = by_id[row_id]
        row = decision.row
        target, source = row["target"], row["source"]
        if not decision.selectable or target in targets:
            raise StitchPlanError(f"Conflicting stitch selection for {target}: {row['reason']}", code=-32012)
        targets.add(target)
        mapping = choice.get("widthMapping", WidthMapping.FULL)
        allowed = row["allowedMappings"] or [WidthMapping.FULL]
        if mapping not in allowed:
            raise StitchPlanError(f"Choose a valid width mapping for {source} -> {target}")
        msb, lsb, pad = choice.get("msb"), choice.get("lsb"), choice.get("customPad", "")
        if ((msb is not None and type(msb) is not int) or (lsb is not None and type(lsb) is not int)
                or not isinstance(pad, str)):
            raise StitchPlanError("Width mapping bounds must be integers and padding must be text")
        if (mapping not in {WidthMapping.PART_SELECT, WidthMapping.BIT_SELECT}
                and (msb is not None or lsb is not None)) or (mapping != WidthMapping.EXTEND_CUSTOM and pad):
            raise StitchPlanError("Width mapping options do not match the selected mapping")
        if mapping == WidthMapping.BIT_SELECT and ((msb is None) == (lsb is None)):
            raise StitchPlanError("Bit select requires one index")
        verdict = project.connection_engine.validate(source, target, mapping, msb, lsb, pad, index=index)
        if not verdict.ok:
            raise StitchPlanError(verdict.message, code=-32012)
        bindings.append((source, target, mapping, msb, lsb, pad))

    effective_naming = resolve_naming_convention(project, naming)
    interfaces = (
        recognize_interfaces_with_templates(index.ports, resolve_bus_templates(project, custom_templates))
        if effective_naming is not None else None
    )
    with project.transaction("Apply stitch plan"):
        for binding in bindings:
            before_nets = set(project.nets)
            conn = project.connection_engine.connect(*binding, index=index)
            apply_custom_net_name(project, conn, before_nets, effective_naming, interfaces=interfaces)
    return {"applied": len(bindings)}
