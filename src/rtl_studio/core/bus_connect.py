"""Plan and apply signal-by-signal connections between two bus bundles."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from .connection_engine import ConnectionIndex
from .models import Connection, WidthMapping
from .project import Project
from .stitch_plan import bus_decisions
from .width_mapping import allowed_width_mappings


@dataclass(frozen=True)
class BusConnectionMatch:
    source: str
    target: str


@dataclass(frozen=True)
class BusWidthMismatch(BusConnectionMatch):
    source_width: int
    target_width: int
    allowed_mappings: list[WidthMapping]


@dataclass(frozen=True)
class BusConflict(BusConnectionMatch):
    reason: str


@dataclass
class BusConnectionPlan:
    matched: list[BusConnectionMatch] = field(default_factory=list)
    width_mismatches: list[BusWidthMismatch] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)
    conflicts: list[BusConflict] = field(default_factory=list)
    already: list[BusConnectionMatch] = field(default_factory=list)

    @property
    def skipped_count(self):
        return len(self.missing) + len(self.extra) + len(self.conflicts) + len(self.already) + len(self.width_mismatches)


def plan_bus_connection(
    project: Project, source_endpoints: Sequence[str], target_endpoints: Sequence[str], *, replace_existing: bool = False,
) -> BusConnectionPlan:
    """Match the same protocol members used by Smart Connect."""
    plan = BusConnectionPlan()
    left, right = set(source_endpoints), set(target_endpoints)
    unused = left | right
    index = ConnectionIndex(project)
    if left & right:
        plan.conflicts = [BusConflict(ref, ref, "Endpoint appears in both bundles") for ref in sorted(left & right)]
        plan.unmatched = sorted(unused)
        return plan
    decisions = bus_decisions(project, index, left, right, replace_existing=replace_existing)
    for decision in sorted(decisions, key=lambda item: (item.row["source"], item.row["target"])):
        row = decision.row
        pair = (row["source"], row["target"])
        if row["status"] == "ready":
            plan.matched.append(BusConnectionMatch(*pair))
        elif row["status"] == "width":
            plan.width_mismatches.append(BusWidthMismatch(
                *pair, row["sourceWidth"], row["targetWidth"], [WidthMapping(value) for value in row["allowedMappings"]],
            ))
        elif row["status"] == "already":
            mappings = (
                allowed_width_mappings(index.ports.get(row["source"]), index.ports.get(row["target"]))
                if row["sourceWidth"] != row["targetWidth"] else []
            )
            if mappings:
                plan.width_mismatches.append(BusWidthMismatch(*pair, row["sourceWidth"], row["targetWidth"], mappings))
            else:
                plan.already.append(BusConnectionMatch(*pair))
        else:
            plan.conflicts.append(BusConflict(*pair, row["reason"]))
        unused.difference_update(pair)
    plan.missing = sorted(unused & left)
    plan.extra = sorted(unused & right)
    # Legacy callers used unmatched as a combined bucket. Preserve it while
    # exposing disjoint categories for reporting.
    plan.unmatched = sorted(unused | {
        ref for item in [*plan.already, *plan.conflicts] for ref in (item.source, item.target)
    })
    return plan


def apply_bus_connection(
    project: Project, plan: BusConnectionPlan, *, replace_existing: bool = False,
) -> list[Connection]:
    """Revalidate against the current project and apply the entire batch."""
    if not plan.matched:
        return []
    index = None if replace_existing else ConnectionIndex(project)
    targets = {match.target for match in plan.matched}
    if len(targets) != len(plan.matched):
        raise ValueError("Ambiguous multiple drivers in bus plan")
    engine = project.connection_engine
    with project.transaction("Connect bus bundles"):
        applied = []
        for match in plan.matched:
            if replace_existing and match.target in project.tie_offs:
                engine.clear_tie_off(match.target)
            applied.append(engine.connect(match.source, match.target, replace_existing=replace_existing, index=index))
    return applied
