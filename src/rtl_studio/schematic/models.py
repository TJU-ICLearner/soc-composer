"""Qt-free schematic geometry and connectivity."""

from dataclasses import dataclass, field


@dataclass
class SchematicPin:
    endpoint: str
    owner_id: str
    port_name: str
    direction: str
    width: int | None
    data_type: str
    connected: bool
    tie_off: str = ""
    stale: bool = False
    side: str = "left"
    x: float = 0.0
    y: float = 0.0
    tooltip: str = ""

    @property
    def display_label(self) -> str:
        if self.width is None:
            return f"{self.port_name}[?]"
        if self.width > 1:
            return f"{self.port_name}[{self.width - 1}:0]"
        return self.port_name


@dataclass
class SchematicBlock:
    block_id: str
    title: str
    subtitle: str
    kind: str
    column: int = 0
    x: float = 0.0
    y: float = 0.0
    width: float = 220.0
    height: float = 80.0
    is_error: bool = False
    pins: list[SchematicPin] = field(default_factory=list)


@dataclass
class SchematicWire:
    wire_id: str
    net_id: str
    net_name: str
    source: str
    destination: str
    is_inout: bool = False
    is_stale: bool = False
    mapping_label: str = ""
    is_bundle: bool = False
    bundle_count: int = 1
    bundle_nets: list[str] = field(default_factory=list)
    points: list[tuple[float, float]] = field(default_factory=list)
    color_index: int = 0


@dataclass
class SchematicGraph:
    blocks: list[SchematicBlock]
    wires: list[SchematicWire]
    pins_by_endpoint: dict[str, SchematicPin]
    skipped_connections: int = 0
    bundle_mode: bool = False

    def __post_init__(self):
        # Bundles draw one route while retaining the endpoints and IDs of each net.
        self._bundle_members: dict[str, list[SchematicWire]] = {}

    def _members(self, wire: SchematicWire) -> list[SchematicWire]:
        return self._bundle_members.get(wire.wire_id, [wire])

    def _endpoints_for_nets(self) -> dict[str, set[str]]:
        endpoints: dict[str, set[str]] = {}
        for wire in self.wires:
            for member in self._members(wire):
                endpoints.setdefault(member.net_id, set()).update((member.source, member.destination))
        return endpoints

    def summary(self) -> str:
        summary = (
            f"{len(self.blocks)} block(s) · {len(self.pins_by_endpoint)} pins · "
            f"{len(self.wires)} wire(s) · {len(self._endpoints_for_nets())} net(s)"
        )
        if self.skipped_connections > 0:
            summary += f" · {self.skipped_connections} invalid connection(s) skipped"
        return summary

    def net_peers(self, endpoint: str) -> set[str]:
        peers = set()
        for endpoints in self._endpoints_for_nets().values():
            if endpoint in endpoints:
                peers.update(endpoints)
        return peers - {endpoint}

    def net_wires(self, endpoint: str) -> list[SchematicWire]:
        net_ids = {
            net_id for net_id, endpoints in self._endpoints_for_nets().items() if endpoint in endpoints
        }
        return [wire for wire in self.wires if any(member.net_id in net_ids for member in self._members(wire))]

    def block_ids_for_endpoint(self, endpoint: str) -> set[str]:
        return {
            self.pins_by_endpoint[ref].owner_id
            for ref in self.net_peers(endpoint) | {endpoint}
            if ref in self.pins_by_endpoint
        }
