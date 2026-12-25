"""Exchange project wiring as CSV, JSON or a flat, dependency-free YAML table."""

import csv
import json
import os
import re
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile

from .models import PortDirection, WidthMapping, make_top_ref, parse_endpoint_ref
from .project import Project


COLUMNS = (
    "kind", "source", "destination", "net_name", "width_mapping", "mapping_msb", "mapping_lsb",
    "mapping_custom", "tie_off", "top_direction", "top_width", "top_data_type", "top_signed", "description",
)
_SECTIONS = {"top_ports": "TOP_PORT", "tie_offs": "TIE_OFF", "connections": "CONNECTION"}
_ROW_ORDER = {kind: index for index, kind in enumerate(_SECTIONS.values())}
_COUNT_FIELDS = {
    "TOP_PORT": "added_top_ports", "TIE_OFF": "added_tie_offs", "CONNECTION": "added_connections",
}


@dataclass
class TableImportReport:
    added_top_ports: int = 0
    added_connections: int = 0
    added_tie_offs: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    applied: bool = False

    def summary(self) -> str:
        return (
            f"Additions include {self.added_top_ports} top port(s), {self.added_connections} connection(s), "
            f"and {self.added_tie_offs} tie-off(s). {self.skipped} skipped, {len(self.errors)} error(s)."
        )


def _format(path, fmt):
    value = (fmt or path.suffix).lower().lstrip(".")
    if value == "yml":
        value = "yaml"
    if value not in ("csv", "json", "yaml"):
        raise ValueError(f"Unsupported connection table format: {value!r}")
    return value


def _ordered_connections(project):
    by_net = {}
    for conn in project.connections.values():
        by_net.setdefault(conn.net_id, []).append(conn)
    for net_id, pending in by_net.items():
        net = project.nets[net_id]
        top_ref = make_top_ref(net.net_name)
        members = {top_ref} if net.net_name in project.top_ports else set()
        # Start with the edge that permits a top-port net alias. For inouts,
        # grow from that initial edge so naming sees one connected net.
        while pending:
            edge = next((conn for conn in pending if members.intersection((conn.source, conn.destination))),
                        pending[0])
            pending.remove(edge)
            members.update((edge.source, edge.destination))
            yield edge, net


def _export_rows(project):
    for port in project.top_ports.values():
        yield dict(kind="TOP_PORT", destination=make_top_ref(port.port_name), top_direction=port.direction,
                   top_width=port.width, top_data_type=port.data_type, top_signed=port.signed,
                   description=port.description)
    for destination, expr in project.tie_offs.items():
        yield dict(kind="TIE_OFF", destination=destination, tie_off=expr)
    for conn, net in _ordered_connections(project):
        yield dict(kind="CONNECTION", source=conn.source, destination=conn.destination, net_name=net.net_name,
                   width_mapping=conn.width_mapping, mapping_msb=conn.mapping_msb,
                   mapping_lsb=conn.mapping_lsb, mapping_custom=conn.mapping_custom)


def _write_yaml(stream, rows):
    if not rows:
        stream.write("[]\n")
    for row in rows:
        for index, (key, value) in enumerate(row.items()):
            lead = "- " if index == 0 else "  "
            stream.write(f"{lead}{key}: {json.dumps(value, ensure_ascii=False)}\n")


def export_connection_table(project: Project, path: str | Path, *, fmt: str | None = None) -> Path:
    """Write the complete table to a temporary sibling before replacing the target."""
    target = Path(path)
    file_format = _format(target, fmt)
    rows = list(_export_rows(project))
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=target.parent,
                                prefix=f".{target.name}.", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            if file_format == "csv":
                writer = csv.DictWriter(stream, fieldnames=COLUMNS)
                writer.writeheader()
                writer.writerows(rows)
            elif file_format == "json":
                json.dump(rows, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            else:
                _write_yaml(stream, rows)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return target


_YAML_KEY = re.compile(r"([a-zA-Z_][a-zA-Z_0-9]*):(?:\s+|$)(.*)")
_YAML_SCALAR = re.compile(r'''("(?:[^"\\]|\\.)*"|'(?:[^']|'')*')(?:\s+#.*)?$''')


def _yaml_field(line):
    parts = _YAML_KEY.fullmatch(line)
    if not parts:
        raise ValueError("Expected a field in the form key: value")
    key, value = parts.groups()
    if value.startswith(("'", '"')):
        quoted = _YAML_SCALAR.fullmatch(value)
        if not quoted:
            raise ValueError("Invalid quoted scalar")
        token = quoted[1]
        return key, json.loads(token) if token.startswith('"') else token[1:-1].replace("''", "'")
    plain = re.split(r"(?:^|\s+)#", value, maxsplit=1)[0].rstrip()
    if plain.startswith(("[", "{", "|", ">", "&", "*", "!")) and plain != "[]":
        raise ValueError("Expected a flat YAML scalar")
    return key, None if plain.lower() in ("", "null", "~") else plain


def _read_yaml(text):
    """Read flat rows or grouped sequences, with quoted and plain scalars."""
    if text.lstrip().startswith(("[", "{")):
        return json.loads(text)
    rows = []
    sections = {}
    section = None
    layout = None
    row = None
    item_indent = field_indent = None
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith("#") or line in ("---", "..."):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        try:
            if line == "-" or line.startswith("- "):
                if layout == "grouped" and section is None:
                    raise ValueError("Expected a section before its rows")
                if item_indent is not None and indent != item_indent:
                    raise ValueError("Inconsistent sequence indentation")
                layout = layout or "flat"
                item_indent = indent
                field_indent = None
                row = {}
                rows.append(row)
                line = line[1:].strip()
                if not line:
                    continue
            elif indent == 0:
                key, value = _yaml_field(line)
                if layout == "flat" or key not in _SECTIONS or key in sections or value not in (None, "[]"):
                    raise ValueError("Expected a top_ports, connections or tie_offs sequence")
                layout = "grouped"
                rows = []
                sections[key] = rows
                section = key if value is None else None
                row = None
                item_indent = None
                continue
            elif row is None or indent <= item_indent or (field_indent is not None and indent != field_indent):
                raise ValueError("Unexpected field indentation")
            else:
                field_indent = indent
            key, value = _yaml_field(line)
            if key in row:
                raise ValueError(f"Duplicate field {key!r}")
            row[key] = value
        except ValueError as error:
            raise ValueError(f"YAML line {number}: {error}") from error
    return sections if layout == "grouped" else rows


def _section_rows(document):
    if isinstance(document, list):
        return document
    if not isinstance(document, dict) or not document.keys() <= _SECTIONS.keys():
        raise ValueError("Expected a list of rows or a mapping of top_ports, connections and tie_offs")
    rows = []
    for section, items in document.items():
        if items is None:
            continue
        if not isinstance(items, list):
            raise ValueError(f"{section} must be a list of rows")
        for item in items:
            rows.append({"kind": _SECTIONS[section], **item} if isinstance(item, dict) else item)
    return rows


def _read_rows(path, fmt):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if fmt == "csv":
            reader = csv.DictReader(stream, strict=True)
            if not reader.fieldnames or "kind" not in reader.fieldnames:
                raise ValueError("CSV header must include kind")
            if len(set(reader.fieldnames)) != len(reader.fieldnames):
                raise ValueError("CSV header contains duplicate columns")
            return list(reader)
        if fmt == "json":
            return _section_rows(json.load(stream))
        return _section_rows(_read_yaml(stream.read()))


def _value(row, *keys, default=None):
    for key in keys:
        value = row.get(key)
        if value is not None and value != "":
            return value
    return default


def _text(row, *keys, default=""):
    value = _value(row, *keys, default=default)
    if not isinstance(value, str):
        raise ValueError(f"{keys[0]} must be text")
    return value


def _integer(row, *keys, default=None):
    value = _value(row, *keys, default=default)
    if value is None or type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value.strip()):
        return int(value)
    raise ValueError(f"{keys[0]} must be an integer")


def _signed(row):
    value = _value(row, "top_signed", "signed", default=False)
    if str(value).strip().lower() in ("true", "yes", "1"):
        return True
    if str(value).strip().lower() in ("false", "no", "0"):
        return False
    raise ValueError("top_signed must be a boolean")


def _top_port(project, row):
    name = _text(row, "destination", "port_name", "name", "source").strip()
    if name.startswith("TOP:"):
        _, _, name = parse_endpoint_ref(name)
    direction = PortDirection(_text(row, "top_direction", "direction").strip().upper())
    width = _integer(row, "top_width", "width", default=1)
    if width < 1:
        raise ValueError("top_width must be positive")
    values = dict(direction=direction, width=width, data_type=_text(row, "top_data_type", "data_type", default="logic"),
                  signed=_signed(row), description=_text(row, "description"))
    if port := project.top_ports.get(name):
        if any(getattr(port, key) != value for key, value in values.items()):
            raise ValueError(f"TOP:{name} already exists with different attributes")
        return False
    project.add_top_port(name, **values)
    return True


def _tie_off(project, row, destination, replace_existing):
    expr = _text(row, "tie_off", "expression", "expr")
    if not expr.strip():
        raise ValueError("Tie-off expression cannot be empty")
    existing = project.tie_offs.get(destination)
    if existing is not None and existing != expr and not replace_existing:
        raise ValueError(f"{destination} already has a tie-off")
    engine = project.connection_engine
    if replace_existing:
        for conn in list(project.connections.values()):
            if conn.destination == destination:
                engine.disconnect(conn.conn_id)
    engine.set_tie_off(destination, expr)
    return existing != expr


def _connection(project, row, destination, replace_existing):
    engine = project.connection_engine
    source = _text(row, "source").strip()
    net_name = _text(row, "net_name").strip()
    mapping = WidthMapping(_text(row, "width_mapping", default="FULL").strip().upper())
    msb, lsb = _integer(row, "mapping_msb"), _integer(row, "mapping_lsb")
    custom = _text(row, "mapping_custom")
    if replace_existing and destination in project.tie_offs:
        engine.clear_tie_off(destination)

    existing = next((conn for conn in project.connections.values()
                     if (conn.source, conn.destination) == (source, destination)), None)
    if existing is not None:
        verdict = engine.validate(source, destination, mapping, msb, lsb, custom, check_existing=False)
        if not verdict.ok:
            raise ValueError(verdict.message)
        net = project.nets[existing.net_id]
        same_mapping = (mapping, msb, lsb, verdict.normalized_custom_pad) == (
            existing.width_mapping, existing.mapping_msb, existing.mapping_lsb, existing.mapping_custom,
        )
        same_name = not net_name or net.net_name == net_name
        if same_mapping and same_name:
            return False
        if not replace_existing:
            raise ValueError(f"{source} already connects to {destination} with different settings")
        if not same_mapping:
            engine.update_connection_mapping(existing.conn_id, mapping, msb, lsb, custom)
        if not same_name:
            engine.rename_net(existing.net_id, net_name)
        return True

    conn = engine.connect(source, destination, mapping, msb, lsb, custom, replace_existing=replace_existing)
    if net_name and project.nets[conn.net_id].net_name != net_name:
        engine.rename_net(conn.net_id, net_name)
    return True


def _apply_row(project, row, kind, destination, replace_existing):
    if kind == "TOP_PORT":
        return _top_port(project, row)
    if kind == "TIE_OFF":
        return _tie_off(project, row, destination, replace_existing)
    return _connection(project, row, destination, replace_existing)


def import_connection_table(
    project: Project, path: str | Path, *, fmt: str | None = None, dry_run: bool = False,
    replace_existing: bool = False,
) -> TableImportReport:
    """Check each row in isolation, then replay accepted changes as one undoable edit."""
    report = TableImportReport()
    path = Path(path)
    try:
        rows = _read_rows(path, _format(path, fmt))
    except (OSError, ValueError, csv.Error) as error:
        report.errors.append(str(error))
        return report

    def reject(number, error):
        report.skipped += 1
        report.errors.append(f"Row {number}: {error}")

    ordered = []
    for number, row in enumerate(rows, 1):
        try:
            if not isinstance(row, dict) or None in row:
                raise ValueError("Expected a row with named fields")
            kind = _text(row, "kind").strip().upper()
            if kind not in _ROW_ORDER:
                raise ValueError(f"Unknown row kind {kind!r}")
            target = _text(row, "destination", "endpoint", "port", "target").strip()
            ordered.append((_ROW_ORDER[kind], number, row, kind, target))
        except ValueError as error:
            reject(number, error)

    staged = Project()
    staged.instances = project.instances
    staged.top_ports, staged.nets, staged.connections, staged.tie_offs = deepcopy(
        (project.top_ports, project.nets, project.connections, project.tie_offs)
    )
    accepted = []
    claimed = set()
    named_connections = {}
    for _, number, row, kind, target in sorted(ordered):
        named_edge = None
        try:
            with staged.transaction("Validate connection table row"):
                port = staged.get_endpoint(target) if kind != "TOP_PORT" else None
                claim = port is not None and port.direction != PortDirection.INOUT
                allow_replace = replace_existing and (not claim or target not in claimed)
                changed = _apply_row(staged, row, kind, target, allow_replace)
                if kind == "CONNECTION":
                    source = _text(row, "source").strip()
                    name = _text(row, "net_name").strip()
                    for conn in staged.connections.values():
                        previous = named_connections.get(conn.conn_id)
                        if previous and staged.nets[conn.net_id].net_name != previous:
                            raise ValueError(f"Conflicting net name for {conn.source} → {conn.destination}")
                        if name and (conn.source, conn.destination) == (source, target):
                            named_edge = (conn.conn_id, name)
        except ValueError as error:
            reject(number, error)
            continue
        if named_edge is not None:
            conn_id, name = named_edge
            named_connections[conn_id] = name
        if claim:
            claimed.add(target)
        if changed:
            accepted.append((row, kind, target, allow_replace))
            count = _COUNT_FIELDS[kind]
            setattr(report, count, getattr(report, count) + 1)
        else:
            report.skipped += 1

    if accepted and not dry_run:
        with project.transaction("Import connection table"):
            for row, kind, target, allow_replace in accepted:
                _apply_row(project, row, kind, target, allow_replace)
        report.applied = True
    return report
