"""IEEE 1685 IP-XACT XML parser (1685-2009 spirit: and 1685-2014 ipxact:)."""

from __future__ import annotations

import ast
import math
import re
import xml.etree.ElementTree as ET
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path

from rtl_studio.core.models import (
    IpPackage,
    ModuleDefinition,
    ModuleParseStatus,
    ParameterInfo,
    PortDirection,
    PortInfo,
    PortTypeStatus,
)

IPXACT_2014_NS = "http://www.accellera.org/XMLSchema/IPXACT/1685-2014"
IPXACT_2009_NS = "http://www.spiritconsortium.org/XMLSchema/SPIRIT/1685-2009"

_RTL_SUFFIXES = frozenset({".v", ".sv", ".vh", ".svh"})
_RTL_FILE_TYPES = frozenset({
    "verilogsource",
    "verilogsource-95",
    "verilogsource-2001",
    "systemverilogsource",
    "systemverilogsource-3.0",
    "systemverilogsource-3.1",
    "systemverilogsource-3.1a",
})
_VALID_MODES = frozenset({"master", "slave", "mirroredMaster", "mirroredSlave", "system"})
_DIRECTION_MAP = {
    "in": PortDirection.INPUT,
    "input": PortDirection.INPUT,
    "out": PortDirection.OUTPUT,
    "output": PortDirection.OUTPUT,
    "inout": PortDirection.INOUT,
}
_TRANSACTIONAL_INITIATIVE_MAP = {
    "provides": PortDirection.INPUT,
    "requires": PortDirection.OUTPUT,
    "both": PortDirection.INOUT,
    "phantom": PortDirection.INOUT,
}
_VERILOG_BASE_LITERAL = re.compile(
    r"(?i)(?:[0-9_]+)?'s?([bdho])([0-9a-f_]+)\b"
)
_ID_CALL_RE = re.compile(r"\b(?:[A-Za-z_][A-Za-z0-9_]*:)?id\s*\(\s*(['\"])([^'\"]+)\1\s*\)")
_CLOG2_CALL_RE = re.compile(r"\$clog2\b")
_VERILOG_DATA_TYPES = frozenset({"logic", "wire", "reg", "bit", "tri", "uwire", "integer", "int"})
_MAX_EXPONENT = 64


@dataclass(frozen=True)
class IpxactVlnv:
    """IEEE 1685 Vendor-Library-Name-Version identifier."""

    vendor: str
    library: str
    name: str
    version: str

    def as_id(self) -> str:
        return f"{self.vendor}:{self.library}:{self.name}:{self.version}"

    def __str__(self) -> str:
        return self.as_id()


@dataclass
class IpxactBusInterface:
    """Parsed IP-XACT busInterface with logical-to-physical port maps."""

    name: str
    bus_type: IpxactVlnv
    abstraction_type: IpxactVlnv | None = None
    mode: str = "other"
    port_maps: dict[str, str] = field(default_factory=dict)


@dataclass
class IpxactComponent:
    """Parsed IEEE 1685 IP-XACT component description."""

    vlnv: IpxactVlnv
    schema_version: str
    description: str = ""
    model_name: str = ""
    ports: list[PortInfo] = field(default_factory=list)
    parameters: dict[str, str] = field(default_factory=dict)
    bus_interfaces: list[IpxactBusInterface] = field(default_factory=list)
    rtl_files: list[str] = field(default_factory=list)
    source_path: str | None = None
    warnings: list[str] = field(default_factory=list)


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _namespace_uri(tag: str) -> str:
    if tag.startswith("{") and "}" in tag:
        return tag[1 : tag.index("}")]
    return ""


def _child(elem: ET.Element | None, name: str) -> ET.Element | None:
    if elem is None:
        return None
    for child in elem:
        if _local_name(child.tag) == name:
            return child
    return None


def _children(elem: ET.Element | None, name: str) -> list[ET.Element]:
    if elem is None:
        return []
    return [child for child in elem if _local_name(child.tag) == name]


def _find_path(elem: ET.Element | None, *names: str) -> ET.Element | None:
    current = elem
    for name in names:
        current = _child(current, name)
        if current is None:
            return None
    return current


def _text(elem: ET.Element | None, *names: str) -> str:
    target = _find_path(elem, *names) if names else elem
    if target is None or target.text is None:
        return ""
    return target.text.strip()


def _attr(elem: ET.Element | None, name: str) -> str:
    if elem is None:
        return ""
    if name in elem.attrib:
        return elem.attrib[name].strip()
    for key, value in elem.attrib.items():
        if _local_name(key) == name:
            return value.strip()
    return ""


def _vlnv_from_attrs(elem: ET.Element | None) -> IpxactVlnv | None:
    if elem is None:
        return None
    vendor = _attr(elem, "vendor")
    library = _attr(elem, "library")
    name = _attr(elem, "name")
    version = _attr(elem, "version")
    if not any((vendor, library, name, version)):
        return None
    return IpxactVlnv(vendor=vendor, library=library, name=name, version=version)


def _detect_schema_version(root: ET.Element) -> str:
    ns = _namespace_uri(root.tag).lower()
    if "1685-2009" in ns or "spirit" in ns:
        return "1685-2009"
    if "1685-2014" in ns or "ipxact" in ns or "accellera" in ns:
        return "1685-2014"
    # Namespace-agnostic fallback: inspect structural conventions.
    model = _child(root, "model")
    ports = _child(model, "ports")
    for port in _children(ports, "port"):
        wire = _child(port, "wire")
        if _child(wire, "vectors") is not None:
            return "1685-2014"
        if _child(wire, "vector") is not None:
            return "1685-2009"
    return "1685-2014"


def _normalize_verilog_literals(expr: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        base_char = match.group(1).lower()
        digits = match.group(2).replace("_", "")
        base = {"b": 2, "o": 8, "d": 10, "h": 16}[base_char]
        return str(int(digits, base))

    return _VERILOG_BASE_LITERAL.sub(_replace, expr)


def _safe_clog2(value: int) -> int:
    if value <= 0:
        raise ValueError("clog2 requires a positive integer")
    if value == 1:
        return 0
    return math.ceil(math.log2(value))


def _eval_int_expr(
    expr: str,
    params: dict[str, str],
    param_id_map: dict[str, str] | None = None,
    _visiting: frozenset[str] = frozenset(),
) -> int | None:
    """Safely evaluate integer & parameter expressions without using eval()."""
    raw = (expr or "").strip()
    if not raw:
        return None
    id_map = param_id_map or {}

    def _replace_id(match: re.Match[str]) -> str:
        ref_key = match.group(2).strip()
        target_name = id_map.get(ref_key, ref_key)
        return target_name

    normalized = _ID_CALL_RE.sub(_replace_id, raw)
    normalized = _CLOG2_CALL_RE.sub("clog2", normalized)
    normalized = _normalize_verilog_literals(normalized)

    try:
        tree = ast.parse(normalized, mode="eval")
    except SyntaxError:
        return None

    def _eval_node(node: ast.AST) -> int:
        if isinstance(node, ast.Expression):
            return _eval_node(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
            return int(node.value)
        if isinstance(node, ast.Name):
            name = id_map.get(node.id, node.id)
            if name in _visiting or name not in params:
                raise ValueError(f"Unresolved parameter {node.id!r}")
            resolved = _eval_int_expr(params[name], params, id_map, _visiting | {name})
            if resolved is None:
                raise ValueError(f"Non-integer parameter {name!r}")
            return resolved
        if isinstance(node, ast.UnaryOp):
            operand = _eval_node(node.operand)
            if isinstance(node.op, ast.UAdd):
                return +operand
            if isinstance(node.op, ast.USub):
                return -operand
            if isinstance(node.op, ast.Invert):
                return ~operand
            raise ValueError("Unsupported unary operator")
        if isinstance(node, ast.BinOp):
            left = _eval_node(node.left)
            right = _eval_node(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, (ast.FloorDiv, ast.Div)):
                if right == 0:
                    raise ValueError("Division by zero")
                return left // right
            if isinstance(node.op, ast.Mod):
                if right == 0:
                    raise ValueError("Modulo by zero")
                return left % right
            if isinstance(node.op, ast.LShift):
                if right < 0 or right > _MAX_EXPONENT:
                    raise ValueError("Shift out of bounds")
                return left << right
            if isinstance(node.op, ast.RShift):
                if right < 0:
                    raise ValueError("Negative shift")
                return left >> right
            if isinstance(node.op, ast.BitAnd):
                return left & right
            if isinstance(node.op, ast.BitOr):
                return left | right
            if isinstance(node.op, ast.BitXor):
                return left ^ right
            if isinstance(node.op, ast.Pow):
                if right < 0 or right > _MAX_EXPONENT:
                    raise ValueError("Exponent out of bounds")
                return left**right
            raise ValueError("Unsupported binary operator")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            fn = node.func.id.lower()
            args = [_eval_node(arg) for arg in node.args]
            if fn == "clog2" and len(args) == 1:
                return _safe_clog2(args[0])
            if fn == "abs" and len(args) == 1:
                return abs(args[0])
            if fn == "max" and len(args) >= 2:
                return max(args)
            if fn == "min" and len(args) >= 2:
                return min(args)
            raise ValueError(f"Unsupported function {fn!r}")
        raise ValueError(f"Unsupported expression node {type(node).__name__}")

    try:
        return _eval_node(tree)
    except ValueError:
        return None


def _extract_parameters(root: ET.Element) -> tuple[dict[str, str], dict[str, str]]:
    """Collect component parameters, modelParameters, and moduleParameters."""
    params: dict[str, str] = {}
    id_map: dict[str, str] = {}

    def _collect(container: ET.Element | None, item_tag: str) -> None:
        for item in _children(container, item_tag):
            name = _text(item, "name")
            if not name:
                continue
            value = _text(item, "value")
            if name not in params or (not params[name] and value):
                params[name] = value
            id_map[name] = name
            param_id = _attr(item, "parameterId") or _attr(item, "id")
            if param_id:
                id_map[param_id] = name

    _collect(_child(root, "parameters"), "parameter")
    model = _child(root, "model")
    _collect(_child(model, "modelParameters"), "modelParameter")
    for inst in _children(_child(model, "instantiations"), "componentInstantiation"):
        _collect(_child(inst, "moduleParameters"), "moduleParameter")
    return params, id_map


def _extract_model_name(root: ET.Element, fallback: str) -> str:
    model = _child(root, "model")
    views = _children(_child(model, "views"), "view")
    # Prefer views explicitly named RTL / Verilog / SystemVerilog.
    preferred: list[str] = []
    other: list[str] = []
    for view in views:
        view_name = _text(view, "name").lower()
        model_name = _text(view, "modelName")
        if model_name:
            if any(token in view_name for token in ("rtl", "verilog", "sv", "synth")):
                preferred.append(model_name)
            else:
                other.append(model_name)
    if preferred:
        return preferred[0]

    for inst in _children(_child(model, "instantiations"), "componentInstantiation"):
        mod_name = _text(inst, "moduleName")
        if mod_name:
            return mod_name

    if other:
        return other[0]
    return fallback


def _parse_wire_vectors(
    wire: ET.Element,
    port_name: str,
    params: dict[str, str],
    id_map: dict[str, str],
    warnings: list[str],
) -> tuple[int, str, dict]:
    vectors_elem = _child(wire, "vectors")
    vectors = _children(vectors_elem, "vector") if vectors_elem is not None else []
    if not vectors:
        vectors = _children(wire, "vector")
    if not vectors:
        return 1, "", {}

    total_width = 1
    ranges: list[str] = []
    for vector in vectors:
        left_raw = _text(vector, "left")
        right_raw = _text(vector, "right")
        left_val = _eval_int_expr(left_raw, params, id_map)
        right_val = _eval_int_expr(right_raw, params, id_map)
        if left_val is None or right_val is None:
            warnings.append(
                f"Port {port_name!r}: could not resolve vector bounds [{left_raw}:{right_raw}]; falling back to width 1"
            )
            return 1, "", {"raw_range": f"[{left_raw}:{right_raw}]"}
        dim_width = abs(left_val - right_val) + 1
        total_width *= dim_width
        if not (len(vectors) == 1 and dim_width == 1 and left_val == 0 and right_val == 0):
            ranges.append(f"[{left_val}:{right_val}]")
    return total_width, "".join(ranges), {}


def _extract_wire_type(wire: ET.Element) -> tuple[str, dict]:
    type_defs = _child(wire, "wireTypeDefs")
    type_def = _child(type_defs, "wireTypeDef")
    type_name = _text(type_def, "typeName")
    if not type_name:
        return "logic", {}
    lower = type_name.lower()
    if lower in _VERILOG_DATA_TYPES:
        return lower, {}
    return "logic", {"ipxact_type": type_name}


def _parse_ports(
    root: ET.Element,
    params: dict[str, str],
    id_map: dict[str, str],
    warnings: list[str],
) -> list[PortInfo]:
    ports_elem = _find_path(root, "model", "ports")
    result: list[PortInfo] = []
    for order, port_elem in enumerate(_children(ports_elem, "port")):
        port_name = _text(port_elem, "name")
        if not port_name:
            warnings.append(f"Skipping unnamed <port> at index {order}")
            continue

        wire = _child(port_elem, "wire")
        if wire is not None:
            raw_dir = _text(wire, "direction").lower()
            if raw_dir == "phantom":
                warnings.append(f"Port {port_name!r}: skipping phantom wire port")
                continue
            direction = _DIRECTION_MAP.get(raw_dir)
            if direction is None:
                warnings.append(f"Port {port_name!r}: unrecognized wire direction {raw_dir!r}; defaulting to INPUT")
                direction = PortDirection.INPUT
            width, range_str, extra = _parse_wire_vectors(wire, port_name, params, id_map, warnings)
            data_type, type_extra = _extract_wire_type(wire)
            extra.update(type_extra)
            result.append(PortInfo(
                port_name=port_name,
                direction=direction,
                width=width,
                range=range_str,
                data_type=data_type,
                declaration_order=len(result),
                type_status=PortTypeStatus.OK,
                extra=extra,
            ))
            continue

        trans = _child(port_elem, "transactional")
        if trans is not None:
            initiative = _text(trans, "initiative").lower() or "both"
            direction = _TRANSACTIONAL_INITIATIVE_MAP.get(initiative, PortDirection.INOUT)
            bus_width_raw = _text(trans, "busWidth")
            bus_width = _eval_int_expr(bus_width_raw, params, id_map) if bus_width_raw else 1
            width = bus_width if bus_width and bus_width > 0 else 1
            trans_type = _text(_find_path(trans, "transTypeDefs", "transTypeDef"), "typeName")
            warnings.append(
                f"Port {port_name!r}: transactional port (initiative={initiative!r}) imported with limited RTL metadata"
            )
            extra = {"transactional": True, "initiative": initiative}
            if trans_type:
                extra["trans_type"] = trans_type
            result.append(PortInfo(
                port_name=port_name,
                direction=direction,
                width=width,
                range=f"[{width - 1}:0]" if width > 1 else "",
                data_type="logic",
                declaration_order=len(result),
                type_status=PortTypeStatus.UNSUPPORTED_INTERFACE,
                type_reason="IP-XACT transactional port",
                extra=extra,
            ))
            continue

        warnings.append(f"Port {port_name!r}: neither <wire> nor <transactional> element found; skipping")
    return result


def _parse_port_maps(container: ET.Element | None) -> dict[str, str]:
    port_maps: dict[str, str] = {}
    maps_elem = _child(container, "portMaps")
    for pm in _children(maps_elem, "portMap"):
        logical = _text(pm, "logicalPort", "name")
        physical = _text(pm, "physicalPort", "name")
        if logical and physical:
            port_maps[logical] = physical
    return port_maps


def _parse_bus_interfaces(root: ET.Element, warnings: list[str]) -> list[IpxactBusInterface]:
    result: list[IpxactBusInterface] = []
    container = _child(root, "busInterfaces")
    for iface in _children(container, "busInterface"):
        name = _text(iface, "name")
        if not name:
            warnings.append("Skipping unnamed <busInterface>")
            continue
        bus_type = _vlnv_from_attrs(_child(iface, "busType"))
        if bus_type is None:
            warnings.append(f"Bus interface {name!r}: missing <busType> VLNV attributes")
            bus_type = IpxactVlnv("", "", "", "")

        # 2009: direct <abstractionType .../> and <portMaps> under <busInterface>.
        # 2014: <abstractionTypes><abstractionType><abstractionRef .../><portMaps>...</abstractionType></abstractionTypes>.
        abstraction_type = _vlnv_from_attrs(_child(iface, "abstractionType"))
        port_maps = _parse_port_maps(iface)

        abs_types = _child(iface, "abstractionTypes")
        for abs_type_elem in _children(abs_types, "abstractionType"):
            if abstraction_type is None:
                abstraction_type = (
                    _vlnv_from_attrs(_child(abs_type_elem, "abstractionRef"))
                    or _vlnv_from_attrs(abs_type_elem)
                )
            nested_maps = _parse_port_maps(abs_type_elem)
            for logical, physical in nested_maps.items():
                port_maps.setdefault(logical, physical)

        mode = "other"
        for child in iface:
            local = _local_name(child.tag)
            if local in _VALID_MODES:
                mode = local
                break
            if local == "mirroredSystem":
                mode = "system"
                break

        result.append(IpxactBusInterface(
            name=name,
            bus_type=bus_type,
            abstraction_type=abstraction_type,
            mode=mode,
            port_maps=port_maps,
        ))
    return result


def _parse_rtl_files(root: ET.Element, source_path: str | None) -> list[str]:
    base_dir = Path(source_path).resolve().parent if source_path else None
    rtl_files: list[str] = []
    seen: set[str] = set()
    file_sets = _child(root, "fileSets")
    for file_set in _children(file_sets, "fileSet"):
        for file_elem in _children(file_set, "file"):
            raw_name = _text(file_elem, "name")
            if not raw_name:
                continue
            suffix = Path(raw_name).suffix.lower()
            file_types = {_text(ft).lower() for ft in _children(file_elem, "fileType")}
            if suffix not in _RTL_SUFFIXES and not (file_types & _RTL_FILE_TYPES and suffix):
                continue
            if suffix not in _RTL_SUFFIXES:
                continue
            if base_dir is not None:
                candidate = Path(raw_name)
                resolved = str((candidate if candidate.is_absolute() else base_dir / candidate).resolve())
            else:
                resolved = raw_name
            if resolved not in seen:
                seen.add(resolved)
                rtl_files.append(resolved)
    return rtl_files


def parse_ipxact_xml(xml_text: str, source_path: str | None = None) -> IpxactComponent:
    """Parse an IEEE 1685-2009 or 1685-2014 IP-XACT component XML string."""
    if not isinstance(xml_text, str) or not xml_text.strip():
        raise ValueError("Empty IP-XACT XML input")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"Malformed IP-XACT XML: {exc}") from exc

    root_local = _local_name(root.tag)
    if root_local != "component":
        raise ValueError(f"Unsupported IP-XACT root element <{root_local}>; expected <component>")

    schema_version = _detect_schema_version(root)
    vlnv = IpxactVlnv(
        vendor=_text(root, "vendor"),
        library=_text(root, "library"),
        name=_text(root, "name"),
        version=_text(root, "version"),
    )
    warnings: list[str] = []
    if not vlnv.name:
        warnings.append("IP-XACT component is missing <name>")

    description = _text(root, "description")
    parameters, id_map = _extract_parameters(root)
    model_name = _extract_model_name(root, fallback=vlnv.name)
    ports = _parse_ports(root, parameters, id_map, warnings)
    bus_interfaces = _parse_bus_interfaces(root, warnings)
    rtl_files = _parse_rtl_files(root, source_path)

    return IpxactComponent(
        vlnv=vlnv,
        schema_version=schema_version,
        description=description,
        model_name=model_name,
        ports=ports,
        parameters=parameters,
        bus_interfaces=bus_interfaces,
        rtl_files=rtl_files,
        source_path=source_path,
        warnings=warnings,
    )


def parse_ipxact_file(path: str | Path) -> IpxactComponent:
    """Load and parse an IEEE 1685 IP-XACT XML file from disk."""
    resolved = Path(path).resolve()
    xml_text = resolved.read_text(encoding="utf-8")
    return parse_ipxact_xml(xml_text, source_path=str(resolved))


def ipxact_to_module_info(comp: IpxactComponent) -> ModuleDefinition:
    """Convert a parsed IpxactComponent into a real rtl_studio ModuleDefinition."""
    module_name = comp.model_name or comp.vlnv.name
    params: list[ParameterInfo] = []
    for name, value in comp.parameters.items():
        val_int = _eval_int_expr(value, comp.parameters)
        params.append(ParameterInfo(
            name=name,
            default_value=value,
            value_int=val_int,
            has_default=bool(value),
            overridable=True,
        ))
    ports = [deepcopy(port) for port in comp.ports]
    source_file = comp.rtl_files[0] if comp.rtl_files else (comp.source_path or "")
    return ModuleDefinition(
        module_name=module_name,
        source_file=source_file,
        parameters=params,
        ports=ports,
        parse_status=ModuleParseStatus.WARN if comp.warnings else ModuleParseStatus.OK,
        parse_messages=list(comp.warnings),
        has_inout=any(port.direction == PortDirection.INOUT for port in ports),
        has_unknown_types=any(not port.type_ok for port in ports),
    )


def ipxact_to_ip_package(comp: IpxactComponent) -> IpPackage:
    """Convert a parsed IpxactComponent into a real rtl_studio IpPackage."""
    top_module = comp.model_name or comp.vlnv.name
    ip_name = comp.vlnv.name or top_module or "ip"
    return IpPackage(
        ip_name=ip_name,
        source_kind="ipxact",
        filelist_path="",
        rtl_files=list(comp.rtl_files),
        top_module=top_module,
        candidate_tops=[top_module] if top_module else [],
        module_names=[top_module] if top_module else [],
        internal_modules=[],
        diagnostics=list(comp.warnings),
    )
