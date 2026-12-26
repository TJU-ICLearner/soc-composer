"""Preview imported RTL interface changes and migrate affected project bindings."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from os.path import relpath
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory

from rtl_studio.core.models import (
    ConnectionStatus, InstanceDefinition, InstanceStatus, ModuleDefinition, ModuleParseStatus,
    PortInfo, make_inst_ref, parse_endpoint_ref,
)
from rtl_studio.core.project import Project

from .slang_parser import ParseResult, elaborate_instance, parse_files


@dataclass
class IpPortDiff:
    added_ports: list[dict] = field(default_factory=list)
    removed_ports: list[dict] = field(default_factory=list)
    width_changed_ports: list[dict] = field(default_factory=list)
    direction_changed_ports: list[dict] = field(default_factory=list)
    affected_connections: list[dict] = field(default_factory=list)
    suggested_renames: list[dict] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(self.added_ports or self.removed_ports or self.width_changed_ports or self.direction_changed_ports)


@dataclass
class IpSyncDiffReport:
    """Catalog changes by module, resolved changes by instance, and parser diagnostics."""

    module_diffs: dict[str, IpPortDiff] = field(default_factory=dict)
    instance_diffs: dict[str, IpPortDiff] = field(default_factory=dict)
    diagnostics: list[str] = field(default_factory=list)
    _modules: dict[str, tuple[ModuleDefinition, ModuleDefinition]] = field(default_factory=dict, repr=False)
    _instances: dict[str, tuple[InstanceDefinition, InstanceDefinition]] = field(default_factory=dict, repr=False)
    _fingerprints: dict[str, tuple[float, str]] = field(default_factory=dict, repr=False)

    @property
    def has_changes(self) -> bool:
        return bool(self._modules or any(before != after for before, after in self._instances.values()))


class _SourceOverlay:
    """Stage supplied RTL text without overwriting the original files."""

    def __init__(self, root, base, overrides):
        self.root = Path(root).resolve() if root is not None else None
        self.base = base
        self.overrides = {self.absolute(path): text for path, text in overrides.items()}
        self.originals = {}
        for path in self.overrides:
            self._stage(path)

    def absolute(self, path):
        return (self.base / path).resolve()

    def _shadow(self, path):
        shadow = self.root / path.drive.replace(":", "") / path.relative_to(path.anchor)
        self.originals[str(shadow)] = str(path)
        return shadow

    def _stage(self, path):
        shadow = self._shadow(path)
        if shadow.exists() or (path not in self.overrides and not path.is_file()):
            return False
        shadow.parent.mkdir(parents=True, exist_ok=True)
        if path in self.overrides:
            shadow.write_text(self.overrides[path], encoding="utf-8")
        else:
            copy2(path, shadow)
        return True

    def context(self, files, includes, defines):
        paths = list(dict.fromkeys(self.absolute(path) for path in files))
        include_dirs = list(dict.fromkeys(self.absolute(path) for path in includes))
        if self.root is None:
            return list(map(str, paths)), list(map(str, include_dirs)), defines

        for path in paths:
            self._stage(path)
        include_dirs = list(dict.fromkeys([*include_dirs, *(path.parent for path in paths)]))
        return (
            [str(self._shadow(path)) for path in paths],
            list(map(str, [*(self._shadow(path) for path in include_dirs), *include_dirs])),
            defines,
        )

    def parse(self, context) -> ParseResult:
        parsed = parse_files(*context)
        if self.root is None:
            return parsed
        while True:
            staged = False
            for path in parsed.file_fingerprints.keys() - self.originals.keys():
                # Mirror discovered includes so their relative includes can also resolve overrides.
                staged |= self._stage(Path(path))
            if not staged:
                return parsed
            parsed = parse_files(*context)

    def message(self, message):
        if not message or not self.originals:
            return message
        cwd = Path.cwd()
        for shadow in sorted(self.originals, key=len, reverse=True):
            original = self.originals[shadow]
            message = message.replace(shadow, original)
            if Path(shadow).drive == cwd.drive:
                message = message.replace(relpath(shadow, cwd), original)
        return message

    def fingerprint(self, path, fingerprint):
        original = self.originals.get(path, path)
        mtime, digest = fingerprint
        if Path(original) in self.overrides:
            try:
                mtime = Path(original).stat().st_mtime
            except FileNotFoundError:
                mtime = 0.0
        return original, (mtime, digest)


def _port_record(port: PortInfo) -> dict:
    return {"portName": port.port_name, "direction": port.direction.value, "width": port.width, "range": port.range}


def _suggest_renames(removed, added):
    by_old, by_new = defaultdict(list), defaultdict(list)
    for old in removed:
        for new in added:
            if old["width"] is None or (old["direction"], old["width"]) != (new["direction"], new["width"]):
                continue
            old_name, new_name = old["portName"], new["portName"]
            old_parts, new_parts = old_name.lower().split("_"), new_name.lower().split("_")
            score = SequenceMatcher(None, old_name.lower(), new_name.lower(), autojunk=False).ratio()
            if len(old_parts) > 1 and len(new_parts) > 1 and (
                old_parts[0] == new_parts[0] or old_parts[-1] == new_parts[-1]
            ):
                score = max(score, 0.7)
            if score >= 0.7:
                by_old[old_name].append((score, new_name))
                by_new[new_name].append((score, old_name))

    def best(candidates):
        top_score = max(candidates)[0]
        winners = [item for item in candidates if item[0] == top_score]
        return winners[0] if len(winners) == 1 else (0.0, "")

    matches = []
    for old_name, candidates in by_old.items():
        score, new_name = best(candidates)
        if new_name and best(by_new[new_name])[1] == old_name:
            matches.append({"oldPort": old_name, "newPort": new_name, "confidence": round(score, 3)})
    return matches


def _port_diff(old_ports, new_ports):
    old = {port.port_name: port for port in old_ports}
    new = {port.port_name: port for port in new_ports}
    diff = IpPortDiff(
        added_ports=[_port_record(port) for name, port in new.items() if name not in old],
        removed_ports=[_port_record(port) for name, port in old.items() if name not in new],
    )
    for name, before in old.items():
        after = new.get(name)
        if after is None:
            continue
        if (before.width, before.range) != (after.width, after.range):
            diff.width_changed_ports.append({
                "portName": name, "oldWidth": before.width, "newWidth": after.width,
                "oldRange": before.range, "newRange": after.range,
            })
        if before.direction != after.direction:
            diff.direction_changed_ports.append({
                "portName": name, "oldDirection": before.direction.value, "newDirection": after.direction.value,
            })
    diff.suggested_renames = _suggest_renames(diff.removed_ports, diff.added_ports)
    return diff


def _connection_refs(project):
    by_endpoint = defaultdict(list)

    def add(conn_id, source, target):
        for ref in dict.fromkeys((source, target)):
            by_endpoint[ref].append((conn_id, source, target))

    for connection in project.connections.values():
        add(connection.conn_id, connection.source, connection.destination)
    for binding in project.concats.values():
        for source in dict.fromkeys(binding.sources):
            add(f"concat:{binding.target}", source, binding.target)
    return by_endpoint


def _affected_connections(by_endpoint, owner, diff):
    affected = {}
    for reason, ports in (
        ("removed_port", diff.removed_ports),
        ("width_changed", diff.width_changed_ports),
        ("direction_changed", diff.direction_changed_ports),
    ):
        for port in ports:
            ref = make_inst_ref(owner, port["portName"])
            for conn_id, source, target in by_endpoint.get(ref, ()):
                affected[conn_id, source, target, reason] = {
                    "connId": conn_id, "source": source, "destination": target, "reason": reason,
                }
    return list(affected.values())


def _parse_catalog(project, overlay, report):
    groups = {}
    owners = defaultdict(list)
    for package in project.ip_packages.values():
        names = [name for name in package.module_names if name in project.modules]
        groups[package.ip_name] = (names, overlay.context(package.rtl_files, package.include_paths, package.defines))
        for name in names:
            owners[name].append(package.ip_name)

    loose = [module for name, module in project.modules.items() if name not in owners and module.source_file]
    if loose:
        settings = project.settings
        files = [*project.ordered_rtl_files(), *(module.source_file for module in loose)]
        groups[None] = (
            [module.module_name for module in loose], overlay.context(files, settings.include_paths, settings.defines),
        )

    available = {}
    for group, (names, context) in groups.items():
        parsed = overlay.parse(context)
        report.diagnostics.extend(overlay.message(message) for message in parsed.diagnostics)
        report._fingerprints.update(overlay.fingerprint(path, value) for path, value in parsed.file_fingerprints.items())
        for name in names:
            module = parsed.modules.get(name)
            if module is None:
                report.diagnostics.append(f"Could not find module {name!r} in its RTL sources")
                continue
            if module.parse_status == ModuleParseStatus.ERROR or any(
                ": error:" in message for message in module.parse_messages
            ):
                continue
            module.source_file, (module.source_mtime, module.source_hash) = overlay.fingerprint(
                module.source_file, (module.source_mtime, module.source_hash),
            )
            module.parse_messages = [overlay.message(message) for message in module.parse_messages]
            available[group, name] = module
            before = project.modules[name]
            if (group is None or group == owners[name][0]) and before != module:
                report._modules[name] = (deepcopy(before), module)
                diff = _port_diff(before.ports, module.ports)
                if diff.has_changes:
                    report.module_diffs[name] = diff
    return available, groups, owners


def compute_ip_sync_diff(project: Project, *, file_overrides: Mapping[str, str] | None = None) -> IpSyncDiffReport:
    """Preview interfaces and binding impacts, optionally supplying new file contents by source path."""
    report = IpSyncDiffReport()
    overrides = file_overrides or {}
    base = project.path.parent if project.path is not None else Path.cwd()
    connections = _connection_refs(project)
    with TemporaryDirectory() if overrides else nullcontext() as root:
        overlay = _SourceOverlay(root, base, overrides)
        available, groups, owners = _parse_catalog(project, overlay, report)
        for name, instance in project.instances.items():
            module_name = instance.module_name
            packages = owners[module_name]
            owner = project.instance_packages.get(name, packages[0] if packages else None)
            module = available.get((owner, module_name))
            if module is None:
                continue

            status, message, ports = InstanceStatus.OK, "", module.ports
            if instance.parameter_overrides:
                if len(packages) > 1 and name not in project.instance_packages:
                    status, message = InstanceStatus.ERROR, f"Choose an IP package for module {module_name!r}"
                else:
                    _, context = groups[owner]
                    status, message, ports = elaborate_instance(module_name, instance.parameter_overrides, *context)
                    if not ports:
                        ports = module.ports
            report._instances[name] = (
                deepcopy(instance),
                replace(instance, parameter_overrides=dict(instance.parameter_overrides), resolved_ports=deepcopy(ports),
                        status=status, status_message=overlay.message(message)),
            )
            diff = _port_diff(instance.resolved_ports, ports)
            if diff.has_changes:
                diff.affected_connections = _affected_connections(connections, name, diff)
                report.instance_diffs[name] = diff

    for module_name, diff in report.module_diffs.items():
        rows = {}
        for owner, instance in project.instances.items():
            if instance.module_name == module_name and owner in report.instance_diffs:
                for row in report.instance_diffs[owner].affected_connections:
                    rows[tuple(row.values())] = row
        diff.affected_connections = list(rows.values())
    return report


def _accepted_renames(project, diff, pairs):
    candidates = {}
    for owner, change in diff.instance_diffs.items():
        if owner not in project.instances:
            continue
        for old in change.removed_ports:
            source = make_inst_ref(owner, old["portName"])
            candidates[source] = {
                make_inst_ref(owner, new["portName"]) for new in change.added_ports
                if (old["direction"], old["width"]) == (new["direction"], new["width"])
            }

    ref_mapping = {}
    for old, new in pairs:
        if "." not in old and "." not in new:
            matches = {}
            for source, targets in candidates.items():
                _, owner, port = parse_endpoint_ref(source)
                target = make_inst_ref(owner, new)
                if port == old and target in targets:
                    matches[source] = target
        else:
            matches = {old: new} if new in candidates.get(old, ()) else {}
        if not matches:
            raise ValueError(f"Invalid IP port rename {old!r} -> {new!r}")
        for source, target in matches.items():
            if source in ref_mapping and ref_mapping[source] != target:
                raise ValueError(f"Multiple rename targets for {source}")
            ref_mapping[source] = target
    if len(set(ref_mapping.values())) != len(ref_mapping):
        raise ValueError("IP port renames must have distinct target endpoints")
    return ref_mapping


def apply_ip_sync_migrations(
    project: Project, diff: IpSyncDiffReport, *, accept_renames: Sequence[tuple[str, str]] = (),
) -> dict:
    """Apply a preview and retain stale connections for repair.

    Renames accept old/new endpoint pairs or bare port pairs for matching instances.
    """
    for name, (before, after) in diff._modules.items():
        if project.modules.get(name) not in (before, after):
            raise ValueError(f"Module {name!r} changed since preview. Recompute the IP sync diff.")
    for name, instance in project.instances.items():
        versions = diff._instances.get(name)
        instance_changed = versions is not None and versions[0] != versions[1]
        if (instance_changed or instance.module_name in diff._modules) and (
            versions is None or instance not in versions
        ):
            raise ValueError(f"Instance {name!r} changed since preview. Recompute the IP sync diff.")

    renames = _accepted_renames(project, diff, accept_renames)
    removed = {
        ref for owner, change in diff.instance_diffs.items() if owner in project.instances
        for port in change.removed_ports if (ref := make_inst_ref(owner, port["portName"])) not in renames
    }
    bound = set(_connection_refs(project)) | project.tie_offs.keys() | project.floating_outputs
    for net in project.nets.values():
        bound.update(net.inout_members)
        bound.update(net.sinks)
        if net.driver is not None:
            bound.add(net.driver)
    for source, target in renames.items():
        if source in bound and target in bound:
            raise ValueError(f"Cannot rename {source} to an already bound endpoint {target}")

    modules = {
        name: deepcopy(after) for name, (_, after) in diff._modules.items() if project.modules[name] != after
    }
    instances = {
        name: after for name, (_, after) in diff._instances.items()
        if name in project.instances and project.instances[name] != after
    }
    stale_before = {
        connection.conn_id for connection in project.connections.values() if connection.status == ConnectionStatus.STALE
    }
    summary = {
        "updated_modules": len(modules),
        "updated_instances": len(instances),
        "renamed_connections": sum(
            connection.source in renames or connection.destination in renames for connection in project.connections.values()
        ),
        "removed_concats": 0,
        "stale_connections": 0,
    }

    modules_before, fingerprints_before = project.modules, project.source_fingerprints
    try:
        with project.transaction("Synchronize IP ports"):
            if modules:
                project.modules = {**modules_before, **modules}
            if diff._fingerprints:
                project.source_fingerprints = {**fingerprints_before, **diff._fingerprints}
            for name, after in instances.items():
                # Preserve instance identity for clients holding a placed instance.
                instance = project.instances[name]
                instance.resolved_ports = deepcopy(after.resolved_ports)
                instance.status = after.status
                instance.status_message = after.status_message
            if renames:
                project._rewrite_refs(lambda ref: renames.get(ref, ref))
            for target, binding in list(project.concats.items()):
                if target in removed or removed.intersection(binding.sources):
                    del project.concats[target]
                    summary["removed_concats"] += 1
            for ref in removed:
                project.tie_offs.pop(ref, None)
            project.floating_outputs.difference_update(removed)
            for key, waiver in list(project.waivers.items()):
                ref = make_inst_ref(waiver.instance, waiver.port)
                if ref in removed or ref in renames:
                    del project.waivers[key]
                    if ref in renames:
                        _, _, port = parse_endpoint_ref(renames[ref])
                        migrated = replace(waiver, port=port, waiver_id="")
                        project.waivers.setdefault(migrated.waiver_id, migrated)
            project.refresh_connection_states()
    except BaseException:
        project.modules = modules_before
        project.source_fingerprints = fingerprints_before
        raise

    if modules or project.source_fingerprints != fingerprints_before:
        project._source_revision += 1
        project.dirty = True
    summary["stale_connections"] = sum(
        connection.status == ConnectionStatus.STALE and connection.conn_id not in stale_before
        for connection in project.connections.values()
    )
    return summary
