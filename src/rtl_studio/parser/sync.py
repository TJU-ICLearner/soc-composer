"""Detect and apply source changes while retaining the integration graph."""

from copy import deepcopy
from dataclasses import dataclass, field

from rtl_studio.core.models import PortInfo

from .dependency import order_files, project_rtl_files
from .slang_parser import ParseResult, parse_files


@dataclass
class ModulePortDiff:
    added_ports: list[str] = field(default_factory=list)
    removed_ports: list[str] = field(default_factory=list)
    direction_changed_ports: list[str] = field(default_factory=list)
    width_changed_ports: list[str] = field(default_factory=list)
    type_changed_ports: list[str] = field(default_factory=list)

    @property
    def has_changes(self):
        return any((
            self.added_ports, self.removed_ports, self.direction_changed_ports,
            self.width_changed_ports, self.type_changed_ports,
        ))


@dataclass
class SourceDiffReport:
    parse_result: ParseResult
    changed_files: list[str] = field(default_factory=list)
    added_modules: list[str] = field(default_factory=list)
    removed_modules: list[str] = field(default_factory=list)
    changed_modules: list[str] = field(default_factory=list)
    port_diffs: dict[str, ModulePortDiff] = field(default_factory=dict)

    @property
    def has_changes(self):
        return bool(self.changed_files or self.added_modules or self.removed_modules or self.changed_modules)


def _type_signature(port: PortInfo):
    canonical = port.canonical_type.replace(port.range, "") if port.range else port.canonical_type
    return port.data_type, port.signed, port.type_status, canonical


def _port_diff(old_ports, new_ports):
    before = {port.port_name: port for port in old_ports}
    after = {port.port_name: port for port in new_ports}
    diff = ModulePortDiff(
        added_ports=[name for name in after if name not in before],
        removed_ports=[name for name in before if name not in after],
    )
    for name in after.keys() & before.keys():
        old, new = before[name], after[name]
        if old.direction != new.direction:
            diff.direction_changed_ports.append(name)
        if (old.width, old.range) != (new.width, new.range):
            diff.width_changed_ports.append(name)
        if _type_signature(old) != _type_signature(new):
            diff.type_changed_ports.append(name)
    diff.direction_changed_ports.sort()
    diff.width_changed_ports.sort()
    diff.type_changed_ports.sort()
    return diff


def detect_source_changes(project) -> SourceDiffReport:
    files = project_rtl_files(project.settings)
    if not (project.settings.file_order or project.settings.rtl_files):
        files = order_files(dict.fromkeys(module.source_file for module in project.modules.values() if module.source_file))
    parsed = parse_files(files, project.settings.include_paths, project.settings.defines)
    previous = dict(project.source_fingerprints)
    previous.update({
        module.source_file: (module.source_mtime, module.source_hash)
        for module in project.modules.values() if module.source_file and module.source_hash
    })
    report = SourceDiffReport(parsed)
    report.changed_files = [
        path for path in sorted(previous.keys() | parsed.file_fingerprints.keys())
        if previous.get(path) != parsed.file_fingerprints.get(path)
    ]
    report.added_modules = [name for name in parsed.modules if name not in project.modules]
    report.removed_modules = [name for name in project.modules if name not in parsed.modules]
    for name, after in parsed.modules.items():
        before = project.modules.get(name)
        if before is None:
            report.port_diffs[name] = _port_diff([], after.ports)
        else:
            diff = _port_diff(before.ports, after.ports)
            if diff.has_changes:
                report.port_diffs[name] = diff
            if before != after:
                report.changed_modules.append(name)
    for name in report.removed_modules:
        report.port_diffs[name] = _port_diff(project.modules[name].ports, [])
    return report


def apply_source_changes(project, parse_result: ParseResult):
    modules_before = project.modules
    fingerprints_before = project.source_fingerprints
    snapshot = project._capture()
    try:
        project.modules = deepcopy(parse_result.modules)
        project.source_fingerprints = dict(parse_result.file_fingerprints)
        for instance in project.instances.values():
            project._elaborate(instance, force=True)
        project.refresh_connection_states()
    except BaseException:
        project.modules = modules_before
        project.source_fingerprints = fingerprints_before
        project._restore(snapshot)
        raise
    if (
        project.modules != modules_before or project.source_fingerprints != fingerprints_before
        or project._capture() != snapshot
    ):
        project._source_revision += 1
        project.dirty = True
