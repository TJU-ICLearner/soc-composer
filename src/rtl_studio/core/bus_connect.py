"""Plan and apply signal-by-signal connections between two bus bundles."""

import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field

from .models import Connection, PortDirection, WidthMapping
from .project import Project
from .smart_wiring import allowed_width_mappings


@dataclass(frozen=True)
class BusConnectionMatch:
    source: str
    target: str


@dataclass(frozen=True)
class BusWidthMismatch(BusConnectionMatch):
    source_width: int
    target_width: int
    allowed_mappings: list[WidthMapping]


@dataclass
class BusConnectionPlan:
    matched: list[BusConnectionMatch] = field(default_factory=list)
    width_mismatches: list[BusWidthMismatch] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)


_BUS_PREFIXES = re.compile(r"^(?:(?:[ms][0-9]*|apb[345]?|axi(?:3|4(?:_?lite)?)?|sram|mem|fifo|uart|spi|dma)_)+")
_AXI_CHANNEL = re.compile(
    r"^(aw|ar|w|r|b)_(?=(?:id|addr|len|size|burst|lock|cache|prot|qos|region|user|data|strb|last|resp|valid|ready)$)",
)
_STEM_ALIASES = {
    "clock": "clk", "aclk": "clk", "hclk": "clk", "pclk": "clk", "sys_clk": "clk",
    "reset": "rst", "areset": "rst", "hreset": "rst", "preset": "rst",
    "reset_n": "rst_n", "resetn": "rst_n", "rstn": "rst_n",
    "areset_n": "rst_n", "aresetn": "rst_n", "hreset_n": "rst_n", "hresetn": "rst_n",
    "preset_n": "rst_n", "presetn": "rst_n",
    "arst_n": "rst_n", "srst_n": "rst_n", "sys_rst_n": "rst_n",
    "wren": "wr_en", "rden": "rd_en",
}


def _signal_groups(project, refs):
    groups = defaultdict(list)
    for ref in sorted(set(refs)):
        port = project.get_endpoint(ref)
        if port is None or not port.type_ok or port.direction == PortDirection.INOUT:
            continue
        stem = _BUS_PREFIXES.sub("", port.port_name.lower())
        stem = _AXI_CHANNEL.sub(r"\1", stem)
        groups[_STEM_ALIASES.get(stem, stem)].append(ref)
    return groups


def plan_bus_connection(
    project: Project, source_endpoints: Sequence[str], target_endpoints: Sequence[str], *, replace_existing: bool = False,
) -> BusConnectionPlan:
    """Match unambiguous stems across bundles and orient each pair by its drivers."""
    engine = project.connection_engine
    source_groups = _signal_groups(project, source_endpoints)
    target_groups = _signal_groups(project, target_endpoints)
    candidates = {}
    for stem in sorted(source_groups.keys() & target_groups.keys()):
        for left in source_groups[stem]:
            for right in target_groups[stem]:
                if left == right:
                    continue
                if engine.connection_type(left, right) is not None:
                    source, target = left, right
                elif engine.connection_type(right, left) is not None:
                    source, target = right, left
                else:
                    continue
                driver, receiver = project.get_endpoint(source), project.get_endpoint(target)
                if driver.width != receiver.width:
                    candidates[source, target] = BusWidthMismatch(
                        source, target, driver.width, receiver.width, allowed_width_mappings(driver, receiver),
                    )
                elif engine.validate(source, target, replace_existing=replace_existing).ok:
                    candidates[source, target] = BusConnectionMatch(source, target)

    # Duplicate stems can occur when a selection contains multiple channel groups.
    # Require a unique counterpart on both sides before choosing a connection.
    occurrences = Counter(ref for pair in candidates for ref in pair)
    unmatched = set(source_endpoints) | set(target_endpoints)
    plan = BusConnectionPlan()
    for (source, target), match in sorted(candidates.items()):
        if occurrences[source] != 1 or occurrences[target] != 1:
            continue
        if isinstance(match, BusWidthMismatch):
            plan.width_mismatches.append(match)
        else:
            plan.matched.append(match)
        unmatched.difference_update((source, target))
    plan.unmatched = sorted(unmatched)
    return plan


def apply_bus_connection(
    project: Project, plan: BusConnectionPlan, *, replace_existing: bool = False,
) -> list[Connection]:
    """Revalidate against the current project and apply the plan in one edit."""
    with project.transaction("Connect bus bundles"):
        return [
            project.connection_engine.connect(match.source, match.target, replace_existing=replace_existing)
            for match in plan.matched
        ]
