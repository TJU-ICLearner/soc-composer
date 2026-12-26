"""IEEE 1685 IP-XACT XML exporter (1685-2014 ipxact: and 1685-2009 spirit:)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Literal, Sequence

from rtl_studio.core.models import (
    ModuleDefinition,
    ParameterInfo,
    PortDirection,
    PortInfo,
    TopPort,
    parse_endpoint_ref,
)
from rtl_studio.core.naming import recognize_interfaces, signal_name
from rtl_studio.core.project import Project
from rtl_studio.core.smart_wiring import detect_bus_groups
from rtl_studio.parser.ipxact import (
    IPXACT_2009_NS,
    IPXACT_2014_NS,
    IpxactBusInterface,
    IpxactVlnv,
)

XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"

ET.register_namespace("ipxact", IPXACT_2014_NS)
ET.register_namespace("spirit", IPXACT_2009_NS)
ET.register_namespace("xsi", XSI_NS)

_SCHEMA_LOCATIONS = {
    "1685-2014": f"{IPXACT_2014_NS} {IPXACT_2014_NS}/index.xsd",
    "1685-2009": f"{IPXACT_2009_NS} {IPXACT_2009_NS}/index.xsd",
}
_SCHEMA_NAMESPACES = {
    "1685-2014": IPXACT_2014_NS,
    "1685-2009": IPXACT_2009_NS,
}
_DIR_TO_IPXACT = {
    PortDirection.INPUT: "in",
    PortDirection.OUTPUT: "out",
    PortDirection.INOUT: "inout",
}
_RANGE_RE = re.compile(r"\[\s*([+-]?\d+)\s*:\s*([+-]?\d+)\s*\]")

_PROTOCOL_VLNVS: dict[str, tuple[IpxactVlnv, IpxactVlnv]] = {
    "axi4": (
        IpxactVlnv("amba.com", "AMBA4", "AXI4", "r0p0_0"),
        IpxactVlnv("amba.com", "AMBA4", "AXI4_rtl", "r0p0_0"),
    ),
    "axi-lite": (
        IpxactVlnv("amba.com", "AMBA4", "AXI4Lite", "r0p0_0"),
        IpxactVlnv("amba.com", "AMBA4", "AXI4Lite_rtl", "r0p0_0"),
    ),
    "axi": (
        IpxactVlnv("amba.com", "AMBA4", "AXI4", "r0p0_0"),
        IpxactVlnv("amba.com", "AMBA4", "AXI4_rtl", "r0p0_0"),
    ),
    "axi-stream": (
        IpxactVlnv("amba.com", "AMBA4", "AXI4Stream", "r0p0_0"),
        IpxactVlnv("amba.com", "AMBA4", "AXI4Stream_rtl", "r0p0_0"),
    ),
    "apb": (
        IpxactVlnv("amba.com", "AMBA4", "APB4", "r0p0_0"),
        IpxactVlnv("amba.com", "AMBA4", "APB4_rtl", "r0p0_0"),
    ),
    "ahb": (
        IpxactVlnv("amba.com", "AMBA3", "AHBLite", "r2p0_0"),
        IpxactVlnv("amba.com", "AMBA3", "AHBLite_rtl", "r2p0_0"),
    ),
    "wishbone": (
        IpxactVlnv("opencores.org", "bus", "wishbone", "b4"),
        IpxactVlnv("opencores.org", "bus", "wishbone_rtl", "b4"),
    ),
    "sram": (
        IpxactVlnv("soc.composer", "bus", "sram", "1.0"),
        IpxactVlnv("soc.composer", "bus", "sram_rtl", "1.0"),
    ),
    "fifo": (
        IpxactVlnv("soc.composer", "bus", "fifo", "1.0"),
        IpxactVlnv("soc.composer", "bus", "fifo_rtl", "1.0"),
    ),
    "valid-ready": (
        IpxactVlnv("soc.composer", "bus", "valid_ready", "1.0"),
        IpxactVlnv("soc.composer", "bus", "valid_ready_rtl", "1.0"),
    ),
}

_AXIS_FORWARD = frozenset({"tvalid", "tdata", "tstrb", "tkeep", "tlast", "tid", "tdest", "tuser"})
_AXIS_REVERSE = frozenset({"tready"})
_AXIS_ALL = _AXIS_FORWARD | _AXIS_REVERSE


def _vlnv_for_protocol(protocol: str) -> tuple[IpxactVlnv, IpxactVlnv]:
    key = protocol.lower()
    if key in _PROTOCOL_VLNVS:
        return _PROTOCOL_VLNVS[key]
    clean = re.sub(r"[^A-Za-z0-9_]+", "_", key).strip("_") or "generic"
    return (
        IpxactVlnv("soc.composer", "bus", clean, "1.0"),
        IpxactVlnv("soc.composer", "bus", f"{clean}_rtl", "1.0"),
    )


def _invert_top_role(role: str) -> str:
    """Convert internal-canvas TOP role to external component IP-XACT mode."""
    if role == "master":
        return "slave"
    if role == "slave":
        return "master"
    return "system"


def _unique_name(base: str, used: set[str]) -> str:
    candidate = base
    idx = 2
    while candidate in used:
        candidate = f"{base}_{idx}"
        idx += 1
    used.add(candidate)
    return candidate


def _unique_port_maps(pairs: Sequence[tuple[str, str]]) -> dict[str, str]:
    port_maps: dict[str, str] = {}
    used: set[str] = set()
    for stem, physical in pairs:
        logical = _unique_name(stem.upper(), used)
        port_maps[logical] = physical
    return port_maps


def _detect_axis_interfaces(
    ports: Sequence[TopPort | PortInfo],
    claimed_port_names: set[str],
    used_iface_names: set[str],
) -> list[IpxactBusInterface]:
    """Detect standard AXI4-Stream bundles (tvalid/tready/tdata/...) on unclaimed ports."""
    buckets: dict[str, list[tuple[str, TopPort | PortInfo]]] = defaultdict(list)
    for port in ports:
        if port.port_name in claimed_port_names:
            continue
        label = signal_name(port.port_name)
        offsets = (0, *(match.end() for match in re.finditer("_", label)))
        for offset in offsets:
            stem = label[offset:]
            if stem in _AXIS_ALL:
                buckets[label[:offset]].append((stem, port))
                break

    interfaces: list[IpxactBusInterface] = []
    bus_vlnv, abs_vlnv = _vlnv_for_protocol("axi-stream")
    for prefix in sorted(buckets):
        members = buckets[prefix]
        stems = {stem for stem, _ in members}
        if "tvalid" not in stems or len(stems) < 2:
            continue
        votes: set[bool] = set()
        for stem, port in members:
            if port.direction == PortDirection.INOUT:
                continue
            is_output = port.direction == PortDirection.OUTPUT
            votes.add(is_output == (stem in _AXIS_FORWARD))
        mode = "master" if votes == {True} else "slave" if votes == {False} else "system"
        base_name = prefix.rstrip("_") or f"axis_{mode}"
        iface_name = _unique_name(base_name, used_iface_names)
        pairs = sorted(((stem, port.port_name) for stem, port in members), key=lambda item: (item[0], item[1]))
        interfaces.append(IpxactBusInterface(
            name=iface_name,
            bus_type=bus_vlnv,
            abstraction_type=abs_vlnv,
            mode=mode,
            port_maps=_unique_port_maps(pairs),
        ))
        claimed_port_names.update(port.port_name for _, port in members)
    return interfaces


def _infer_project_bus_interfaces(project: Project) -> list[IpxactBusInterface]:
    groups = [group for group in detect_bus_groups(project) if group["owner"] == "TOP"]
    interfaces: list[IpxactBusInterface] = []
    claimed: set[str] = set()
    used_names: set[str] = set()

    for group in groups:
        protocol = group["protocol"]
        mode = _invert_top_role(group["role"])
        prefix = group["prefix"].rstrip("_")
        base_name = prefix or (f"{protocol}_{mode}" if mode in ("master", "slave") else protocol)
        iface_name = _unique_name(base_name, used_names)
        bus_vlnv, abs_vlnv = _vlnv_for_protocol(protocol)
        pairs: list[tuple[str, str]] = []
        for member in group["members"]:
            _, _, phys_port = parse_endpoint_ref(member["endpoint"])
            pairs.append((member["stem"], phys_port))
            claimed.add(phys_port)
        interfaces.append(IpxactBusInterface(
            name=iface_name,
            bus_type=bus_vlnv,
            abstraction_type=abs_vlnv,
            mode=mode,
            port_maps=_unique_port_maps(pairs),
        ))

    interfaces.extend(_detect_axis_interfaces(list(project.top_ports.values()), claimed, used_names))
    return interfaces


def _infer_module_bus_interfaces(module: ModuleDefinition) -> list[IpxactBusInterface]:
    owner = module.module_name or "module"
    port_map = {f"{owner}.{port.port_name}": port for port in module.ports}
    groups = recognize_interfaces(port_map)
    interfaces: list[IpxactBusInterface] = []
    claimed: set[str] = set()
    used_names: set[str] = set()

    for group in groups:
        protocol = group.protocol
        mode = group.role if group.role in ("master", "slave") else "system"
        prefix = group.prefix.rstrip("_")
        base_name = prefix or (f"{protocol}_{mode}" if mode in ("master", "slave") else protocol)
        iface_name = _unique_name(base_name, used_names)
        bus_vlnv, abs_vlnv = _vlnv_for_protocol(protocol)
        pairs: list[tuple[str, str]] = []
        for member in group.members:
            _, _, phys_port = parse_endpoint_ref(member.endpoint)
            pairs.append((member.stem, phys_port))
            claimed.add(phys_port)
        interfaces.append(IpxactBusInterface(
            name=iface_name,
            bus_type=bus_vlnv,
            abstraction_type=abs_vlnv,
            mode=mode,
            port_maps=_unique_port_maps(pairs),
        ))

    interfaces.extend(_detect_axis_interfaces(module.ports, claimed, used_names))
    return interfaces


def _qname(ns: str, local: str) -> str:
    return f"{{{ns}}}{local}"


def _sub(parent: ET.Element, ns: str, local: str, text: str | None = None, attrib: dict[str, str] | None = None) -> ET.Element:
    elem = ET.SubElement(parent, _qname(ns, local), attrib or {})
    if text is not None:
        elem.text = text
    return elem


def _vlnv_attrs(vlnv: IpxactVlnv, ns: str, schema_version: str) -> dict[str, str]:
    if schema_version == "1685-2009":
        return {
            _qname(ns, "vendor"): vlnv.vendor,
            _qname(ns, "library"): vlnv.library,
            _qname(ns, "name"): vlnv.name,
            _qname(ns, "version"): vlnv.version,
        }
    return {
        "vendor": vlnv.vendor,
        "library": vlnv.library,
        "name": vlnv.name,
        "version": vlnv.version,
    }


def _port_vector_bounds(port: TopPort | PortInfo) -> list[tuple[int, int]]:
    """Return list of (left, right) bounds to emit, or [] for a 1-bit scalar."""
    if port.range:
        matches = list(_RANGE_RE.finditer(port.range))
        if matches and "".join(m.group(0) for m in matches).replace(" ", "") == port.range.replace(" ", ""):
            bounds = [(int(m.group(1)), int(m.group(2))) for m in matches]
            if len(bounds) == 1 and bounds[0] == (0, 0) and (port.width is None or port.width == 1):
                return []
            return bounds
    width = port.width if port.width is not None and port.width > 0 else 1
    if width > 1:
        return [(width - 1, 0)]
    return []


def _language_metadata(language: str, file_path: str | None = None) -> tuple[str, str, str]:
    """Return (ipxact_language, env_identifier, file_type) for Verilog/SystemVerilog."""
    suffix = Path(file_path).suffix.lower() if file_path else ""
    lang = (language or "verilog").lower()
    is_sv = suffix in (".sv", ".svh") or (not suffix and lang in ("sv", "systemverilog"))
    if is_sv:
        return "systemVerilog", ":systemVerilog:", "systemVerilogSource"
    return "verilog", ":verilog:", "verilogSource"


def _param_value_str(param: ParameterInfo) -> str:
    if param.default_value:
        return str(param.default_value)
    if param.value_int is not None:
        return str(param.value_int)
    return "0"


def _append_port_maps(parent: ET.Element, ns: str, port_maps: dict[str, str]) -> None:
    if not port_maps:
        return
    maps_elem = _sub(parent, ns, "portMaps")
    for logical, physical in port_maps.items():
        pm = _sub(maps_elem, ns, "portMap")
        lp = _sub(pm, ns, "logicalPort")
        _sub(lp, ns, "name", logical)
        pp = _sub(pm, ns, "physicalPort")
        _sub(pp, ns, "name", physical)


def _append_bus_interfaces(
    root: ET.Element,
    ns: str,
    schema_version: str,
    interfaces: Sequence[IpxactBusInterface],
) -> None:
    if not interfaces:
        return
    container = _sub(root, ns, "busInterfaces")
    for iface in interfaces:
        bi = _sub(container, ns, "busInterface")
        _sub(bi, ns, "name", iface.name)
        _sub(bi, ns, "busType", attrib=_vlnv_attrs(iface.bus_type, ns, schema_version))
        mode_tag = iface.mode if iface.mode in ("master", "slave", "mirroredMaster", "mirroredSlave", "system") else "system"
        if schema_version == "1685-2014":
            if iface.abstraction_type is not None or iface.port_maps:
                abs_types = _sub(bi, ns, "abstractionTypes")
                abs_type = _sub(abs_types, ns, "abstractionType")
                if iface.abstraction_type is not None:
                    _sub(abs_type, ns, "abstractionRef", attrib=_vlnv_attrs(iface.abstraction_type, ns, schema_version))
                _append_port_maps(abs_type, ns, iface.port_maps)
            _sub(bi, ns, mode_tag)
        else:
            if iface.abstraction_type is not None:
                _sub(bi, ns, "abstractionType", attrib=_vlnv_attrs(iface.abstraction_type, ns, schema_version))
            _sub(bi, ns, mode_tag)
            _append_port_maps(bi, ns, iface.port_maps)


def _build_component_xml(
    *,
    vlnv: IpxactVlnv,
    model_name: str,
    ports: Sequence[TopPort | PortInfo],
    parameters: Sequence[ParameterInfo],
    bus_interfaces: Sequence[IpxactBusInterface],
    rtl_files: Sequence[tuple[str, str]],
    language: str,
    schema_version: Literal["1685-2014", "1685-2009"],
    description: str,
) -> str:
    if schema_version not in _SCHEMA_NAMESPACES:
        raise ValueError(f"Unsupported IP-XACT schema_version: {schema_version!r}")

    ns = _SCHEMA_NAMESPACES[schema_version]
    root = ET.Element(
        _qname(ns, "component"),
        {_qname(XSI_NS, "schemaLocation"): _SCHEMA_LOCATIONS[schema_version]},
    )

    _sub(root, ns, "vendor", vlnv.vendor)
    _sub(root, ns, "library", vlnv.library)
    _sub(root, ns, "name", vlnv.name)
    _sub(root, ns, "version", vlnv.version)

    _append_bus_interfaces(root, ns, schema_version, bus_interfaces)

    ipxact_lang, env_id, _ = _language_metadata(language, rtl_files[0][0] if rtl_files else None)
    model = _sub(root, ns, "model")
    views = _sub(model, ns, "views")
    view = _sub(views, ns, "view")
    _sub(view, ns, "name", "rtl")
    _sub(view, ns, "envIdentifier", env_id)
    if schema_version == "1685-2014":
        _sub(view, ns, "componentInstantiationRef", "rtl_inst")
        _sub(view, ns, "modelName", model_name)
        insts = _sub(model, ns, "instantiations")
        comp_inst = _sub(insts, ns, "componentInstantiation")
        _sub(comp_inst, ns, "name", "rtl_inst")
        _sub(comp_inst, ns, "language", ipxact_lang)
        _sub(comp_inst, ns, "moduleName", model_name)
        if parameters:
            mod_params = _sub(comp_inst, ns, "moduleParameters")
            for param in parameters:
                mp = _sub(mod_params, ns, "moduleParameter", attrib={"parameterId": param.name})
                _sub(mp, ns, "name", param.name)
                _sub(mp, ns, "value", _param_value_str(param))
        if rtl_files:
            fs_ref = _sub(comp_inst, ns, "fileSetRef")
            _sub(fs_ref, ns, "localName", "rtl_sources")
    else:
        _sub(view, ns, "language", ipxact_lang)
        _sub(view, ns, "modelName", model_name)
        if rtl_files:
            fs_ref = _sub(view, ns, "fileSetRef")
            _sub(fs_ref, ns, "localName", "rtl_sources")

    ports_elem = _sub(model, ns, "ports")
    for port in ports:
        port_elem = _sub(ports_elem, ns, "port")
        _sub(port_elem, ns, "name", port.port_name)
        wire = _sub(port_elem, ns, "wire")
        _sub(wire, ns, "direction", _DIR_TO_IPXACT[port.direction])
        bounds = _port_vector_bounds(port)
        if bounds:
            if schema_version == "1685-2014":
                vectors_elem = _sub(wire, ns, "vectors")
                for left, right in bounds:
                    vec = _sub(vectors_elem, ns, "vector")
                    _sub(vec, ns, "left", str(left))
                    _sub(vec, ns, "right", str(right))
            else:
                for left, right in bounds:
                    vec = _sub(wire, ns, "vector")
                    _sub(vec, ns, "left", str(left))
                    _sub(vec, ns, "right", str(right))
        if port.data_type:
            type_defs = _sub(wire, ns, "wireTypeDefs")
            type_def = _sub(type_defs, ns, "wireTypeDef")
            _sub(type_def, ns, "typeName", port.data_type)

    if schema_version == "1685-2009" and parameters:
        model_params = _sub(model, ns, "modelParameters")
        for param in parameters:
            mp = _sub(model_params, ns, "modelParameter", attrib={_qname(ns, "id"): param.name})
            _sub(mp, ns, "name", param.name)
            _sub(mp, ns, "value", _param_value_str(param))

    if rtl_files:
        file_sets = _sub(root, ns, "fileSets")
        file_set = _sub(file_sets, ns, "fileSet")
        _sub(file_set, ns, "name", "rtl_sources")
        for file_path, file_type in rtl_files:
            file_elem = _sub(file_set, ns, "file")
            _sub(file_elem, ns, "name", file_path)
            _sub(file_elem, ns, "fileType", file_type)

    if description:
        _sub(root, ns, "description", description)

    if parameters:
        params_elem = _sub(root, ns, "parameters")
        for param in parameters:
            attrib = {"parameterId": param.name} if schema_version == "1685-2014" else {_qname(ns, "id"): param.name}
            p_elem = _sub(params_elem, ns, "parameter", attrib=attrib)
            _sub(p_elem, ns, "name", param.name)
            _sub(p_elem, ns, "value", _param_value_str(param))

    ET.indent(root, space="  ")
    body = ET.tostring(root, encoding="unicode")
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{body}\n'


def export_project_ipxact(
    project: Project,
    *,
    vendor: str = "soc.composer",
    library: str = "soc",
    version: str = "1.0",
    schema_version: Literal["1685-2014", "1685-2009"] = "1685-2014",
    wrapper_file: str | None = None,
    description: str = "",
) -> str:
    """Export a SoC Composer Project top-level wrapper as IEEE 1685 IP-XACT XML."""
    top_name = getattr(project, "top_module_name", None) or project.settings.top_module_name
    language = getattr(project, "hdl_lang", None) or project.settings.wrapper_language
    _, _, default_file_type = _language_metadata(language, wrapper_file)
    if wrapper_file:
        rtl_path = str(wrapper_file)
        _, _, file_type = _language_metadata(language, rtl_path)
    else:
        ext = ".sv" if default_file_type == "systemVerilogSource" else ".v"
        rtl_path = f"{top_name}{ext}"
        file_type = default_file_type

    ordered_ports = sorted(project.top_ports.values(), key=lambda item: (item.order, item.port_name))
    top_parameters = list(getattr(project, "top_parameters", []) or [])
    bus_interfaces = _infer_project_bus_interfaces(project)
    effective_desc = description or f"SoC Composer project {project.project_name} ({top_name})"

    return _build_component_xml(
        vlnv=IpxactVlnv(vendor=vendor, library=library, name=top_name, version=version),
        model_name=top_name,
        ports=ordered_ports,
        parameters=top_parameters,
        bus_interfaces=bus_interfaces,
        rtl_files=[(rtl_path, file_type)],
        language=language,
        schema_version=schema_version,
        description=effective_desc,
    )


def write_project_ipxact(
    project: Project,
    output_path: str | Path,
    **kwargs,
) -> Path:
    """Export a Project to IEEE 1685 IP-XACT XML and write it to disk."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    xml_text = export_project_ipxact(project, **kwargs)
    target.write_text(xml_text, encoding="utf-8")
    return target


def export_module_ipxact(
    module: ModuleDefinition,
    *,
    vendor: str = "soc.composer",
    library: str = "ip",
    version: str = "1.0",
    schema_version: Literal["1685-2014", "1685-2009"] = "1685-2014",
    description: str = "",
) -> str:
    """Export a single rtl_studio ModuleDefinition as IEEE 1685 IP-XACT XML."""
    source_file = module.source_file or ""
    language = "sv" if source_file.lower().endswith((".sv", ".svh")) else "verilog"
    rtl_files: list[tuple[str, str]] = []
    if source_file:
        _, _, file_type = _language_metadata(language, source_file)
        rtl_files.append((source_file, file_type))

    bus_interfaces = _infer_module_bus_interfaces(module)
    return _build_component_xml(
        vlnv=IpxactVlnv(vendor=vendor, library=library, name=module.module_name, version=version),
        model_name=module.module_name,
        ports=module.ports,
        parameters=module.parameters,
        bus_interfaces=bus_interfaces,
        rtl_files=rtl_files,
        language=language,
        schema_version=schema_version,
        description=description,
    )
