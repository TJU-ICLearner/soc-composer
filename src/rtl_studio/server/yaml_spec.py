"""Read and edit the line-addressable YAML dialect used by RTL Stitch."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from dataclasses import dataclass, field
from itertools import chain, count
from pathlib import Path

from pyslang import ast, syntax

from rtl_studio.checker.drc import DrcChecker, DrcReport
from rtl_studio.core.bus_templates import (
    BusMemberTemplate, BusProtocolTemplate, NamingConvention, TeamConventions,
)
from rtl_studio.core.connection_engine import ConnectionValidationError
from rtl_studio.core.models import (
    ConcatBinding, Connection, ConnectionStatus, IpPackage, NetType, PortDirection, ProjectSettings, Waiver, WidthMapping,
    make_inst_ref, make_top_ref, parse_endpoint_ref,
)
from rtl_studio.core.naming import (
    VERILOG_KEYWORDS, is_scope_name_available, is_valid_identifier, sanitize_identifier,
    suggest_inout_net_name, suggest_net_name,
)
from rtl_studio.core.project import Project
from rtl_studio.core.smart_wiring import (
    CLOCK_PATTERNS, RESET_PATTERNS, apply_wiring_plan, detect_bus_groups, plan_bus_bundle_match,
)
from rtl_studio.core.sv_interface import connect_interface
from rtl_studio.generator.wrapper_gen import (
    GenerationOptions, WrapperGenerator, _WrapperLayout, normalize_output_path,
)
from rtl_studio.parser.dependency import RTL_SUFFIXES, collect_rtl_files, order_files
from rtl_studio.parser.hierarchy import analyze_hierarchy
from rtl_studio.parser.ipxact import ipxact_to_ip_package, ipxact_to_module_info, parse_ipxact_file
from rtl_studio.parser.slang_parser import _compile, _line_at, _path_at, _read_sources, parse_files


INTENTIONAL_NC_REASON = "Intentional NC"


@dataclass
class LoadedSpec:
    project: Project
    yaml_path: Path | None
    line_map: dict[str, int]
    verilog_line_map: dict[str, int]
    wrapper_code: str
    parse_warnings: list[str]
    rtl_path: Path | None = None
    issues: list[dict] = field(default_factory=list)
    lossless: bool = True


_WRAPPER_IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_$]*"
_INSTANCE_HEADER = re.compile(rf"(?:{_WRAPPER_IDENTIFIER}|\))\s+({_WRAPPER_IDENTIFIER})\s+\((?:\);)?")


class _EditorProject(Project):
    def _require_name(self, name, **exceptions):
        if not _editor_name_available(self, name, **exceptions):
            raise ValueError(f"Invalid or unavailable name: {name!r}")


def _editor_name_available(project, name, *, allow_top_port=None, ignore_net_id=None, ignore_instance=None):
    if "$" not in name:
        return is_scope_name_available(
            project, name, allow_top_port=allow_top_port, ignore_net_id=ignore_net_id, ignore_instance=ignore_instance,
        )
    # The shared core naming helper disallows dollars even inside valid HDL identifiers.
    return (
        re.fullmatch(_WRAPPER_IDENTIFIER, name) is not None
        and (name not in project.instances or name == ignore_instance)
        and (name not in project.top_ports or name == allow_top_port)
        and all(net.net_name != name or net.net_id == ignore_net_id for net in project.nets.values())
    )


class _StitchProject(_EditorProject):
    def __init__(self, path: Path, settings: ProjectSettings, output: str):
        super().__init__(settings.top_module_name, settings=settings)
        self.path = path
        self.output = output
        self.original_rtl = ""
        self.input_manifests: list[str] = []
        self.lossless = True
        self.package_sources: dict[str, str | list[str]] = {}
        self.instance_packages: dict[str, str] = {}
        self.declared_packages: set[str] = set()
        self.document_includes: list[str] = []
        self.document_defines: list[str] = []
        self.saved_positions: dict[str, dict[str, float]] | None = None
        self.regions: list[dict] = []


def normalize_regions(regions):
    if not isinstance(regions, list):
        raise ValueError("Regions must be a list")
    result = []
    seen_ids = set()
    for entry in regions:
        if not isinstance(entry, dict):
            raise ValueError("Each region must be a mapping")
        region_id = entry.get("id")
        label = entry.get("label")
        raw_nodes = entry.get("nodes") if "nodes" in entry else entry.get("nodeIds")
        if not isinstance(region_id, str) or not region_id.strip():
            raise ValueError("Each region must have a nonempty string id")
        if region_id in seen_ids:
            raise ValueError(f"Duplicate region id: {region_id!r}")
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"Region {region_id!r} must have a nonempty string label")
        if not isinstance(raw_nodes, list) or any(not isinstance(node, str) or not node.strip() for node in raw_nodes):
            raise ValueError(f"Region {region_id!r} nodes must be a list of nonempty strings")
        seen_ids.add(region_id)
        result.append({"id": region_id, "label": label, "nodes": list(dict.fromkeys(raw_nodes))})
    return result


def layout_positions(positions, *, from_yaml=False):
    if not isinstance(positions, dict):
        raise ValueError("Layout positions must be a mapping")
    result = {}
    allowed_types = (int, float, str) if from_yaml else (int, float)
    for node, position in positions.items():
        if not isinstance(node, str) or not node or not isinstance(position, dict) or position.keys() != {"x", "y"}:
            raise ValueError(f"Layout position for {node!r} must contain x and y")
        coordinates = {}
        for axis, value in position.items():
            try:
                number = float(value) if type(value) in allowed_types else math.nan
            except (ValueError, OverflowError):
                number = math.nan
            if not math.isfinite(number):
                raise ValueError(f"Layout coordinate {node}.{axis} must be a finite number")
            coordinates[axis] = number
        result[node] = coordinates
    return result


@dataclass
class _Node:
    value: object
    line: int
    end: int

    def plain(self):
        if isinstance(self.value, dict):
            return {key: item.plain() for key, item in self.value.items()}
        if isinstance(self.value, list):
            return [item.plain() for item in self.value]
        return self.value


def _outside(text):
    """Yield characters outside YAML quotes and flow collections."""
    quote = ""
    escaped = False
    stack = []
    for index, char in enumerate(text):
        previous = text[index - 1] if index else ""
        if quote:
            if escaped:
                escaped = False
            elif char == "\\" and quote == '"':
                escaped = True
            elif char == quote:
                if quote == "'" and text[index + 1:index + 2] == "'":
                    escaped = True
                else:
                    quote = ""
        elif char in "\"'" and (not previous or previous.isspace() or previous in ":[{,") and (
            char == '"' or text[:index].rstrip().endswith((":", "[", "{", ",", "-")) or not text[:index].strip()
        ):
            quote = char
        elif char in "[{":
            stack.append(char)
        elif char in "]}" and stack:
            stack.pop()
        elif not stack:
            if char == "#" and (not previous or previous.isspace()):
                yield index, char
                return
            yield index, char


def _split_flow(value):
    start = 0
    for index, char in _outside(value):
        if char == ",":
            yield value[start:index].strip()
            start = index + 1
    if tail := value[start:].strip():
        yield tail


def _field(value, line):
    for index, char in _outside(value):
        if char == ":" and (index + 1 == len(value) or value[index + 1].isspace()
                            or value[:index].endswith(('"', "'"))):
            key = _inline(value[:index].strip(), line).value
            if not isinstance(key, str) or not key:
                raise ValueError(f"Line {line}: expected a nonempty mapping key")
            return key, value[index + 1:].strip()
    raise ValueError(f"Line {line}: expected 'key: value'")


def _put(mapping, key, node):
    if key in mapping:
        raise ValueError(f"Line {node.line}: duplicate key {key!r}")
    mapping[key] = node


def _inline(value, line):
    if value.startswith("{") and value.endswith("}"):
        result = {}
        for entry in _split_flow(value[1:-1]):
            key, item = _field(entry, line)
            _put(result, key, _inline(item, line))
    elif value.startswith("[") and value.endswith("]"):
        result = [_inline(item, line) for item in _split_flow(value[1:-1])]
    elif value.startswith('"'):
        try:
            result = json.loads(value)
        except ValueError as error:
            raise ValueError(f"Line {line}: invalid double-quoted value") from error
    elif value.startswith("'") and value.endswith("'") and len(value) > 1:
        result = value[1:-1].replace("''", "'")
    elif value.startswith(("{", "[", "'")):
        raise ValueError(f"Line {line}: unterminated flow value or quote")
    else:
        # Keep scalar spelling intact for HDL constants and parameter expressions.
        result = value
    return _Node(result, line, line)


class _Document:
    def __init__(self, text):
        self.rows = text.splitlines(keepends=True)
        self.tokens = []
        for number, raw in enumerate(self.rows, 1):
            raw = raw.rstrip("\r\n")
            comment = next((index for index, char in _outside(raw) if char == "#"), len(raw))
            content = raw[:comment].rstrip()
            if not content.strip() or content.strip() in ("---", "..."):
                continue
            indent = len(content) - len(content.lstrip())
            if "\t" in content[:indent]:
                raise ValueError(f"Line {number}: use spaces for indentation")
            self.tokens.append((number, indent, content[indent:]))
        self.cursor = 0
        self.root = self._block(0).value if self.tokens else {}
        if self.cursor != len(self.tokens) or not isinstance(self.root, dict):
            raise ValueError("Expected a top-level YAML mapping")

    def _block(self, indent):
        start, _, first = self.tokens[self.cursor]
        sequence = first == "-" or first.startswith("- ")
        entries = [] if sequence else {}
        while self.cursor < len(self.tokens):
            number, column, content = self.tokens[self.cursor]
            if column < indent:
                break
            if column > indent:
                raise ValueError(f"Line {number}: unexpected indentation")
            if sequence and content != "-" and not content.startswith("- "):
                break
            self.cursor += 1
            if sequence:
                tail = content[1:].lstrip()
                if not tail:
                    node = self._value(tail, number, indent)
                    node.line = number
                elif tail.startswith(("{", "[")):
                    node = _inline(tail, number)
                else:
                    try:
                        key, value = _field(tail, number)
                    except ValueError:
                        node = _inline(tail, number)
                    else:
                        item_indent = column + len(content) - len(tail)
                        items = {key: self._value(value, number, item_indent)}
                        if self.cursor < len(self.tokens) and self.tokens[self.cursor][1] > indent:
                            rest = self._block(item_indent)
                            if not isinstance(rest.value, dict):
                                raise ValueError(f"Line {rest.line}: expected item fields")
                            for field, child in rest.value.items():
                                _put(items, field, child)
                        node = _Node(items, number, self.tokens[self.cursor - 1][0])
                entries.append(node)
            else:
                key, value = _field(content, number)
                node = self._value(value, number, indent)
                node.line = number
                _put(entries, key, node)
        return _Node(entries, start, self.tokens[self.cursor - 1][0])

    def _value(self, value, line, indent):
        if not value and self.cursor < len(self.tokens):
            _, column, content = self.tokens[self.cursor]
            if column > indent or (column == indent and (content == "-" or content.startswith("- "))):
                return self._block(column)
        return _inline(value, line)

    def map(self, key):
        node = self.root.get(key, _Node({}, 0, 0))
        if node.value == "":
            return {}
        if not isinstance(node.value, dict):
            raise ValueError(f"Line {node.line}: {key} must be a mapping")
        return node.value

    def sequence(self, key):
        node = self.root.get(key, _Node([], 0, 0))
        if node.value == "":
            return []
        if not isinstance(node.value, list):
            raise ValueError(f"Line {node.line}: {key} must be a sequence")
        return node.value

    def get(self, key, default=None):
        node = self.root.get(key)
        return node.plain() if node else default


def _boolean(value):
    if isinstance(value, bool):
        return value
    token = str(value).lower()
    if token not in ("true", "false"):
        raise ValueError(f"Expected true or false, got {value!r}")
    return token == "true"


def _optional_int(value, label):
    if value is None or value == "" or (isinstance(value, str) and value.strip().lower() in ("null", "none", "~")):
        return None
    if isinstance(value, bool):
        raise ValueError(f"{label} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label} must be an integer, got {value!r}") from error


def _optional_str(value):
    if value is None or (isinstance(value, str) and value.strip().lower() in ("null", "none", "~")):
        return None
    text = str(value)
    return text if text else None


def _string_seq(value, label):
    if value is None or value == "":
        return []
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a list of strings")
    return [str(item) for item in value]


def parse_bus_template_dict(data) -> BusProtocolTemplate:
    if not isinstance(data, dict):
        raise ValueError("Each bus template must be a mapping")
    raw_members = data.get("members", [])
    if not isinstance(raw_members, list):
        raise ValueError("bus_templates[].members must be a list")
    members = []
    for item in raw_members:
        if isinstance(item, BusMemberTemplate):
            members.append(item)
            continue
        if not isinstance(item, dict):
            raise ValueError("Each bus template member must be a mapping")
        raw_dir = item.get("direction_from_master", item.get("directionFromMaster", "out"))
        raw_req = item.get("required", False)
        raw_width = item.get("width_hint", item.get("widthHint"))
        members.append(BusMemberTemplate(
            role=str(item.get("role", "")),
            aliases=_string_seq(item.get("aliases", []), "members[].aliases"),
            direction_from_master=str(raw_dir),
            required=_boolean(raw_req),
            width_hint=_optional_int(raw_width, "members[].width_hint"),
        ))
    raw_min = data.get("min_match_members", data.get("minMatchMembers", 2))
    min_match = _optional_int(raw_min, "min_match_members")
    return BusProtocolTemplate(
        name=str(data.get("name", "")),
        display_name=str(data.get("display_name", data.get("displayName", ""))),
        signal_class=str(data.get("signal_class", data.get("signalClass", "bus_data"))),
        color_hex=_optional_str(data.get("color_hex", data.get("colorHex"))),
        master_prefixes=_string_seq(data.get("master_prefixes", data.get("masterPrefixes", [])), "master_prefixes"),
        slave_prefixes=_string_seq(data.get("slave_prefixes", data.get("slavePrefixes", [])), "slave_prefixes"),
        members=members,
        min_match_members=2 if min_match is None else min_match,
    )


def parse_naming_dict(data) -> NamingConvention:
    if not isinstance(data, dict):
        raise ValueError("naming must be a mapping")
    raw_indent = data.get("indent_spaces", data.get("indentSpaces", 2))
    indent = _optional_int(raw_indent, "naming.indent_spaces")
    raw_align = data.get("port_align", data.get("portAlign", True))
    return NamingConvention(
        net_template=str(data.get("net_template", data.get("netTemplate", "{src_inst}_{src_port}"))),
        header_template=str(data.get("header_template", data.get("headerTemplate", ""))),
        author=str(data.get("author", "")),
        company=str(data.get("company", "")),
        indent_spaces=2 if indent is None else indent,
        port_align=_boolean(raw_align),
        signal_prefix=str(data.get("signal_prefix", data.get("signalPrefix", ""))),
    )


def _bus_template_row(tpl: BusProtocolTemplate) -> dict:
    row: dict = {"name": tpl.name}
    if tpl.display_name:
        row["display_name"] = tpl.display_name
    row["signal_class"] = tpl.signal_class
    if tpl.color_hex is not None:
        row["color_hex"] = tpl.color_hex
    if tpl.master_prefixes:
        row["master_prefixes"] = list(tpl.master_prefixes)
    if tpl.slave_prefixes:
        row["slave_prefixes"] = list(tpl.slave_prefixes)
    row["min_match_members"] = tpl.min_match_members
    members = []
    for member in tpl.members:
        m_row: dict = {"role": member.role}
        if member.aliases:
            m_row["aliases"] = list(member.aliases)
        m_row["direction_from_master"] = member.direction_from_master
        m_row["required"] = bool(member.required)
        if member.width_hint is not None:
            m_row["width_hint"] = member.width_hint
        members.append(m_row)
    row["members"] = members
    return row


def _naming_row(naming: NamingConvention) -> dict:
    row: dict = {"net_template": naming.net_template}
    if naming.header_template:
        row["header_template"] = naming.header_template
    if naming.author:
        row["author"] = naming.author
    if naming.company:
        row["company"] = naming.company
    row["indent_spaces"] = naming.indent_spaces
    row["port_align"] = bool(naming.port_align)
    if naming.signal_prefix:
        row["signal_prefix"] = naming.signal_prefix
    return row


def _mapping(node):
    if not isinstance(node.value, dict):
        raise ValueError(f"Line {node.line}: expected a mapping")
    return node.plain()


def _resolve(base, value):
    return str((base / value).resolve())


def _generated_output_in(project, directory):
    output = wrapper_path(project)
    if not output.is_relative_to(directory) or not output.is_file():
        return None
    with output.open(encoding="utf-8", errors="replace") as stream:
        if stream.readline().strip() == "// RTL Integration Studio" and (
            stream.readline().strip() == f"// Top module  : {project.settings.top_module_name}"
        ):
            return str(output)
    return None


def import_stitch_ip(project, source, *, ip_name="", top_module=""):
    """Import an IP through the core catalog and retain its declarative source."""
    base = project.path.parent if project.path else Path.cwd()
    if isinstance(source, list):
        if not source or any(not isinstance(item, str) for item in source):
            raise ValueError("IP source list must contain RTL paths")
        resolved = list(dict.fromkeys(_resolve(base, item) for item in source))
        inputs = resolved
        paths = resolved
    elif isinstance(source, (str, Path)) and source:
        resolved = _resolve(base, source)
        path = Path(resolved)
        inputs = [resolved] if path.suffix.lower() in RTL_SUFFIXES and not path.is_dir() else resolved
        paths = [resolved]
        if path.is_dir() and (generated := _generated_output_in(project, path)):
            paths = inputs = [file for file in collect_rtl_files(paths) if file != generated]
            ip_name = ip_name or path.name
    else:
        raise ValueError("IP requires a source path or list of RTL paths")
    for path in paths:
        if not Path(path).exists():
            raise FileNotFoundError(f"IP source does not exist: {path}")
    if isinstance(source, (str, Path)) and len(paths) == 1 and Path(paths[0]).suffix.lower() == ".xml":
        comp = parse_ipxact_file(paths[0])
        mod = ipxact_to_module_info(comp)
        package = ipxact_to_ip_package(comp)
        if ip_name:
            package.ip_name = ip_name
        elif package.ip_name in project.ip_packages:
            base_name = package.ip_name
            suffix = 2
            while package.ip_name in project.ip_packages:
                package.ip_name = f"{base_name}_{suffix}"
                suffix += 1
        if top_module and top_module != package.top_module:
            raise ValueError(f"IP-XACT component {paths[0]!r} defines {package.top_module!r}, not {top_module!r}")
        existing_rtl = [item for item in package.rtl_files if Path(item).is_file()]
        package.rtl_files = existing_rtl
        mod.source_file = existing_rtl[0] if existing_rtl else str(paths[0])
        if mod.module_name in project.modules and project.modules[mod.module_name] != mod:
            raise ValueError(f"Module {mod.module_name!r} from IP {package.ip_name!r} conflicts with the project catalog")
        project.modules[mod.module_name] = mod
        if existing_rtl:
            project.settings.rtl_files = list(dict.fromkeys([*project.settings.rtl_files, *existing_rtl]))
        project.ip_packages[package.ip_name] = package
        if isinstance(project, _StitchProject):
            project.package_sources[package.ip_name] = resolved
        return package
    # A filelist carries its own preprocessing environment. A plain source can
    # inherit the document's explicit preprocessing environment.
    includes = getattr(project, "document_includes", [])
    defines = getattr(project, "document_defines", [])
    if (includes or defines) and not (isinstance(inputs, str) and inputs.lower().endswith(".f")):
        files = collect_rtl_files(paths)
        parsed = parse_files(files, includes, defines)
        tops = [name for name in parsed.modules
                if not any(name in module.dependencies for module in parsed.modules.values())]
        top = top_module or next(iter(tops), "")
        package = IpPackage(
            ip_name or top or "ip", "files", rtl_files=files, include_paths=includes, defines=defines,
            top_module=top, candidate_tops=tops, module_names=list(parsed.modules),
            internal_modules=[name for name in parsed.modules if name != top], diagnostics=parsed.diagnostics,
        )
        if package.ip_name in project.ip_packages:
            raise ValueError(f"IP package already exists: {package.ip_name!r}")
        for name, module in parsed.modules.items():
            if name in project.modules and project.modules[name] != module:
                raise ValueError(f"Module {name!r} from IP {package.ip_name!r} conflicts with the project catalog")
        project.modules.update(parsed.modules)
        project.source_fingerprints.update(parsed.file_fingerprints)
        project.settings.rtl_files = list(dict.fromkeys([*project.settings.rtl_files, *files]))
        project.ip_packages[package.ip_name] = package
    else:
        package = project.import_ip(inputs, ip_name=ip_name, top_module=top_module)
    if not package.top_module or package.top_module not in package.module_names:
        raise ValueError(f"IP {package.ip_name!r} has no usable top module {package.top_module!r}")
    if isinstance(project, _StitchProject):
        project.package_sources[package.ip_name] = resolved
    return package


def _hierarchy_source_files(node, allowed):
    files = []
    if node.source_file and node.source_file in allowed:
        files.append(node.source_file)
    for child in node.children:
        files.extend(_hierarchy_source_files(child, allowed))
    return files


def _existing_package_for(project, source, top_module=""):
    package_sources = getattr(project, "package_sources", {})
    for package in project.ip_packages.values():
        existing = package_sources.get(package.ip_name)
        if existing is None:
            existing = package.filelist_path or package.rtl_files
        existing = existing if isinstance(existing, list) else [existing]
        requested = source if isinstance(source, list) else [source]
        if existing == requested and (not top_module or package.top_module == top_module):
            return package
    return None


def import_stitch_sources(project, source_paths, *, ip_name=""):
    """Import one or more filelists, directories, and/or loose RTL files cleanly."""
    if not isinstance(source_paths, list) or not source_paths or any(
        not isinstance(item, (str, Path)) or not str(item) for item in source_paths
    ):
        raise ValueError("sourcePaths must be a nonempty list of paths")
    base = project.path.parent if project.path else Path.cwd()
    resolved = list(dict.fromkeys(_resolve(base, item) for item in source_paths))
    for path in resolved:
        if not Path(path).exists():
            raise FileNotFoundError(f"IP source does not exist: {path}")

    if len(resolved) == 1:
        single = Path(resolved[0])
        if single.is_dir() or single.suffix.lower() == ".f" or ip_name:
            existing = _existing_package_for(project, resolved[0])
            if existing is not None:
                return [existing]
            return [import_stitch_ip(project, resolved[0], ip_name=ip_name)]

    structured = []
    loose = []
    for item in resolved:
        path = Path(item)
        if path.is_dir() or path.suffix.lower() == ".f":
            structured.append(item)
        elif path.suffix.lower() in RTL_SUFFIXES:
            loose.append(item)
        else:
            raise ValueError(f"Unsupported IP source: {item}")

    imported = []
    for item in structured:
        existing = _existing_package_for(project, item)
        imported.append(existing if existing is not None else import_stitch_ip(project, item))

    if loose:
        ordered = order_files(loose)
        allowed = set(ordered)
        includes = getattr(project, "document_includes", [])
        defines = getattr(project, "document_defines", [])
        parsed = parse_files(ordered, includes, defines)
        report = analyze_hierarchy(ordered, include_paths=includes, defines=defines)
        tops = report.top_candidates or list(parsed.modules)
        if not tops:
            raise ValueError("No usable top modules found in selected RTL files")
        roots_by_module = {root.module_name: root for root in report.roots}
        module_files = {mod.source_file for mod in parsed.modules.values() if mod.source_file}
        support_files = {path for path in ordered if path not in module_files}

        for top in tops:
            reachable = set()
            if top in roots_by_module:
                reachable.update(_hierarchy_source_files(roots_by_module[top], allowed))
            queue = [top]
            seen_modules = set()
            while queue:
                current = queue.pop(0)
                if current in seen_modules:
                    continue
                seen_modules.add(current)
                mod = parsed.modules.get(current)
                if mod is None:
                    continue
                if mod.source_file in allowed:
                    reachable.add(mod.source_file)
                for dep in mod.dependencies:
                    if dep not in seen_modules and dep in parsed.modules:
                        queue.append(dep)
            needed = [path for path in ordered if path in support_files or path in reachable]
            if not needed:
                needed = ordered
            source_arg = needed[0] if len(needed) == 1 else needed
            existing = _existing_package_for(project, source_arg, top_module=top)
            if existing is not None:
                imported.append(existing)
            else:
                imported.append(import_stitch_ip(project, source_arg, top_module=top))
    return list({package.ip_name: package for package in imported}.values())


def _bus_handle(project, handle):
    """Resolve a canvas bus handle or declarative owner.prefix shorthand."""
    canvas_handle = "::bus:" in handle
    if canvas_handle:
        owner, name = handle.split("::bus:", 1)
        name = name.removesuffix("::opposite").removesuffix(":out")
        if owner in ("TOP_INPUTS", "TOP_OUTPUTS", "TOP_INOUTS"):
            owner = "TOP"
    elif handle.startswith("TOP:"):
        owner, name = "TOP", handle[4:]
    elif "." in handle:
        owner, name = handle.split(".", 1)
    else:
        owner, name = handle, ""
    if owner != "TOP" and owner not in project.instances:
        raise ValueError(f"Unknown bus owner {owner!r}")
    if canvas_handle and name in ("clock", "clk_rst", "reset"):
        kind = "rst" if name == "reset" else "clk"
        refs = (map(make_top_ref, project.top_ports) if owner == "TOP" else (
            make_inst_ref(owner, port.port_name) for port in project.instances[owner].resolved_ports
        ))
        return owner, "", {ref for ref in refs if _clock_kind(ref) == kind}
    groups = [group for group in detect_bus_groups(project) if group["owner"] == owner]
    for group in groups:
        prefix = group["prefix"].rstrip("_")
        if name in (f"{group['protocol']}:{prefix}", prefix or group["protocol"]):
            return owner, prefix, set(group["ports"])
    matching = [group for group in groups if group["protocol"] == name]
    if len(matching) == 1:
        return owner, matching[0]["prefix"].rstrip("_"), set(matching[0]["ports"])
    if name == "clk_rst":
        return owner, "", None
    return owner, name, None


def connect_bus(project, source, target, *, replace_existing=False):
    source_owner, source_prefix, source_pins = _bus_handle(project, source)
    target_owner, target_prefix, target_pins = _bus_handle(project, target)
    plan = plan_bus_bundle_match(
        project, source_owner=source_owner, target_owner=target_owner, source_prefix=source_prefix,
        target_prefix=target_prefix, replace_existing=replace_existing,
    )
    for pins in (source_pins, target_pins):
        if pins is not None:
            plan.proposals[:] = [item for item in plan.proposals if item.source in pins or item.destination in pins]
    previous = set(project.connections)
    _, errors = apply_wiring_plan(project, plan)
    if errors:
        raise ValueError("\n".join(errors))
    return [conn for key, conn in project.connections.items() if key not in previous]


def _declare_connection(project, source, target, mapping, msb, lsb, pad, *, inout, invert):
    """Retain declarative bindings when an existing port's width or type changes."""
    engine = project.connection_engine
    source_port = project.get_endpoint(source)
    if inout and (source_port is None or source_port.direction != PortDirection.INOUT):
        raise ValueError("An inout rule requires two inout endpoints")
    if invert and source_port is not None and source_port.direction == PortDirection.INOUT:
        raise ValueError("Inout connections cannot be inverted")
    verdict = engine.validate(source, target, mapping, msb, lsb, pad, invert=invert)
    if verdict.ok:
        return engine.connect(source, target, mapping, msb, lsb, pad, invert=invert)
    if verdict.error_code not in ("WIDTH_MISMATCH", "TYPE_MISMATCH", "UNKNOWN_WIDTH", "UNRESOLVED_TYPE", "INOUT_CONFLICT"):
        raise ConnectionValidationError(verdict)
    if source_port.direction == PortDirection.INOUT:
        net = engine._join_inout(source, target)
    else:
        net = project.find_net_by_driver(source) or engine._create_net(
            suggest_net_name(project, source, target), source,
        )
        net.sinks.append(target)
    conn_id = _identity("conn_", source, target)
    conn = Connection(
        conn_id, source, target, net.net_id, mapping, msb, lsb, pad, engine.connection_type(source, target),
        ConnectionStatus.STALE, verdict.message, invert=invert,
    )
    project.connections[conn_id] = conn
    return conn


def rename_stitch_net(project, net_id, name, *, allow_port_alias=False):
    if net_id not in project.nets:
        raise ValueError(f"Unknown net: {net_id!r}")
    net = project.nets[net_id]
    top_alias = None
    if allow_port_alias and isinstance(name, str) and make_top_ref(name) in (
        net.driver, *net.sinks, *net.inout_members,
    ):
        top_alias = name
    if not isinstance(name, str) or not _editor_name_available(
        project, name, allow_top_port=top_alias, ignore_net_id=net_id,
    ):
        raise ValueError(f"Invalid or unavailable net name: {name!r}")
    with project.transaction("Rename net"):
        net.net_name = name


def _wiring(project, entry, line):
    engine = project.connection_engine
    kinds = [key for key in ("pin", "clk", "rst", "reset", "bus", "inout", "tie") if key in entry]
    if len(kinds) != 1:
        raise ValueError("Expected one connection rule per item")
    kind = kinds[0]
    expression = entry[kind]
    separator = {"tie": "=", "bus": "<->", "inout": "<->"}.get(kind, "->")
    if not isinstance(expression, str) or separator not in expression:
        raise ValueError(f"Expected {separator!r} in {kind} rule")
    source, targets = (token.strip() for token in expression.split(separator, 1))
    invert = _boolean(entry.get("invert", False))
    if kind == "tie":
        if invert:
            raise ValueError("Tie-offs cannot be inverted")
        engine.set_tie_off(source, targets)
        return []
    if kind == "bus":
        connections = connect_bus(project, source, targets)
        if not connections:
            raise ValueError(f"No compatible bus signals for {expression!r}")
        for connection in connections:
            connection.invert = invert
    else:
        destinations = _inline(targets, line).plain() if targets.startswith("[") else [targets]
        if not destinations:
            raise ValueError("Connection target list cannot be empty")
        mapping = WidthMapping(entry.get("mapping", "FULL"))
        msb = int(entry["msb"]) if "msb" in entry else None
        lsb = int(entry["lsb"]) if "lsb" in entry else None
        connections = [_declare_connection(project, source, target, mapping, msb, lsb, entry.get("pad", ""),
                                            inout=kind == "inout", invert=invert) for target in destinations]
    if entry.get("net"):
        for net_id in dict.fromkeys(conn.net_id for conn in connections):
            rename_stitch_net(project, net_id, entry["net"], allow_port_alias=True)
    return connections


def _declare_concat(project, row):
    target, sources = row["target"], row["sources"]
    comment = row.get("comment", "")
    if (not isinstance(target, str) or not isinstance(sources, list) or
            any(not isinstance(ref, str) for ref in sources) or not isinstance(comment, str)):
        raise ValueError("Expected a concat target, a list of source endpoints, and an optional text comment")
    if target in project.concats:
        raise ValueError(f"Duplicate concatenation for {target!r}")
    engine = project.connection_engine
    verdict = engine.validate_concat(target, sources)
    if verdict.ok:
        return engine.set_concat(target, sources, comment=comment)
    # Reopening a spec after re-elaboration should retain its width-invalid binding for DRC.
    if verdict.error_code in ("WIDTH_MISMATCH", "UNKNOWN_WIDTH"):
        binding = ConcatBinding(target, sources, comment)
        project.concats[target] = binding
        return binding
    raise ConnectionValidationError(verdict)


def _identity(prefix, *parts):
    return prefix + hashlib.sha256("\0".join(parts).encode()).hexdigest()[:24]


def _stabilize_ids(project):
    net_ids = {}
    for net in project.nets.values():
        old = net.net_id
        net.net_id = _identity("net_", net.driver or "", *sorted(net.inout_members))
        net_ids[old] = net.net_id
    project.nets = {net.net_id: net for net in project.nets.values()}
    for connection in project.connections.values():
        connection.conn_id = _identity("conn_", connection.source, connection.destination)
        connection.net_id = net_ids[connection.net_id]
    project.connections = {conn.conn_id: conn for conn in project.connections.values()}
    for binding in project.interface_bindings.values():
        binding.binding_id = _identity("iface_", binding.source, binding.destination)
    project.interface_bindings = {binding.binding_id: binding for binding in project.interface_bindings.values()}


def require_instance_port(project, endpoint, direction):
    port = project.get_endpoint(endpoint)
    if port is not None and port.direction == direction:
        is_top, instance, name = parse_endpoint_ref(endpoint)
        if not is_top:
            return instance, name
    raise ValueError(f"{endpoint!r} must be an instance {direction} port")


def _float_waiver(endpoint):
    if not isinstance(endpoint, str):
        raise ValueError("Float entries must be instance port references")
    is_top, instance, name = parse_endpoint_ref(endpoint)
    if is_top:
        raise ValueError(f"{endpoint!r} must be an instance port reference")
    return Waiver("FLOATING_OUTPUT", instance, name, INTENTIONAL_NC_REASON)


def _load_yaml(text, path):
    doc = _Document(text)
    top = doc.get("top", "top_wrapper")
    if not isinstance(top, str) or not (is_valid_identifier(top) or top.upper() == "TOP"):
        raise ValueError(f"Invalid top module name: {top!r}")
    language = doc.get("language", "verilog")
    if language == "systemverilog":
        language = "sv"
    if language not in ("verilog", "sv"):
        raise ValueError(f"Unsupported wrapper language: {language!r}")
    def string_list(key):
        values = doc.get(key, [])
        if not isinstance(values, list) or any(not isinstance(item, str) or not item for item in values):
            raise ValueError(f"Line {doc.root[key].line}: {key} must be a sequence of nonempty strings")
        return values

    includes = [_resolve(path.parent, item) for item in string_list("include_paths")]
    defines = string_list("defines")
    project = _StitchProject(path, ProjectSettings(
        top_module_name=top, wrapper_language=language, ansi_style=_boolean(doc.get("ansi", "true")),
        include_paths=includes, defines=defines,
    ), doc.get("output", ""))
    project.document_includes = includes
    project.document_defines = defines
    project.lossless = not _boolean(doc.get("partial_import", "false"))
    if original_rtl := doc.get("original_rtl", ""):
        if not isinstance(original_rtl, str):
            raise ValueError("original_rtl must be an RTL path")
        project.original_rtl = _resolve(path.parent, original_rtl)
    project.input_manifests = [_resolve(path.parent, item) for item in string_list("input_manifests")]
    if "layout" in doc.root:
        project.saved_positions = layout_positions(
            {key: node.plain() for key, node in doc.map("layout").items()}, from_yaml=True,
        )
    if "regions" in doc.root:
        project.regions = normalize_regions([_mapping(node) for node in doc.sequence("regions")])
    if "bus_templates" in doc.root:
        project.bus_templates = [parse_bus_template_dict(_mapping(node)) for node in doc.sequence("bus_templates")]
    if "naming" in doc.root:
        naming_map = {key: node.plain() for key, node in doc.map("naming").items()}
        project.naming_convention = parse_naming_dict(naming_map) if naming_map else NamingConvention()
    if project.bus_templates or project.naming_convention is not None:
        errors = TeamConventions(
            bus_templates=project.bus_templates,
            naming=project.naming_convention or NamingConvention(),
        ).validate()
        if errors:
            raise ValueError("; ".join(errors))
    lines = {"top": doc.root.get("top", _Node(None, 1, 1)).line}
    packages = {}
    diagnostics = []
    for entry in doc.sequence("sources"):
        raw = entry.plain()
        if not isinstance(raw, str) or not raw:
            raise ValueError(f"Line {entry.line}: sources entries must be nonempty path strings")
        project.settings.rtl_files.append(_resolve(path.parent, raw))
    with project.transaction("Load Stitch specification"):
        for section in ("packages", "ips"):
            for name, node in doc.map(section).items():
                fields = _mapping(node)
                try:
                    source = fields.get("from")
                    package_name = fields.get("package", name if section == "packages" else "")
                    if source is None:
                        package = project.ip_packages[package_name]
                    else:
                        if not source or not isinstance(source, (str, list)):
                            raise ValueError("IP requires a source path or list of RTL paths")
                        base = path.parent
                        resolved = (list(dict.fromkeys(_resolve(base, item) for item in source)) if isinstance(source, list)
                                    else _resolve(base, source))
                        key = (tuple(resolved) if isinstance(resolved, list) else resolved, fields.get("top", ""))
                        package = project.ip_packages.get(package_name) if package_name else packages.get(key)
                        if package is None:
                            package = import_stitch_ip(project, resolved, ip_name=package_name, top_module=key[1])
                            packages[key] = package
                            diagnostics.extend(package.diagnostics)
                        else:
                            if project.package_sources[package.ip_name] != resolved or (
                                key[1] and key[1] != package.top_module
                            ):
                                raise ValueError(f"Conflicting source or top for package {package.ip_name!r}")
                    if section == "packages":
                        project.declared_packages.add(package.ip_name)
                    else:
                        if fields.get("top", package.top_module) != package.top_module:
                            raise ValueError(f"Instances must use the IP top {package.top_module!r}")
                        raw_params = fields.get("params") or {}
                        project.add_instance(package.top_module, name, {key: str(value) for key, value in raw_params.items()})
                        project.instance_packages[name] = package.ip_name
                        lines[f"ip:{name}"] = node.line
                except (KeyError, AttributeError, OSError, TypeError, ValueError) as error:
                    raise ValueError(f"Line {node.line}: {error}") from error
        for node in doc.sequence("top_ports"):
            row = _mapping(node)
            try:
                attrs = {key: row[key] for key in ("range", "data_type", "description") if key in row}
                width = int(row.get("width", 1))
                if width < 1:
                    raise ValueError("Port width must be positive")
                port = project.add_top_port(
                    row["name"], row["dir"], width=width,
                    signed=_boolean(row.get("signed", "false")), **attrs,
                )
                lines[f"top_port:{port.port_name}"] = node.line
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"Line {node.line}: {error}") from error
        for node in doc.sequence("connect"):
            entry = _mapping(node)
            try:
                for conn in _wiring(project, entry, node.line):
                    lines[f"conn:{conn.source}->{conn.destination}"] = node.line
                if "tie" in entry:
                    lines["tie:" + entry["tie"].split("=", 1)[0].strip()] = node.line
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"Line {node.line}: {error}") from error
        for node in doc.sequence("interfaces"):
            row = _mapping(node)
            try:
                binding = connect_interface(
                    project, row["source"], row["destination"], instance_name=row.get("name", ""),
                )
                if row.get("type") and row["type"] != binding.interface_type:
                    raise ValueError(
                        f"Interface type {row['type']!r} does not match resolved type {binding.interface_type!r}"
                    )
                if "source_modport" in row and row["source_modport"] != binding.source_modport:
                    raise ValueError(
                        f"source_modport {row['source_modport']!r} does not match {binding.source_modport!r}"
                    )
                if "destination_modport" in row and row["destination_modport"] != binding.destination_modport:
                    raise ValueError(
                        f"destination_modport {row['destination_modport']!r} does not match {binding.destination_modport!r}"
                    )
                if raw_params := row.get("params"):
                    if not isinstance(raw_params, dict):
                        raise ValueError("Interface params must be a mapping")
                    binding.params = {str(key): str(value) for key, value in raw_params.items()}
                lines[f"interface:{binding.source}->{binding.destination}"] = node.line
                lines[f"interface:{binding.instance_name}"] = node.line
            except (KeyError, TypeError, ValueError, ConnectionValidationError) as error:
                raise ValueError(f"Line {node.line}: {error}") from error
        for node in doc.sequence("concats"):
            try:
                row = _mapping(node)
                _declare_concat(project, row)
                lines[f"concat:{row['target']}"] = node.line
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"Line {node.line}: {error}") from error
        for node in doc.sequence("waivers"):
            row = _mapping(node)
            try:
                waiver = project.add_waiver(row["rule"], row.get("instance", "*"), row.get("port", "*"), row["reason"])
                lines[f"waiver:{waiver.waiver_id}"] = node.line
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"Line {node.line}: {error}") from error
        for node in doc.sequence("float"):
            try:
                waiver = _float_waiver(node.plain())
                if waiver.waiver_id not in project.waivers:
                    project.add_waiver(waiver)
                    lines[f"waiver:{waiver.waiver_id}"] = node.line
            except (TypeError, ValueError) as error:
                raise ValueError(f"Line {node.line}: {error}") from error
    _stabilize_ids(project)
    for conn in project.connections.values():
        line = lines[f"conn:{conn.source}->{conn.destination}"]
        lines[f"conn:{conn.conn_id}"] = line
        lines.setdefault(f"net:{project.nets[conn.net_id].net_name}", line)
    for binding in project.interface_bindings.values():
        if line := lines.get(f"interface:{binding.source}->{binding.destination}"):
            lines[f"interface:{binding.binding_id}"] = line
    return project, lines, list(dict.fromkeys(diagnostics))


def read_project_text(path):
    with Path(path).open(encoding="utf-8", newline="") as stream:
        return stream.read()


def find_sub_spec(source_file, module):
    if not source_file:
        return None
    suffixes = (".soc.yaml", ".composer.yaml", ".stitch.yaml")
    directory = Path(source_file).resolve().parent
    preferred = [directory / f"{module}{suffix}" for suffix in suffixes]
    siblings = sorted(path for path in directory.glob("*.yaml") if path.name.endswith(suffixes))
    for path in dict.fromkeys([*preferred, *siblings]):
        if path.is_file():
            try:
                if _Document(read_project_text(path)).get("top") == module:
                    return path.resolve()
            except (OSError, ValueError):
                continue
    return None


def _load_legacy(path, text, from_disk):
    if from_disk:
        return _EditorProject.load(path)
    return _EditorProject.from_dict(json.loads(text), path=path)


def wrapper_path(project, *, language=None, base_dir=None):
    language = language or project.settings.wrapper_language
    base = project.path.parent if project.path else base_dir or Path.cwd()
    output = getattr(project, "output", "") or (
        Path(project.settings.output_dir) / project.settings.top_module_name
    )
    target = normalize_output_path(base / output, language)
    if Path(os.path.abspath(target)) == project.path:
        return project.path
    return target.resolve()


def render_wrapper(project, options=None, report: DrcReport | None = None, *, preview=True):
    report = report if report is not None else DrcChecker.run(project)
    options = options if options is not None else GenerationOptions.from_project(project)
    language = "verilog" if options.language == "verilog" else "sv"
    code = WrapperGenerator.generate(project, options, report, allow_blocked_preview=preview)
    if isinstance(project, _StitchProject):
        code = _restore_net_identifiers(project, code, language)
    return re.sub(r"^// Generated   : .*\n", "", code, flags=re.MULTILINE)


def _wrapper_net_names(project, language):
    generated = _WrapperLayout(project, language).net_names
    exact = dict(generated)
    if isinstance(project, _StitchProject):
        for net_id, emitted in generated.items():
            name = project.nets[net_id].net_name
            if name != emitted and _editor_name_available(project, name, ignore_net_id=net_id):
                exact[net_id] = name
    return generated, exact


def _restore_net_identifiers(project, code, language):
    """Use declarative net names for wrapper signals, including port aliases."""
    generated, exact = _wrapper_net_names(project, language)
    aliases = {name: exact[key] for key, name in generated.items() if name != exact[key]}
    if not aliases:
        return code
    declarations, links = [], []
    for old, new in aliases.items():
        port = project.top_ports.get(old)
        if port is None:
            continue
        inout = port.direction == PortDirection.INOUT
        parts = ["wire" if inout or language == "verilog" else "logic",
                 "signed" if port.signed else "", f"[{port.width - 1}:0]" if port.width > 1 else "", new]
        declarations.append("    " + " ".join(filter(None, parts)) + ";\n")
        if inout:
            for index in range(port.width):
                member = f"[{index}]" if port.width > 1 else ""
                links.append(f"    tran ({new}{member}, {old}{member});\n")
        else:
            links.append(f"    assign {new} = {old};\n")
    identifier = re.compile(rf"(?<![\w$])(?:{'|'.join(map(re.escape, aliases))})(?![\w$])")

    def rewrite(expression):
        return identifier.sub(lambda match: aliases[match[0]], expression)

    lines = []
    instance = ""
    module_seen = False
    for line in code.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("module "):
            module_seen = True
        elif not stripped and module_seen and declarations:
            lines.extend(["\n", *declarations, "\n", *links])
            declarations.clear()
        elif header := _INSTANCE_HEADER.fullmatch(stripped):
            instance = header[1]
        elif stripped == ");":
            instance = ""
        elif stripped.startswith(("wire ", "logic ")):
            declaration, separator, name = line.rpartition(" ")
            line = declaration + separator + rewrite(name)
        elif stripped.startswith("assign "):
            lhs, separator, expression = line.partition(" = ")
            line = lhs + separator + rewrite(expression)
        elif stripped.startswith("tran ("):
            terminal, separator, expression = line.partition(", ")
            line = terminal + separator + rewrite(expression)
        elif instance and (pin := re.match(rf"\.({_WRAPPER_IDENTIFIER})\s+\(", stripped)):
            if make_inst_ref(instance, pin[1]) not in project.tie_offs:
                binding, separator, expression = line.partition("(")
                line = binding + separator + rewrite(expression)
        lines.append(line)
    return "".join(lines)


def _wrapper_lines(project, code):
    lines = {}
    instance = ""
    nets = {}
    iface_names = {binding.instance_name for binding in project.interface_bindings.values()}
    _, named = _wrapper_net_names(project, project.settings.wrapper_language)
    for number, raw in enumerate(code.splitlines(), 1):
        line = raw.strip()
        if line.startswith("module "):
            lines["top"] = number
        elif declaration := re.fullmatch(rf"(?:input|output|inout)\s+(?:.*\s+)?({_WRAPPER_IDENTIFIER})[,;]?", line):
            lines[f"top_port:{declaration[1]}"] = number
            lines[f"port:TOP:{declaration[1]}"] = number
        elif declaration := re.fullmatch(rf"(?:wire|logic)\s+(?:.*\s+)?({_WRAPPER_IDENTIFIER});", line):
            nets[declaration[1]] = number
        elif iface_names and (iface := re.fullmatch(rf"(?:{_WRAPPER_IDENTIFIER}|\))\s+({_WRAPPER_IDENTIFIER})\s*\(\)\s*;", line)):
            if iface[1] in iface_names:
                lines[f"interface:{iface[1]}"] = number
        elif assignment := re.match(rf"assign ({_WRAPPER_IDENTIFIER})\s*=", line):
            lines[f"assignment:{assignment[1]}"] = number
            if f"TOP:{assignment[1]}" in project.concats:
                lines[f"concat:TOP:{assignment[1]}"] = number
        elif match := _INSTANCE_HEADER.fullmatch(line):
            instance = match[1]
            if instance in project.instances:
                lines[f"ip:{instance}"] = number
        elif line == ");":
            instance = ""
        elif instance and (match := re.match(rf"\.({_WRAPPER_IDENTIFIER})\s+\(", line)):
            lines[f"port:{instance}.{match[1]}"] = number
            lines[f"pin:{instance}.{match[1]}"] = number
            if f"{instance}.{match[1]}" in project.concats:
                lines[f"concat:{instance}.{match[1]}"] = number
    for net in project.nets.values():
        alias = named.get(net.net_id, "")
        number = nets.get(alias) or lines.get(f"top_port:{alias}")
        if number:
            lines[f"net:{net.net_name}"] = number
    for binding in project.interface_bindings.values():
        if f"interface:{binding.instance_name}" not in lines:
            if number := lines.get(f"top_port:{binding.instance_name}"):
                lines[f"interface:{binding.instance_name}"] = number
    return lines


def load_rtl_preview(project, source_file, rtl_files, *, include_paths, defines, warnings):
    """Use the original source and its syntax locations for an imported RTL preview."""
    path = Path(source_file).resolve()
    top = project.settings.top_module_name
    manager, trees, _, _ = _read_sources(rtl_files, include_paths, defines)
    compilation = _compile(trees, [top])
    root = next(instance for instance in compilation.getRoot().topInstances if instance.name == top)
    lines = {}

    def mark(location, *keys):
        if _path_at(manager, location) == str(path):
            lines.update(dict.fromkeys(keys, _line_at(manager, location)))

    mark(root.definition.syntax.header.getFirstToken().location, "top")
    for port in root.body.portList:
        if port.name in project.top_ports:
            mark(port.location, f"top_port:{port.name}", f"port:TOP:{port.name}")

    net_names = {net.net_name for net in project.nets.values()}
    for symbol in root.body:
        if isinstance(symbol, ast.InstanceSymbol) and symbol.name in project.instances:
            mark(symbol.location, f"ip:{symbol.name}")
            positional = iter(symbol.body.portList)
            for binding in symbol.syntax.connections:
                if isinstance(binding, syntax.NamedPortConnectionSyntax):
                    name = binding.name.valueText
                elif isinstance(binding, (syntax.OrderedPortConnectionSyntax, syntax.EmptyPortConnectionSyntax)):
                    port = next(positional, None)
                    if port is None or isinstance(binding, syntax.EmptyPortConnectionSyntax):
                        continue
                    name = port.name
                else:
                    continue
                ref = make_inst_ref(symbol.name, name)
                mark(binding.getFirstToken().location, f"pin:{ref}", f"port:{ref}")
                if ref in project.concats:
                    mark(binding.getFirstToken().location, f"concat:{ref}")
        elif isinstance(symbol, (ast.NetSymbol, ast.VariableSymbol)) and symbol.name in net_names:
            mark(symbol.location, f"net:{symbol.name}")
        elif isinstance(symbol, ast.ContinuousAssignSymbol):
            left = symbol.assignment.left
            if isinstance(left, ast.NamedValueExpression) and left.symbol.name in project.top_ports:
                mark(symbol.syntax.getFirstToken().location, f"assignment:{left.symbol.name}")
                if f"TOP:{left.symbol.name}" in project.concats:
                    mark(symbol.syntax.getFirstToken().location, f"concat:TOP:{left.symbol.name}")
    return LoadedSpec(project, None, {}, lines, read_project_text(path), warnings, rtl_path=path)


def promote_top_port(project, endpoint, name=None):
    is_top, owner, pin_name = parse_endpoint_ref(endpoint)
    pin = project.get_endpoint(endpoint)
    if is_top or pin is None or not pin.type_ok:
        raise ValueError(f"Expected a resolved instance port: {endpoint!r}")
    engine = project.connection_engine
    net = None
    if pin.direction == PortDirection.OUTPUT:
        net = project.find_net_by_driver(endpoint)
    elif pin.direction == PortDirection.INOUT:
        net = engine._find_inout_net(endpoint)
    reusable = net.net_id if net is not None else None
    if name is None:
        plain = pin_name if re.fullmatch(_WRAPPER_IDENTIFIER, pin_name) else sanitize_identifier(pin_name)
        qualified = f"{owner}_{plain}"
        names = chain((plain, qualified), (f"{qualified}_{index}" for index in count(2)))
        name = next(item for item in names if _editor_name_available(project, item, ignore_net_id=reusable))
    project._require_name(name, ignore_net_id=reusable)
    ref = make_top_ref(name)
    with project.transaction("Promote instance port"):
        reuse_net_name = net is not None and name == net.net_name
        if reuse_net_name:
            # The existing net and its new port will share the same wrapper signal.
            net.net_name = ""
        project.add_top_port(name, pin.direction, width=pin.width, range=pin.range,
                             data_type=pin.data_type, signed=pin.signed)
        engine.clear_tie_off(endpoint)
        if pin.direction == PortDirection.OUTPUT:
            engine.connect(endpoint, ref)
        else:
            engine.connect(ref, endpoint)
        if reuse_net_name:
            net.net_name = name
    return name


def rename_top_port(project, old_name, new_name):
    if old_name not in project.top_ports:
        raise ValueError(f"Unknown top port: {old_name!r}")
    if not re.fullmatch(_WRAPPER_IDENTIFIER, new_name) or new_name in VERILOG_KEYWORDS:
        raise ValueError(f"Invalid Verilog identifier: {new_name!r}")
    if old_name == new_name:
        return
    old_ref = make_top_ref(old_name)
    alias = next((net for net in project.nets.values() if net.net_name == old_name and old_ref in (
        net.driver, *net.sinks, *net.inout_members,
    )), None)
    with project.transaction("Rename top port"):
        project.edit_top_port(old_name, new_name)
        if alias is not None and is_valid_identifier(new_name):
            project.connection_engine.rename_net(alias.net_id, new_name)
        for waiver in list(project.waivers.values()):
            if waiver.instance == "TOP" and waiver.port == old_name:
                project.remove_waiver(waiver.waiver_id)
                project.add_waiver(Waiver(waiver.rule_id, "TOP", new_name, waiver.reason))


def reconcile_wrapper(project, imported):
    """Apply the imported graph while retaining the document's catalog and waivers."""
    for name, port in imported.top_ports.items():
        prior = project.top_ports.get(name)
        if prior is not None:
            port.description = prior.description
    if isinstance(project, _StitchProject):
        project.instance_packages = {
            name: package for name, package in project.instance_packages.items()
            if name in imported.instances and imported.instances[name].module_name == project.ip_packages[package].top_module
        }
    project.modules = {**imported.modules, **project.modules}
    project.top_ports = imported.top_ports
    project.instances = imported.instances
    project.connections = imported.connections
    project.nets = imported.nets
    project.tie_offs = imported.tie_offs
    project.concats = imported.concats


def load_stitch_yaml(path: str | Path, *, text_override: str | None = None) -> LoadedSpec:
    path = Path(path).resolve() if text_override is None else Path(os.path.abspath(path))
    text = read_project_text(path) if text_override is None else text_override
    if is_legacy_text(path, text):
        project = _load_legacy(path, text, text_override is None)
        lines, warnings = {}, []
    else:
        project, lines, warnings = _load_yaml(text, path)
    code = render_wrapper(project)
    return LoadedSpec(project, path, lines, _wrapper_lines(project, code), code, warnings,
                      lossless=getattr(project, "lossless", True))


def _relative(base, path):
    return Path(os.path.relpath(Path(path).resolve(), Path(base).resolve())).as_posix()


def _source_value(project, package, base):
    source = getattr(project, "package_sources", {}).get(package.ip_name)
    if source is None:
        source = package.filelist_path or package.rtl_files
    if isinstance(source, str):
        return _relative(base, source)
    files = [_relative(base, item) for item in source]
    return files[0] if len(files) == 1 else files


def _default_ip_name(source, top):
    if isinstance(source, str):
        path = Path(source)
        if path.suffix.lower() == ".f":
            return path.parent.name if path.stem == "filelist" else path.stem
        if path.suffix.lower() not in (".v", ".sv", ".xml"):
            return path.name
    return top


def _port_row(port):
    row = {"name": port.port_name, "dir": str(port.direction), "width": port.width}
    if port.range and port.range != (f"[{port.width - 1}:0]" if port.width > 1 else ""):
        row["range"] = port.range
    if port.data_type not in ("wire", "logic"):
        row["data_type"] = port.data_type
    if port.signed:
        row["signed"] = True
    if port.description:
        row["description"] = port.description
    return row


def _clock_kind(ref):
    pin = re.split(r"[.:]", ref)[-1]
    for patterns, kind in (
        ((*CLOCK_PATTERNS, r"(^|_)(sys_clk|clk_in|clk_out|sclk|mclk|hclk|aclk)(_|$)"), "clk"),
        ((*RESET_PATTERNS, r"(^|_)(a?s?p?h?rst_?n?|presetn|reset_?n?)(_|$)"), "rst"),
    ):
        if any(re.search(pattern, pin, re.IGNORECASE) for pattern in patterns):
            return kind
    return ""


def _connect_rows(project):
    rows = {}
    first = {}
    counts = {}
    for conn in project.connections.values():
        first.setdefault(conn.net_id, conn)
        counts[conn.net_id] = counts.get(conn.net_id, 0) + 1
    # Reproduce the engine's default names in connection order, retaining an
    # explicit name only when it changes the generated net.
    shadow = Project()
    shadow.instances = project.instances
    shadow.top_ports = project.top_ports
    explicit = {}
    for net_id, conn in first.items():
        net = project.nets[net_id]
        suggest = suggest_inout_net_name if net.net_type == NetType.INOUT else suggest_net_name
        if net.net_name != suggest(shadow, conn.source, conn.destination):
            explicit[net_id] = net.net_name
        shadow.nets[net_id] = net
    for conn in project.connections.values():
        inout = project.nets[conn.net_id].net_type == NetType.INOUT
        kind = "inout" if inout else "pin"
        if not inout and counts[conn.net_id] > 1 and conn.width_mapping == WidthMapping.FULL:
            kind = _clock_kind(conn.source) or _clock_kind(conn.destination) or "pin"
        separator = "<->" if inout else "->"
        row = {kind: f"{conn.source} {separator} {conn.destination}"}
        if conn.width_mapping != WidthMapping.FULL:
            row["mapping"] = str(conn.width_mapping)
        if conn.mapping_msb is not None:
            row["msb"] = conn.mapping_msb
        if conn.mapping_lsb is not None:
            row["lsb"] = conn.mapping_lsb
        if conn.mapping_custom:
            row["pad"] = conn.mapping_custom
        if conn.invert:
            row["invert"] = True
        name = explicit.get(conn.net_id)
        if name is not None and (name not in project.top_ports or make_top_ref(name) in (conn.source, conn.destination)):
            # A wrapper port becomes a legal net alias when its own connection is added.
            row["net"] = name
        rows[(conn.source, conn.destination)] = row
    rows.update({(ref,): {"tie": f"{ref} = {value}"} for ref, value in project.tie_offs.items()})
    return rows


def _sections(project, base):
    packages = project.ip_packages
    assigned = {}
    associations = getattr(project, "instance_packages", {})
    for instance in project.instances.values():
        package = packages.get(associations.get(instance.instance_name))
        if package is None:
            package = next((item for item in packages.values() if item.top_module == instance.module_name), None)
        if package is not None:
            assigned[instance.instance_name] = package
    declared = (packages.keys() - {package.ip_name for package in assigned.values()}) | (
        getattr(project, "declared_packages", set()) & packages.keys()
    )
    catalog = {
        name: {"from": _source_value(project, package, base), "top": package.top_module}
        for name, package in packages.items() if name in declared
    }
    ips = {}
    files = project.ordered_rtl_files()
    represented = {path for package in packages.values() for path in package.rtl_files}
    for name, instance in project.instances.items():
        module = project.modules.get(instance.module_name)
        package = assigned.get(name)
        if package is not None and package.ip_name in declared:
            row = {"package": package.ip_name}
        elif package is not None:
            source = _source_value(project, package, base)
            row = {"from": source, "top": instance.module_name}
            if package.ip_name != _default_ip_name(source, instance.module_name):
                row["package"] = package.ip_name
        else:
            if module is None or not module.source_file:
                raise ValueError(f"No RTL source for module {instance.module_name!r}")
            use_files = files if module.dependencies or module.package_dependencies else [module.source_file]
            use_files = use_files or [module.source_file]
            represented.update(use_files)
            paths = [_relative(base, path) for path in use_files]
            row = {"from": paths[0] if len(paths) == 1 else paths, "top": instance.module_name}
        if instance.parameter_overrides:
            row["params"] = dict(instance.parameter_overrides)
        ips[name] = row
    return {
        "sources": {path: _relative(base, path) for path in files if path not in represented},
        "packages": catalog,
        "ips": ips,
        "top_ports": {port.port_name: _port_row(port) for port in project.top_ports.values()},
        "connect": _connect_rows(project),
        "interfaces": {
            (binding.source, binding.destination): {
                "type": binding.interface_type,
                "name": binding.instance_name,
                "source": binding.source,
                "destination": binding.destination,
                "source_modport": binding.source_modport,
                "destination_modport": binding.destination_modport,
                **({"params": dict(binding.params)} if binding.params else {}),
            }
            for binding in project.interface_bindings.values()
        } or None,
        "concats": {
            target: {"target": target, "sources": binding.sources,
                     **({"comment": binding.comment} if binding.comment else {})}
            for target, binding in project.concats.items()
        } or None,
        "waivers": {
            **{
                f"FLOATING_OUTPUT|{owner}|{port}": {
                    "rule": "FLOATING_OUTPUT", "instance": owner, "port": port, "reason": INTENTIONAL_NC_REASON,
                }
                for ref in sorted(getattr(project, "floating_outputs", ()))
                for is_top, owner, port in (parse_endpoint_ref(ref),) if not is_top
            },
            **{
                waiver.waiver_id: {"rule": waiver.rule_id, "instance": waiver.instance, "port": waiver.port,
                                   "reason": waiver.reason}
                for waiver in project.waivers.values()
            },
        },
        "layout": getattr(project, "saved_positions", None),
        "regions": {
            region["id"]: {"id": region["id"], "label": region["label"], "nodes": list(region["nodes"])}
            for region in getattr(project, "regions", ())
        } or None,
        "bus_templates": {
            tpl.name: _bus_template_row(tpl) for tpl in getattr(project, "bus_templates", ())
        } or None,
        "naming": (
            _naming_row(project.naming_convention)
            if getattr(project, "naming_convention", None) is not None
            else None
        ),
    }


def _scalar(value, *, rule=False):
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, list):
        return "[" + ", ".join(_scalar(item) for item in value) + "]"
    value = str(value)
    if (not value or value != value.strip() or value.endswith(":") or value[0] in "-?:,[]{}#&*!|>'\"%@`"
            or re.search(r"[:#]\s|[\r\n\t]|\s#", value)
            or (not rule and any(char in value for char in "[],{}"))):
        return json.dumps(value, ensure_ascii=False)
    return value


def _groups(rows):
    groups = {}
    ordered = []
    for row in rows:
        kind = next(iter(row))
        if kind in ("clk", "rst") and "mapping" not in row:
            source, target = row[kind].split(" -> ", 1)
            fields = {key: value for key, value in row.items() if key != kind}
            key = (kind, source, tuple(fields.items()))
            if key not in groups:
                groups[key] = []
                ordered.append(key)
            groups[key].append(target)
        else:
            ordered.append(row)
    for item in ordered:
        if isinstance(item, tuple):
            kind, source, fields = item
            targets = groups[item]
            target = "[" + ", ".join(targets) + "]" if len(targets) > 1 else targets[0]
            yield {kind: f"{source} -> {target}", **dict(fields)}
        else:
            yield item


def _finish_group(group):
    kind, source, fields, targets = group
    target = "[" + ", ".join(targets) + "]" if len(targets) > 1 else targets[0]
    return {kind: f"{source} -> {target}", **fields}


def _render_entries(section, entries):
    if section in ("packages", "ips"):
        for name, fields in entries.items():
            yield f"  {_scalar(name)}:"
            for key, value in fields.items():
                if key == "params":
                    yield "    params:"
                    for param, override in value.items():
                        yield f"      {_scalar(param)}: {_scalar(override)}"
                else:
                    yield f"    {key}: {_scalar(value)}"
    elif section == "layout":
        for name, position in entries.items():
            x, y = (_scalar(position[axis]) for axis in ("x", "y"))
            yield f"  {_scalar(name)}: {{ x: {x}, y: {y} }}"
    elif section == "naming":
        for key, value in entries.items():
            yield f"  {_scalar(key)}: {_scalar(value)}"
    elif section == "bus_templates":
        for row in entries.values():
            for index, (key, value) in enumerate(row.items()):
                prefix = "  - " if index == 0 else "    "
                if key == "members" and isinstance(value, list):
                    yield f"{prefix}members:"
                    for member in value:
                        for m_idx, (m_key, m_val) in enumerate(member.items()):
                            m_prefix = "      - " if m_idx == 0 else "        "
                            yield f"{m_prefix}{m_key}: {_scalar(m_val)}"
                else:
                    yield f"{prefix}{key}: {_scalar(value)}"
    elif section in ("sources", "float"):
        yield from (f"  - {_scalar(value)}" for value in entries.values())
    else:
        rows = _groups(entries.values()) if section == "connect" else entries.values()
        for row in rows:
            for index, (key, value) in enumerate(row.items()):
                prefix = "  - " if index == 0 else "    "
                if isinstance(value, dict):
                    yield f"{prefix}{key}:"
                    for sub_key, sub_value in value.items():
                        yield f"      {_scalar(sub_key)}: {_scalar(sub_value)}"
                else:
                    yield f"{prefix}{key}: {_scalar(value, rule=section == 'connect' and index == 0)}"


def _render_section(section, entries):
    if not entries:
        empty = "{}" if section in ("ips", "packages", "layout", "naming") else "[]"
        return [f"{section}: {empty}"]
    return [f"{section}:", *_render_entries(section, entries)]


def dump_stitch_yaml(project: Project, *, base_dir: Path | None = None) -> str:
    base = Path(base_dir or (project.path.parent if project.path else Path.cwd())).resolve()
    settings = project.settings
    language = "sv" if settings.wrapper_language == "systemverilog" else settings.wrapper_language
    rows = [
        f"top: {_scalar(settings.top_module_name)}", f"language: {language}",
        f"ansi: {_scalar(settings.ansi_style)}", f"output: {_scalar(_relative(base, wrapper_path(project, base_dir=base)))}",
    ]
    if not getattr(project, "lossless", True):
        rows.append("partial_import: true")
    if original_rtl := getattr(project, "original_rtl", ""):
        rows.append(f"original_rtl: {_scalar(_relative(base, original_rtl))}")
    if manifests := getattr(project, "input_manifests", []):
        rows.append(f"input_manifests: {_scalar([_relative(base, path) for path in manifests])}")
    for key, values in (
        ("include_paths", [_relative(base, path) for path in getattr(project, "document_includes", settings.include_paths)]),
        ("defines", getattr(project, "document_defines", settings.defines)),
    ):
        if values:
            rows.append(f"{key}: {_scalar(values)}")
    for key, entries in _sections(project, base).items():
        if entries is not None and (entries or key not in ("packages", "sources")):
            rows.extend(["", *_render_section(key, entries)])
    return "\n".join(rows) + "\n"


def snapshot_spec(project):
    """Capture editable declarative rows before an RPC mutates the project."""
    return _sections(project, project.path.parent.resolve())


def is_legacy_text(path, text):
    return Path(path).suffix.lower() in (".rtlis", ".ldrit") and text.lstrip().startswith("{")


def _dump_legacy(project, path):
    data = project.to_dict()
    Project._normalize_paths(data, path.parent, for_save=True)
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def _original_entries(doc, section, loaded, original):
    if section in ("ips", "packages", "layout", "naming"):
        for name, node in doc.map(section).items():
            yield node, [name]
    elif section == "bus_templates":
        for node in doc.sequence(section):
            yield node, [node.plain()["name"]]
    elif section == "sources":
        for node in doc.sequence(section):
            yield node, [_resolve(loaded.yaml_path.parent, node.plain())]
    elif section == "float":
        for node in doc.sequence(section):
            yield node, [node.plain()]
    elif section == "concats":
        for node in doc.sequence(section):
            yield node, [node.value["target"].plain()]
    elif section == "interfaces":
        for node in doc.sequence(section):
            row = node.plain()
            yield node, [(row["source"], row["destination"])]
    elif section == "regions":
        for node in doc.sequence(section):
            yield node, [node.plain()["id"]]
    elif section == "connect":
        by_line = {}
        for key in original:
            mark = f"conn:{key[0]}->{key[1]}" if len(key) == 2 else f"tie:{key[0]}"
            by_line.setdefault(loaded.line_map[mark], []).append(key)
        for node in doc.sequence(section):
            yield node, by_line.get(node.line, [])
    else:
        for node in doc.sequence(section):
            row = node.plain()
            key = row["name"] if section == "top_ports" else "|".join((
                row["rule"], row.get("instance", "*"), row.get("port", "*"),
            ))
            yield node, [key]


def _preserve_comments(old, new):
    comments = []
    for row in old:
        if (index := next((i for i, char in _outside(row) if char == "#"), None)) is not None:
            comments.append((not row[:index].strip(), row[index:].rstrip(), row[:index].rstrip()))
    for standalone, comment, prefix in comments:
        if new and not standalone and prefix == old[0][:len(prefix)] and "#" not in new[0]:
            new[0] += "  " + comment
        else:
            indent = len(old[0]) - len(old[0].lstrip()) if old else 0
            new.append(" " * indent + comment)
    return new


def edit_layout(text, positions, *, clear=False):
    """Return a YAML layout patch and the source-line range it replaces."""
    doc = _Document(text)
    header = doc.root.get("layout")
    current = layout_positions({key: node.plain() for key, node in doc.map("layout").items()}, from_yaml=True)
    updated = {} if clear else {**current, **positions}
    if (clear and header is None) or (not clear and updated == current):
        return text, updated, len(doc.rows), 0
    newline = "\r\n" if "\r\n" in text else "\n"
    start, end = (header.line - 1, header.end) if header else (len(doc.rows), len(doc.rows))
    rows = _render_section("layout", updated) if updated else []
    if header:
        rows = _preserve_comments(doc.rows[start:end], rows)
    elif start:
        rows.insert(0, "")
    if rows and start and not doc.rows[start - 1].endswith(("\n", "\r")):
        doc.rows[start - 1] += newline
    doc.rows[start:end] = [line + newline for line in rows]
    return "".join(doc.rows), updated, end, len(rows) - (end - start)


def edit_regions(text, regions):
    """Return a YAML regions patch and the source-line range it replaces."""
    doc = _Document(text)
    header = doc.root.get("regions")
    current = normalize_regions([_mapping(node) for node in doc.sequence("regions")]) if header else []
    updated = normalize_regions(regions)
    if (not updated and header is None) or updated == current:
        return text, updated, len(doc.rows), 0
    newline = "\r\n" if "\r\n" in text else "\n"
    start, end = (header.line - 1, header.end) if header else (len(doc.rows), len(doc.rows))
    entries = {region["id"]: region for region in updated}
    rows = _render_section("regions", entries) if entries else []
    if header:
        rows = _preserve_comments(doc.rows[start:end], rows)
    elif start:
        rows.insert(0, "")
    if rows and start and not doc.rows[start - 1].endswith(("\n", "\r")):
        doc.rows[start - 1] += newline
    doc.rows[start:end] = [line + newline for line in rows]
    return "".join(doc.rows), updated, end, len(rows) - (end - start)


def edit_stitch_yaml(loaded, text, before, *, reelaborated_instance=None, renamed_instance=None):
    """Apply semantic row changes while retaining untouched YAML text verbatim."""
    if is_legacy_text(loaded.yaml_path, text):
        return _dump_legacy(loaded.project, loaded.yaml_path)
    doc = _Document(text)
    after = snapshot_spec(loaded.project)
    expanded_lines = set()
    prior_ip = before["ips"].get(reelaborated_instance)
    current_ip = after["ips"].get(renamed_instance or reelaborated_instance)
    if prior_ip is not None and current_ip is not None and prior_ip.get("params") != current_ip.get("params"):
        # Replaying a bus shorthand against changed widths can silently drop
        # existing bindings or add new ones. Keep the current endpoints explicit.
        prefix = f"{reelaborated_instance}."
        expanded_lines = {
            node.line for node, keys in _original_entries(doc, "connect", loaded, before["connect"])
            if "bus" in node.value and any(ref.startswith(prefix) for key in keys for ref in key)
        }
    if floats := doc.sequence("float"):
        # Keep shorthand rows in their original section while diffing the same waivers.
        before = {**before, "waivers": before["waivers"].copy(), "float": {}}
        after["float"] = {}
        explicit = {keys[0] for _, keys in _original_entries(doc, "waivers", loaded, before["waivers"])}
        for ref in dict.fromkeys(node.plain() for node in floats):
            key = _float_waiver(ref).waiver_id
            before["float"][ref] = ref
            if before["waivers"].get(key) == after["waivers"].get(key) and key in after["waivers"]:
                after["float"][ref] = ref
                if key not in explicit:
                    after["waivers"].pop(key, None)
            if key not in explicit:
                before["waivers"].pop(key, None)
    edits = []
    for section, original in before.items():
        current = after[section]
        reorder = section in ("bus_templates", "naming") and original != current
        if section == "top_ports":
            existing_order = [key for key in original if key in current]
            appended_order = [key for key in current if key not in original]
            reorder = existing_order + appended_order != list(current)
        expanded = expanded_lines if section == "connect" else ()
        if original == current and not reorder and not expanded:
            continue
        header = doc.root.get(section)
        if current is None:
            if header is None:
                continue
            start, end = header.line - 1, header.end
            edits.append((start, end, _preserve_comments(doc.rows[start:end], [])))
            continue
        if header is None:
            edits.append((len(doc.rows), len(doc.rows), ["", *_render_section(section, current)]))
            continue
        entries = list(_original_entries(doc, section, loaded, original))
        if reorder or not entries or any(node.line == header.line for node, _ in entries):
            start, end = header.line - 1, header.end
            replacement = _preserve_comments(doc.rows[start:end], _render_section(section, current))
            edits.append((start, end, replacement))
            continue
        claimed = set()
        for node, keys in entries:
            claimed.update(keys)
            if node.line not in expanded and all(key in current and original.get(key) == current[key] for key in keys):
                continue
            retained = {key: current[key] for key in keys if key in current}
            start, end = node.line - 1, node.end
            old = doc.rows[start:end]
            indent = len(old[0]) - len(old[0].lstrip())
            replacement = [" " * indent + line[2:] for line in _render_entries(section, retained)]
            edits.append((start, end, _preserve_comments(old, replacement)))
        additions = {key: value for key, value in current.items() if key not in claimed}
        if additions:
            old = doc.rows[entries[0][0].line - 1]
            indent = len(old) - len(old.lstrip())
            additions = [" " * indent + line[2:] for line in _render_entries(section, additions)]
            edits.append((header.end, header.end, additions))
    newline = "\r\n" if "\r\n" in text else "\n"
    for start, end, replacement in sorted(reversed(edits), key=lambda edit: edit[:2], reverse=True):
        if replacement and start and not doc.rows[start - 1].endswith(("\n", "\r")):
            doc.rows[start - 1] += newline
        doc.rows[start:end] = [line + newline for line in replacement]
    return "".join(doc.rows)
