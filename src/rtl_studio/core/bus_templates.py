"""Custom bus protocol templates and team RTL naming/header conventions."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from itertools import count
import re
from string import Formatter
from typing import Literal

from .models import PortDirection, parse_endpoint_ref
from .naming import (
    InterfaceGroup,
    InterfaceMember,
    endpoint_drives,
    recognize_interfaces,
    sanitize_identifier,
    signal_name,
)

VALID_DIRECTIONS = frozenset({"out", "in", "inout"})
NET_TEMPLATE_FIELDS = frozenset({"src_inst", "src_port", "dst_inst", "dst_port", "bus", "role", "top"})
HEADER_TEMPLATE_FIELDS = frozenset({"top_name", "hdl_lang", "tool_version", "author", "company", "date"})
_HEX_COLOR_RE = re.compile(r"^#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$")
_PREFIX_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class _SafeFormatDict(dict):
    def __missing__(self, key: str) -> str:
        return ""


def _validate_template_fields(template: str, allowed: frozenset[str], label: str) -> list[str]:
    errors: list[str] = []
    try:
        parsed = list(Formatter().parse(template))
    except ValueError as exc:
        return [f"{label} is not a valid format string: {exc}"]
    for _, field_name, _, _ in parsed:
        if field_name is None:
            continue
        root = field_name.split(".", 1)[0].split("[", 1)[0]
        if not root:
            errors.append(f"{label} contains an empty placeholder '{{}}'")
        elif root not in allowed:
            allowed_list = ", ".join(sorted(allowed))
            errors.append(f"{label} uses unknown placeholder '{{{root}}}' (allowed: {allowed_list})")
    return errors


@dataclass
class BusMemberTemplate:
    role: str
    aliases: list[str] = field(default_factory=list)
    direction_from_master: Literal["out", "in", "inout"] = "out"
    required: bool = False
    width_hint: int | None = None

    def to_dict(self) -> dict:
        return {
            "role": self.role,
            "aliases": list(self.aliases),
            "direction_from_master": self.direction_from_master,
            "required": bool(self.required),
            "width_hint": self.width_hint,
        }

    @classmethod
    def from_dict(cls, data: Mapping) -> BusMemberTemplate:
        return cls(
            role=str(data.get("role", "")),
            aliases=[str(item) for item in data.get("aliases", [])],
            direction_from_master=data.get("direction_from_master", "out"),
            required=bool(data.get("required", False)),
            width_hint=data.get("width_hint"),
        )

    def validate(self, *, context: str = "") -> list[str]:
        prefix = f"{context}: " if context else ""
        errors: list[str] = []
        if not isinstance(self.role, str) or not self.role.strip():
            errors.append(f"{prefix}member role must be a non-empty string")
        if self.direction_from_master not in VALID_DIRECTIONS:
            errors.append(
                f"{prefix}member '{self.role}' has invalid direction_from_master "
                f"{self.direction_from_master!r} (expected 'out', 'in', or 'inout')"
            )
        if self.width_hint is not None:
            if isinstance(self.width_hint, bool) or not isinstance(self.width_hint, int) or self.width_hint <= 0:
                errors.append(f"{prefix}member '{self.role}' width_hint must be a positive integer or None")
        if not isinstance(self.aliases, list) or any(not isinstance(a, str) or not a.strip() for a in self.aliases):
            errors.append(f"{prefix}member '{self.role}' aliases must be non-empty strings")
        return errors


@dataclass
class BusProtocolTemplate:
    name: str
    display_name: str = ""
    signal_class: str = "bus_data"
    color_hex: str | None = None
    master_prefixes: list[str] = field(default_factory=list)
    slave_prefixes: list[str] = field(default_factory=list)
    members: list[BusMemberTemplate] = field(default_factory=list)
    min_match_members: int = 2

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "display_name": self.display_name,
            "signal_class": self.signal_class,
            "color_hex": self.color_hex,
            "master_prefixes": list(self.master_prefixes),
            "slave_prefixes": list(self.slave_prefixes),
            "members": [member.to_dict() for member in self.members],
            "min_match_members": self.min_match_members,
        }

    @classmethod
    def from_dict(cls, data: Mapping) -> BusProtocolTemplate:
        raw_members = data.get("members", [])
        members = [
            item if isinstance(item, BusMemberTemplate) else BusMemberTemplate.from_dict(item)
            for item in raw_members
        ]
        return cls(
            name=str(data.get("name", "")),
            display_name=str(data.get("display_name", "")),
            signal_class=str(data.get("signal_class", "bus_data")),
            color_hex=data.get("color_hex"),
            master_prefixes=[str(item) for item in data.get("master_prefixes", [])],
            slave_prefixes=[str(item) for item in data.get("slave_prefixes", [])],
            members=members,
            min_match_members=int(data.get("min_match_members", 2)),
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        label = f"bus template '{self.name or '<unnamed>'}'"
        if not isinstance(self.name, str) or not self.name.strip():
            errors.append("bus template name must be a non-empty string")
        if self.color_hex is not None and (not isinstance(self.color_hex, str) or not _HEX_COLOR_RE.fullmatch(self.color_hex)):
            errors.append(f"{label}: invalid color_hex {self.color_hex!r} (expected #RGB or #RRGGBB)")
        if isinstance(self.min_match_members, bool) or not isinstance(self.min_match_members, int) or self.min_match_members < 1:
            errors.append(f"{label}: min_match_members must be a positive integer")
        if not self.members:
            errors.append(f"{label}: must define at least one member")
        elif isinstance(self.min_match_members, int) and not isinstance(self.min_match_members, bool):
            if self.min_match_members > len(self.members):
                errors.append(
                    f"{label}: min_match_members ({self.min_match_members}) exceeds member count ({len(self.members)})"
                )

        seen_roles: set[str] = set()
        seen_tokens: dict[str, str] = {}
        for idx, member in enumerate(self.members):
            errors.extend(member.validate(context=f"{label} member[{idx}]"))
            role_key = member.role.strip().lower()
            if role_key:
                if role_key in seen_roles:
                    errors.append(f"{label}: duplicate member role '{member.role}'")
                seen_roles.add(role_key)
                for token in [role_key, *(a.strip().lower() for a in member.aliases if isinstance(a, str) and a.strip())]:
                    prev = seen_tokens.get(token)
                    if prev is not None and prev != role_key:
                        errors.append(f"{label}: token '{token}' is shared by roles '{prev}' and '{role_key}'")
                    else:
                        seen_tokens[token] = role_key
        return errors


@dataclass
class NamingConvention:
    net_template: str = "{src_inst}_{src_port}"
    header_template: str = ""
    author: str = ""
    company: str = ""
    indent_spaces: int = 2
    port_align: bool = True
    signal_prefix: str = ""

    def to_dict(self) -> dict:
        return {
            "net_template": self.net_template,
            "header_template": self.header_template,
            "author": self.author,
            "company": self.company,
            "indent_spaces": self.indent_spaces,
            "port_align": bool(self.port_align),
            "signal_prefix": self.signal_prefix,
        }

    @classmethod
    def from_dict(cls, data: Mapping) -> NamingConvention:
        return cls(
            net_template=str(data.get("net_template", "{src_inst}_{src_port}")),
            header_template=str(data.get("header_template", "")),
            author=str(data.get("author", "")),
            company=str(data.get("company", "")),
            indent_spaces=int(data.get("indent_spaces", 2)),
            port_align=bool(data.get("port_align", True)),
            signal_prefix=str(data.get("signal_prefix", "")),
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not isinstance(self.net_template, str) or not self.net_template.strip():
            errors.append("naming.net_template must be a non-empty string")
        else:
            errors.extend(_validate_template_fields(self.net_template, NET_TEMPLATE_FIELDS, "naming.net_template"))
        if not isinstance(self.header_template, str):
            errors.append("naming.header_template must be a string")
        elif self.header_template:
            errors.extend(
                _validate_template_fields(self.header_template, HEADER_TEMPLATE_FIELDS, "naming.header_template")
            )
        if isinstance(self.indent_spaces, bool) or not isinstance(self.indent_spaces, int) or not (1 <= self.indent_spaces <= 16):
            errors.append("naming.indent_spaces must be an integer between 1 and 16")
        if not isinstance(self.signal_prefix, str):
            errors.append("naming.signal_prefix must be a string")
        elif self.signal_prefix and not _PREFIX_IDENT_RE.fullmatch(self.signal_prefix):
            errors.append(f"naming.signal_prefix {self.signal_prefix!r} is not a valid Verilog identifier prefix")
        return errors


@dataclass
class TeamConventions:
    bus_templates: list[BusProtocolTemplate] = field(default_factory=list)
    naming: NamingConvention = field(default_factory=NamingConvention)

    def to_dict(self) -> dict:
        return {
            "bus_templates": [tpl.to_dict() for tpl in self.bus_templates],
            "naming": self.naming.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping) -> TeamConventions:
        raw_templates = data.get("bus_templates", [])
        templates = [
            item if isinstance(item, BusProtocolTemplate) else BusProtocolTemplate.from_dict(item)
            for item in raw_templates
        ]
        raw_naming = data.get("naming")
        if isinstance(raw_naming, NamingConvention):
            naming = raw_naming
        elif isinstance(raw_naming, Mapping):
            naming = NamingConvention.from_dict(raw_naming)
        else:
            naming = NamingConvention()
        return cls(bus_templates=templates, naming=naming)

    def validate(self) -> list[str]:
        errors: list[str] = []
        seen_names: set[str] = set()
        for tpl in self.bus_templates:
            key = tpl.name.strip().lower()
            if key:
                if key in seen_names:
                    errors.append(f"duplicate bus template name '{tpl.name}'")
                seen_names.add(key)
            errors.extend(tpl.validate())
        errors.extend(self.naming.validate())
        return errors


def _prefix_matches(prefix_group: str, label: str, raw_prefixes: Sequence[str]) -> int:
    """Return longest matched normalized prefix length, or 0 if no prefix matches."""
    best = 0
    for raw in raw_prefixes:
        norm = raw.strip().lower().rstrip("_")
        if not norm:
            continue
        if prefix_group and re.search(rf"(?:^|_){re.escape(norm)}(?:\d+)?(?:_|$)", prefix_group):
            best = max(best, len(norm))
        elif label == norm or label.startswith(f"{norm}_"):
            best = max(best, len(norm))
    return best


def _infer_side(prefix_group: str, label: str, template: BusProtocolTemplate) -> str:
    m_len = _prefix_matches(prefix_group, label, template.master_prefixes)
    s_len = _prefix_matches(prefix_group, label, template.slave_prefixes)
    if m_len > s_len:
        return "master"
    if s_len > m_len:
        return "slave"
    return "neutral"


def _match_port_against_template(
    port_name: str, template: BusProtocolTemplate,
) -> tuple[str, BusMemberTemplate, str, tuple[int, int, int]] | None:
    """Match a single port against one template.

    Returns (prefix_group, member, inferred_side, score_tuple) or None.
    """
    stripped = signal_name(port_name)
    raw_lower = port_name.lower()
    labels = [stripped] if stripped == raw_lower else [stripped, raw_lower]

    best: tuple[str, BusMemberTemplate, str, tuple[int, int, int]] | None = None
    for label_idx, label in enumerate(labels):
        offsets = (0, *(match.end() for match in re.finditer("_", label)))
        for member in template.members:
            role_lower = member.role.strip().lower()
            if not role_lower:
                continue
            tokens = [(role_lower, 1)]
            for alias in member.aliases:
                alias_lower = alias.strip().lower()
                if alias_lower and alias_lower != role_lower:
                    tokens.append((alias_lower, 0))
            for token, is_direct in tokens:
                for offset in offsets:
                    if label[offset:] != token:
                        continue
                    prefix_group = label[:offset].rstrip("_")
                    inferred_side = _infer_side(prefix_group, label, template)
                    side_score = 1 if inferred_side != "neutral" else 0
                    # Prefer direct role & longer token match for consistent prefix grouping across
                    # all members of a bus, then explicit side match, then normalized label.
                    score = (len(token), is_direct, side_score * 2 + (1 if label_idx == 0 else 0))
                    if best is None or score > best[3]:
                        best = (prefix_group, member, inferred_side, score)
    return best


def match_port_to_template(
    port_name: str, templates: Sequence[BusProtocolTemplate],
) -> tuple[BusProtocolTemplate, str, str, str] | None:
    """Match a port name against custom templates.

    Returns (template, prefix_group, role, inferred_side) where inferred_side is
    'master', 'slave', or 'neutral', or None if no template matches.
    """
    best_result: tuple[BusProtocolTemplate, str, str, str] | None = None
    best_key: tuple[int, int, int, int] | None = None
    for idx, template in enumerate(templates):
        matched = _match_port_against_template(port_name, template)
        if matched is None:
            continue
        prefix_group, member, inferred_side, (token_len, is_direct, _) = matched
        side_score = 1 if inferred_side != "neutral" else 0
        key = (side_score, token_len, is_direct, -idx)
        if best_key is None or key > best_key:
            best_key = key
            best_result = (template, prefix_group, member.role, inferred_side)
    return best_result


def render_header(naming: NamingConvention, context: Mapping[str, str] | None = None) -> str:
    """Render naming.header_template and ensure every line is a safe Verilog // comment."""
    if not naming.header_template or not naming.header_template.strip():
        return ""
    ctx = dict(context or {})
    values = _SafeFormatDict({
        "top_name": str(ctx.get("top_name", "")),
        "hdl_lang": str(ctx.get("hdl_lang", "")),
        "tool_version": str(ctx.get("tool_version", "")),
        "author": str(ctx.get("author") or naming.author),
        "company": str(ctx.get("company") or naming.company),
        "date": str(ctx.get("date") or datetime.now().strftime("%Y-%m-%d")),
    })
    for key, value in ctx.items():
        if key not in values:
            values[key] = str(value)
    try:
        rendered = naming.header_template.format_map(values)
    except (ValueError, KeyError):
        rendered = naming.header_template
    lines: list[str] = []
    for line in rendered.splitlines():
        stripped = line.lstrip()
        if not stripped:
            lines.append("//")
        elif stripped.startswith("//"):
            lines.append(line.rstrip())
        else:
            lines.append(f"// {line.rstrip()}")
    return "\n".join(lines)


def format_net_name(
    naming: NamingConvention,
    *,
    src_inst: str = "",
    src_port: str = "",
    dst_inst: str = "",
    dst_port: str = "",
    bus: str = "",
    role: str = "",
    top: str = "",
) -> str:
    """Format a net name according to naming.net_template and sanitize as a Verilog identifier."""
    template = naming.net_template.strip() if naming.net_template and naming.net_template.strip() else "{src_inst}_{src_port}"
    values = _SafeFormatDict({
        "src_inst": src_inst,
        "src_port": src_port,
        "dst_inst": dst_inst,
        "dst_port": dst_port,
        "bus": bus,
        "role": role,
        "top": top,
    })
    try:
        raw = template.format_map(values)
    except (ValueError, KeyError):
        raw = f"{src_inst}_{src_port}"
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", raw)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_") or "sig"
    prefix = naming.signal_prefix or ""
    if prefix and not cleaned.startswith(prefix):
        cleaned = f"{prefix}{cleaned}"
    return sanitize_identifier(cleaned)


def resolve_bus_templates(
    project,
    custom_templates: Sequence[BusProtocolTemplate] | None = None,
) -> list[BusProtocolTemplate]:
    """Resolve explicit custom templates or fall back to templates attached on project."""
    if custom_templates is not None:
        return list(custom_templates)
    attached = getattr(project, "bus_templates", None)
    if attached:
        return list(attached)
    conventions = getattr(project, "team_conventions", None)
    if conventions is not None and getattr(conventions, "bus_templates", None):
        return list(conventions.bus_templates)
    return []


def resolve_naming_convention(
    project,
    naming: NamingConvention | None = None,
) -> NamingConvention | None:
    """Resolve explicit NamingConvention or fall back to one attached on project."""
    if naming is not None:
        return naming
    attached = getattr(project, "naming_convention", None)
    if attached is not None:
        return attached
    conventions = getattr(project, "team_conventions", None)
    if conventions is not None and getattr(conventions, "naming", None) is not None:
        return conventions.naming
    return None


def recognize_interfaces_with_templates(
    ports: Mapping,
    custom_templates: Sequence[BusProtocolTemplate] | None = None,
) -> list[InterfaceGroup]:
    """Recognize custom template interfaces first, then built-in interfaces on remaining ports."""
    if not custom_templates:
        return recognize_interfaces(ports)

    groups: list[InterfaceGroup] = []
    claimed: set[str] = set()

    for template in custom_templates:
        if not template.name or not template.members:
            continue
        candidates: dict[tuple[str, str], list[tuple[str, BusMemberTemplate, str]]] = defaultdict(list)
        for ref, port in ports.items():
            if ref in claimed:
                continue
            _, owner, name = parse_endpoint_ref(ref)
            matched = _match_port_against_template(name, template)
            if matched is None:
                continue
            prefix_group, member, inferred_side, _ = matched
            candidates[(owner, prefix_group)].append((ref, member, inferred_side))

        required = {member.role for member in template.members if member.required}
        min_members = max(1, template.min_match_members)

        for (owner, prefix_group), items in sorted(candidates.items()):
            items = [(ref, member, side) for ref, member, side in items if ref not in claimed]
            counts = Counter(member.role for _, member, _ in items)
            if len(counts) < min_members:
                continue

            direction_votes: set[str] = set()
            direction_conflict = False
            for ref, member, _ in items:
                port = ports[ref]
                if member.direction_from_master == "inout":
                    if port.direction != PortDirection.INOUT:
                        direction_conflict = True
                else:
                    if port.direction == PortDirection.INOUT:
                        direction_conflict = True
                    else:
                        drives = endpoint_drives(ref, port)
                        master_drives = member.direction_from_master == "out"
                        direction_votes.add("master" if drives == master_drives else "slave")

            prefix_sides = {side for _, _, side in items if side in ("master", "slave")}
            if direction_conflict:
                role = "unknown"
            elif owner == "TOP":
                if direction_votes == {"master"}:
                    role = "master"
                elif direction_votes == {"slave"}:
                    role = "slave"
                elif not direction_votes and len(prefix_sides) == 1:
                    role = next(iter(prefix_sides))
                else:
                    role = "unknown"
            else:
                votes = direction_votes | prefix_sides
                if votes == {"master"}:
                    role = "master"
                elif votes == {"slave"}:
                    role = "slave"
                else:
                    role = "unknown"

            prefix_clean = prefix_group.rstrip("_")
            group_prefix = f"{prefix_clean}_" if prefix_clean else ""
            interface_id = f"{owner}::bus:{template.name}" + (f":{prefix_clean}" if prefix_clean else "")
            signals = sorted((ref, member.role) for ref, member, _ in items)
            groups.append(InterfaceGroup(
                interface_id,
                owner,
                template.name,
                role,
                group_prefix,
                tuple(
                    InterfaceMember(interface_id, owner, template.name, role, group_prefix, stem, ref)
                    for ref, stem in signals
                ),
                tuple(sorted(required - counts.keys())),
                tuple(sorted(stem for stem, count in counts.items() if count > 1)),
            ))
            claimed.update(ref for ref, _ in signals)

    remaining = {ref: port for ref, port in ports.items() if ref not in claimed}
    if remaining:
        groups.extend(recognize_interfaces(remaining))
    return sorted(groups, key=lambda group: group.interface_id)


def suggest_custom_net_name(
    project,
    naming: NamingConvention,
    source: str,
    target: str,
    *,
    interfaces: Sequence[InterfaceGroup] | None = None,
) -> str:
    """Compute a formatted net name for a connection using team NamingConvention."""
    _, src_inst, src_port = parse_endpoint_ref(source)
    _, dst_inst, dst_port = parse_endpoint_ref(target)
    bus = ""
    role = src_port
    if interfaces:
        members = {member.endpoint: member for group in interfaces for member in group.members}
        member = members.get(source) or members.get(target)
        if member is not None:
            bus = member.protocol
            role = member.stem
    return format_net_name(
        naming,
        src_inst=src_inst,
        src_port=src_port,
        dst_inst=dst_inst,
        dst_port=dst_port,
        bus=bus,
        role=role,
        top=project.settings.top_module_name,
    )


def _unique_net_name(project, candidate: str, *, ignore_net_id: str | None = None) -> str:
    if project._scope_name_available(candidate, ignore_net_id=ignore_net_id):
        return candidate
    for number in count(2):
        numbered = f"{candidate}_{number}"
        if project._scope_name_available(numbered, ignore_net_id=ignore_net_id):
            return numbered


def apply_custom_net_name(
    project,
    conn,
    before_net_ids: set[str],
    naming: NamingConvention | None,
    *,
    interfaces: Sequence[InterfaceGroup] | None = None,
) -> None:
    """Rename a newly created internal net according to team NamingConvention."""
    if naming is None or conn.net_id in before_net_ids:
        return
    src_top, _, _ = parse_endpoint_ref(conn.source)
    dst_top, _, _ = parse_endpoint_ref(conn.destination)
    if src_top or dst_top:
        return
    net = project.nets.get(conn.net_id)
    if net is None:
        return
    candidate = suggest_custom_net_name(project, naming, conn.source, conn.destination, interfaces=interfaces)
    net.net_name = _unique_net_name(project, candidate, ignore_net_id=net.net_id)
