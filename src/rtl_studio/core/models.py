"""Serializable domain objects for integration projects."""

from dataclasses import asdict, dataclass, field, fields
from enum import StrEnum
from typing import Self


class PortDirection(StrEnum):
    INPUT = "INPUT"
    OUTPUT = "OUTPUT"
    INOUT = "INOUT"


class PortTypeStatus(StrEnum):
    OK = "OK"
    UNKNOWN = "UNKNOWN"
    UNRESOLVED_TYPE = "UNRESOLVED_TYPE"
    UNSUPPORTED_TYPE = "UNSUPPORTED_TYPE"
    UNSUPPORTED_INTERFACE = "UNSUPPORTED_INTERFACE"


class ModuleParseStatus(StrEnum):
    OK = "OK"
    WARN = "WARN"
    PARTIAL = "PARTIAL"
    ERROR = "ERROR"


class InstanceStatus(StrEnum):
    OK = "OK"
    ERROR = "ERROR"


class NetType(StrEnum):
    NORMAL = "NORMAL"
    INOUT = "INOUT"


class NetStatus(StrEnum):
    OK = "OK"
    UNDRIVEN = "UNDRIVEN"
    FLOATING = "FLOATING"
    CONFLICT = "CONFLICT"
    STALE = "STALE"
    UNKNOWN = "UNKNOWN"


class ConnectionType(StrEnum):
    OUTPUT_TO_INPUT = "OUTPUT_TO_INPUT"
    TOP_INPUT_TO_INPUT = "TOP_INPUT_TO_INPUT"
    OUTPUT_TO_TOP_OUTPUT = "OUTPUT_TO_TOP_OUTPUT"
    INOUT_TO_INOUT = "INOUT_TO_INOUT"
    TOP_INOUT_TO_INOUT = "TOP_INOUT_TO_INOUT"


class ConnectionStatus(StrEnum):
    OK = "OK"
    STALE = "STALE"


class WidthMapping(StrEnum):
    FULL = "FULL"
    EXTEND_ZERO = "EXTEND_ZERO"
    EXTEND_SIGN = "EXTEND_SIGN"
    EXTEND_CUSTOM = "EXTEND_CUSTOM"
    TRUNCATE = "TRUNCATE"
    PART_SELECT = "PART_SELECT"
    BIT_SELECT = "BIT_SELECT"


DESCRIPTIONS = {
    WidthMapping.FULL: "Connect all bits",
    WidthMapping.EXTEND_ZERO: "Extend with zeros",
    WidthMapping.EXTEND_SIGN: "Extend with copies of the sign bit",
    WidthMapping.EXTEND_CUSTOM: "Extend with a custom bit pattern",
    WidthMapping.TRUNCATE: "Keep the least significant bits",
    WidthMapping.PART_SELECT: "Select a contiguous range of bits",
    WidthMapping.BIT_SELECT: "Select a single bit",
}
WidthMapping.DESCRIPTIONS = DESCRIPTIONS


def _known_enum(enum_type, value):
    token = str(value).upper()
    return enum_type(token) if token in enum_type else value


class _Serializable:
    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Self:
        return cls(**{item.name: data[item.name] for item in fields(cls) if item.name in data})


@dataclass
class ParameterInfo(_Serializable):
    name: str
    default_value: str = ""
    value_int: int | None = None
    source_line: int = 0
    has_default: bool = True
    overridable: bool = True
    declaration: str = ""


class _PortRange:
    @property
    def effective_range(self) -> str:
        return self.range or (f"[{self.width - 1}:0]" if self.width and self.width > 1 else "")


@dataclass
class PortInfo(_Serializable, _PortRange):
    port_name: str
    direction: PortDirection
    width: int | None = None
    range: str = ""
    data_type: str = "logic"
    signed: bool = False
    declaration_order: int = 0
    source_line: int = 0
    type_status: PortTypeStatus = PortTypeStatus.OK
    type_reason: str = ""
    canonical_type: str = ""
    is_ansi: bool = True
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        self.direction = PortDirection(self.direction.upper())
        self.type_status = PortTypeStatus(self.type_status.upper())

    @property
    def type_ok(self) -> bool:
        return self.type_status == PortTypeStatus.OK and self.width is not None and self.width > 0


@dataclass
class ModuleDefinition(_Serializable):
    module_name: str
    source_file: str = ""
    source_line: int = 0
    parameters: list[ParameterInfo] = field(default_factory=list)
    ports: list[PortInfo] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    parse_status: ModuleParseStatus = ModuleParseStatus.OK
    parse_messages: list[str] = field(default_factory=list)
    is_ansi: bool = True
    package_dependencies: list[str] = field(default_factory=list)
    source_mtime: float = 0.0
    source_hash: str = ""
    has_inout: bool = False
    has_unknown_types: bool = False

    def __post_init__(self):
        self.parse_status = _known_enum(ModuleParseStatus, self.parse_status)

    def unknown_parameter_overrides(self, overrides) -> list[str]:
        allowed = {parameter.name for parameter in self.parameters if parameter.overridable}
        return sorted(overrides.keys() - allowed)

    @classmethod
    def from_dict(cls, data: dict) -> Self:
        return super().from_dict({
            **data,
            "parameters": [ParameterInfo.from_dict(item) for item in data.get("parameters", [])],
            "ports": [PortInfo.from_dict(item) for item in data.get("ports", [])],
        })


@dataclass
class InstanceDefinition(_Serializable):
    instance_name: str
    module_name: str
    parameter_overrides: dict[str, str] = field(default_factory=dict)
    resolved_ports: list[PortInfo] = field(default_factory=list)
    status: InstanceStatus = InstanceStatus.OK
    status_message: str = ""

    def __post_init__(self):
        self.status = _known_enum(InstanceStatus, self.status)

    @classmethod
    def from_dict(cls, data: dict) -> Self:
        return super().from_dict({
            **data,
            "resolved_ports": [PortInfo.from_dict(item) for item in data.get("resolved_ports", [])],
        })


@dataclass
class TopPort(_Serializable, _PortRange):
    port_name: str
    direction: PortDirection
    width: int = 1
    range: str = ""
    data_type: str = "logic"
    signed: bool = False
    order: int = 0
    description: str = ""

    def __post_init__(self):
        self.direction = PortDirection(self.direction.upper())

    @property
    def type_ok(self) -> bool:
        return self.width is not None and self.width > 0


@dataclass
class Net(_Serializable):
    net_id: str
    net_name: str
    width: int = 1
    data_type: str = "logic"
    signed: bool = False
    driver: str | None = None
    sinks: list[str] = field(default_factory=list)
    net_type: NetType = NetType.NORMAL
    status: NetStatus = NetStatus.OK
    inout_members: list[str] = field(default_factory=list)

    def __post_init__(self):
        net_type = str(self.net_type).upper()
        self.net_type = NetType(net_type) if net_type in NetType else NetType.NORMAL
        self.status = _known_enum(NetStatus, self.status)


@dataclass
class Connection(_Serializable):
    conn_id: str
    source: str
    destination: str
    net_id: str
    width_mapping: WidthMapping = WidthMapping.FULL
    mapping_msb: int | None = None
    mapping_lsb: int | None = None
    mapping_custom: str = ""
    connection_type: ConnectionType = ConnectionType.OUTPUT_TO_INPUT
    status: ConnectionStatus = ConnectionStatus.OK
    status_message: str = ""
    invert: bool = False

    def __post_init__(self):
        self.width_mapping = _known_enum(WidthMapping, self.width_mapping)
        self.connection_type = _known_enum(ConnectionType, self.connection_type)
        self.status = _known_enum(ConnectionStatus, self.status)


@dataclass
class ConcatBinding(_Serializable):
    target: str
    sources: list[str]
    comment: str = ""


@dataclass
class InterfaceBinding(_Serializable):
    binding_id: str
    interface_type: str
    instance_name: str
    source: str
    destination: str
    source_modport: str = ""
    destination_modport: str = ""
    params: dict[str, str] = field(default_factory=dict)


@dataclass
class Waiver(_Serializable):
    rule_id: str
    instance: str = "*"
    port: str = "*"
    reason: str = ""
    waiver_id: str = ""

    def __post_init__(self):
        self.instance = self.instance or "*"
        self.port = self.port or "*"
        if not self.waiver_id:
            self.waiver_id = f"{self.rule_id}|{self.instance}|{self.port}"


@dataclass
class ProjectSettings(_Serializable):
    rtl_files: list[str] = field(default_factory=list)
    include_paths: list[str] = field(default_factory=list)
    defines: list[str] = field(default_factory=list)
    file_order: list[str] = field(default_factory=list)
    top_module_name: str = "top_wrapper"
    wrapper_language: str = "verilog"
    ansi_style: bool = True
    output_dir: str = ""
    generator_options: dict = field(default_factory=lambda: {
        "emit_header": True,
        "include_drc_status": True,
    })
    gui_state: dict = field(default_factory=dict)
    filelists: list[str] = field(default_factory=list)


@dataclass
class IpPackage(_Serializable):
    ip_name: str
    source_kind: str
    filelist_path: str = ""
    rtl_files: list[str] = field(default_factory=list)
    include_paths: list[str] = field(default_factory=list)
    defines: list[str] = field(default_factory=list)
    top_module: str = ""
    candidate_tops: list[str] = field(default_factory=list)
    module_names: list[str] = field(default_factory=list)
    internal_modules: list[str] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)


def make_inst_ref(inst: str, port: str) -> str:
    return f"{inst}.{port}"


def make_top_ref(port: str) -> str:
    return f"TOP:{port}"


def parse_endpoint_ref(ref: str) -> tuple[bool, str, str]:
    if ref.startswith("TOP:") and ref[4:]:
        return True, "TOP", ref[4:]
    owner, separator, port = ref.partition(".")
    if not separator or not owner or not port:
        raise ValueError(f"Invalid endpoint reference: {ref!r}")
    return False, owner, port
