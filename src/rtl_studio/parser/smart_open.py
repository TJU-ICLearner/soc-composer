"""Read-only RTL discovery, candidate resolution, and instance inspection."""

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from stat import S_ISDIR, S_ISREG

import pyslang as slang
import yaml
from pyslang import ast, syntax

from .dependency import HEADER_SUFFIXES, RTL_SUFFIXES, order_files, walk_files
from .filelist import FilelistResult, parse_filelist
from .hierarchy import _child_instances, _hierarchy_node, _override_arguments, _path_segments
from .slang_parser import (
    _LibrarySearch,
    _SyntaxSource,
    _compile,
    _diagnostic_issues,
    _line_at,
    _module_ports,
    _path_at,
    _read_sources,
    _syntax_source,
    source_fingerprint,
)

_PROJECT_SUFFIXES = (".soc.yaml", ".composer.yaml", ".stitch.yaml", ".rtlis", ".ldrit")
_LIMITS = {"files": 10_000, "bytes": 256 * 1024**2, "depth": 64}
_INCOMPLETE_FILELIST = {
    "missing_file", "missing_directory", "missing_argument", "filelist_cycle",
    "undefined_environment", "unterminated_comment", "unterminated_quote", "unreadable_filelist",
}
_TB_NAME = re.compile(r"^(?:tb|testbench)(?:_|$)|(?:_tb|_testbench)$", re.I)
_TB_BEHAVIOR = re.compile(r"\b(?:initial|final)\b|\$(?:finish|stop|dumpfile)\b")



def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _issue(code, message, path=None, *, severity="warning", line=0):
    item = {"code": code, "severity": severity, "message": message}
    if path:
        item["path"] = str(path)
    if line:
        item["line"] = line
    return item


def _is_project(path):
    name = path.name.lower()
    return name == "soc_top.yaml" or name.endswith(_PROJECT_SUFFIXES)


def _supported(path):
    return _is_project(path) or path.suffix.lower() in RTL_SUFFIXES | {".f"}


def _stable_issues(issues):
    return list({_digest(issue): issue for issue in issues}.values())


@dataclass
class _Inventory:
    limits: dict
    issues: list = field(default_factory=list)
    identities: dict = field(default_factory=dict)
    files: dict = field(default_factory=dict)
    watched: dict = field(default_factory=dict)
    bytes: int = 0
    truncated: bool = False
    full: bool = False
    scopes: list = field(default_factory=list)
    outside: set = field(default_factory=set)

    def truncate(self, path, resource):
        self.truncated = True
        if resource != "depth":
            self.full = True
        if not any(issue["code"] == f"limit_{resource}" for issue in self.issues):
            self.issues.append(_issue(
                f"limit_{resource}", f"Scan reached its {resource} limit ({self.limits[resource]})", path,
            ))

    def add(self, path, depth):
        if depth > self.limits["depth"]:
            self.truncate(path, "depth")
            return False
        if path in self.files:
            return True
        try:
            info = path.stat()
        except OSError as error:
            self.issues.append(_issue("unreadable_path", str(error), path, severity="error"))
            return False
        if not S_ISREG(info.st_mode):
            self.issues.append(_issue("not_regular_file", "Expected a regular file", path, severity="error"))
            return False
        key = info.st_dev, info.st_ino
        if key not in self.identities:
            if len(self.identities) >= self.limits["files"]:
                self.truncate(path, "files")
                return False
            if self.bytes + info.st_size > self.limits["bytes"]:
                self.truncate(path, "bytes")
                return False
            self.identities[key] = path
            self.bytes += info.st_size
        self.files[path] = self.identities[key]
        return True

    def admit(self, path, depth):
        if self.add(path, depth):
            if path not in self.outside and not any(path.is_relative_to(root) for root in self.scopes):
                self.outside.add(path)
                self.issues.append(_issue(
                    "external_dependency", "Compilation references a file outside the scanned roots", path,
                    severity="info",
                ))
            self.track(path)
            return True
        return False

    def track(self, path):
        path = str(path)
        if path not in self.watched:
            try:
                stamp, digest = source_fingerprint(path)
                self.watched[path] = [stamp, digest]
            except OSError as error:
                self.issues.append(_issue("unreadable_path", str(error), path, severity="error"))


@dataclass
class _ProjectCandidate:
    path: Path
    top: str
    sources: list[Path]
    associated_rtl: list[Path]
    explicit: bool

    def covers(self, path):
        return (
            path == self.path or path in self.associated_rtl
            or any(path == source or (source.is_dir() and path.is_relative_to(source)) for source in self.sources)
        )


def _read_project(path, explicit, issues):
    try:
        if path.suffix.lower() in {".rtlis", ".ldrit"}:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict) or data.get("format") not in {
                "RTL Integration Studio Project", "LeeDarin RTL Integration Studio Project",
            }:
                raise ValueError("Missing RTL Integration Studio project format")
            settings = data.get("settings", {})
            top = settings.get("top_module_name") or path.stem
            sources = [*settings.get("rtl_files", []), *settings.get("filelists", [])]
            associations = [
                Path(settings.get("output_dir") or ".") / (top + suffix) for suffix in (".v", ".sv")
            ]
            associations = [str(output) for output in associations if (path.parent / output).is_file()]
        else:
            data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict) or not isinstance(data.get("top"), str) or not data["top"].strip():
                root = yaml.compose(path.read_text(encoding="utf-8-sig"))
                line = next((
                    value.start_mark.line + 1 for key, value in getattr(root, "value", [])
                    if isinstance(key, yaml.ScalarNode) and key.value == "top"
                ), 1) if isinstance(root, yaml.MappingNode) else 1
                issues.append(_issue("invalid_project", "Project requires a nonempty top name", path, line=line))
                return None
            top = data["top"]
            sources = data.get("sources") or []
            if isinstance(sources, str):
                sources = [sources]
            sources = list(sources)
            ips = data.get("ips") or {}
            for ip in ips.values():
                if isinstance(ip, dict):
                    source = ip.get("from")
                    sources.extend(source if isinstance(source, list) else [source])
            associations = [data.get(key) for key in ("output", "originalRtl", "original_rtl")]
        return _ProjectCandidate(
            path, top, [(path.parent / source).resolve() for source in sources if isinstance(source, str)],
            [(path.parent / source).resolve() for source in associations if isinstance(source, str) and source],
            explicit,
        )
    except (OSError, AttributeError, TypeError, ValueError, RuntimeError, yaml.YAMLError) as error:
        mark = getattr(error, "problem_mark", None)
        issues.append(_issue(
            "invalid_project", str(error), path, line=(mark.line + 1 if mark else getattr(error, "lineno", 1)),
        ))
        return None


def _generated(path, issues):
    try:
        with path.open("rb") as stream:
            return (
                stream.readline(256).strip() == b"// RTL Integration Studio"
                and stream.readline(256).startswith(b"// Top module  : ")
            )
    except OSError as error:
        issues.append(_issue("unreadable_path", str(error), path, severity="error"))
        return False


@dataclass
class _Unit:
    id: str
    manifest: FilelistResult | None
    primary: list[_SyntaxSource]
    options: slang.Bag
    context: tuple
    sources: list[_SyntaxSource] = field(default_factory=list)
    foreign: dict = field(default_factory=dict)

    def inputs(self, *, top=None):
        groups = defaultdict(list)
        for source in self.sources:
            groups[source.context].append(source.path)
        contexts = [
            {"rtl_files": files, "include_paths": list(includes), "defines": list(defines)}
            for (includes, defines), files in groups.items()
        ]
        return {
            "unitId": self.id, "top": top, "rtl_files": [source.path for source in self.sources],
            "include_paths": list(self.context[0]), "defines": list(self.context[1]),
            "filelist": self.manifest.filelist_path if self.manifest else None,
            "contexts": contexts,
        }


def _load_sources(paths, context, manager, inventory):
    _, trees, options, read = _read_sources(
        paths, *context, manager=manager, admit=inventory.admit,
    )
    for message in read.diagnostics:
        inventory.issues.append(_issue("unreadable_source", message, severity="error"))
    return [_syntax_source(path, tree, context) for path, tree in zip(read.source_paths, trees)], options


def _unit(paths, manager, inventory, manifest=None):
    context = (tuple(manifest.include_paths), tuple(manifest.defines)) if manifest else ((), ())
    config = [paths, context]
    if manifest:
        config.extend((manifest.lib_files, manifest.lib_dirs, manifest.lib_exts))
    unit_id = _digest(config)
    sources, options = _load_sources(paths, context, manager, inventory)
    return _Unit(unit_id, manifest, sources, options, context, list(sources))


def _complete_unit(unit, providers, manager, inventory):
    def load(paths):
        return _load_sources(paths, unit.context, manager, inventory)[0]

    library = _LibrarySearch(unit.manifest, load)
    known = {name for source in unit.primary for name in source.declarations}
    checked = set()
    paths = {source.path for source in unit.primary}
    names = dict.fromkeys(name for source in unit.primary for name in sorted(source.references))
    while names:
        name = next(iter(names))
        del names[name]
        if name in known or name in checked or not name:
            continue
        checked.add(name)

        dependency = library.find(name)
        if dependency is None:
            candidates = providers.get(name, [])
            if len(candidates) != 1:
                continue
            parent, dependency = candidates[0]
            unit.foreign.update({spelling: parent.id for spelling in dependency.declarations})

        if dependency.path not in paths:
            unit.sources.append(dependency)
            paths.add(dependency.path)
            known.update(dependency.declarations)
            names.update(dict.fromkeys(sorted(dependency.references)))


def _module_nodes(sources):
    found = defaultdict(list)
    for source in sources:
        for name, nodes in source.declarations.items():
            for node in nodes:
                if node.kind == syntax.SyntaxKind.ModuleDeclaration:
                    found[name].append((node, source))
    return found


def _module_references(node):
    referenced = set()
    node.visit(lookup_table={
        syntax.SyntaxKind.HierarchyInstantiation: lambda child: referenced.add(child.type.valueText),
    })
    return referenced


def _module_candidate(unit, name, declaration, source, manager, hierarchy, reasons):
    location = declaration.header.name.location
    path = _path_at(manager, location) or source.path
    line = _line_at(manager, location)
    children = len(hierarchy.children) if hierarchy else 0
    return {
        "id": _digest([unit.id, path, name, line, location.offset]),
        "kind": "wrapper" if children else "leaf", "path": path, "top": name,
        "line": line, "unitId": unit.id, "children": children,
        "unresolved": _unresolved_count(hierarchy) if hierarchy else 0, "reasons": reasons,
    }


def _unresolved_count(node):
    return int(node.is_blackbox) + sum(_unresolved_count(child) for child in node.children)


def _collect_unit_candidates(unit, explicit_rtl, manager, issues, hierarchies, max_depth):
    modules = _module_nodes(unit.primary)
    known = _module_nodes(unit.sources)
    refs = {name: set().union(*(_module_references(node) for node, _ in definitions))
            for name, definitions in modules.items()}
    referenced = set().union(*(targets - {name} for name, targets in refs.items()))
    roots = set(modules) - referenced
    hints = {hint["top"]: hint for hint in unit.manifest.top_hints} if unit.manifest else {}
    explicit = {
        name for name, definitions in modules.items()
        if any(
            Path(source.path) in explicit_rtl or Path(_path_at(manager, node.header.name.location)) in explicit_rtl
            for node, source in definitions
        )
    }
    for name in hints.keys() - modules.keys():
        hint = hints[name]
        issues.append(_issue(
            "unknown_top_hint", f"Filelist top hint {name!r} is not defined in the unit", hint["path"], line=hint["line"],
        ))
    tops = roots | explicit | (hints.keys() & modules.keys())
    tops.update(name for name, definitions in modules.items() if len(definitions) > 1)
    if not tops:
        tops.update(modules)
    compilation = _compile([source.tree for source in unit.sources], tops)
    tops_by_name = {instance.name: instance for instance in compilation.getRoot().topInstances}
    issues.extend(_diagnostic_issues(manager, compilation.getAllDiagnostics()))

    result = []
    for name in sorted(tops):
        instance = tops_by_name.get(name)
        hierarchy = _hierarchy_node(instance, manager, "", max(1, max_depth), set()) if instance else None
        active = hierarchy is not None and bool(hierarchy.children or hierarchy.truncated)
        for declaration, source in modules[name]:
            reasons = []
            if name in explicit:
                reasons.append("Definition in an explicitly selected RTL file")
            if name in roots:
                reasons.append("Unreferenced design root in its compilation unit")
            if name in hints:
                hint = hints[name]
                reasons.append(f"Filelist -top hint at {hint['path']}:{hint['line']}")
            if name not in roots:
                reasons.append("Referenced by another definition in its compilation unit")
            if active:
                reasons.append("Contains active module instances")
            elif refs[name]:
                reasons.append("Has only inactive or unelaborated module references")
            candidate = _module_candidate(unit, name, declaration, source, manager, hierarchy, reasons)
            if len(known[name]) > 1:
                issues.append(_issue(
                    "duplicate_definition", f"Multiple definitions for module {name!r}", candidate["path"],
                    severity="error", line=candidate["line"],
                ))
            if hierarchy:
                hierarchies[candidate["id"]] = hierarchy.to_dict()
                if hierarchy.truncated:
                    issues.append(_issue(
                        "hierarchy_truncated", f"Hierarchy for {name!r} reaches the depth limit", candidate["path"],
                        line=candidate["line"],
                    ))
                _report_blackboxes(hierarchy, issues)
            if active:
                candidate["kind"] = "wrapper"
            if instance and not instance.body.portList and (
                _TB_NAME.search(name) or _TB_BEHAVIOR.search(str(declaration))
            ):
                candidate["reasons"].append("Possible simulation top")
            result.append((candidate, name in roots, name in explicit, source.path))
    return result, referenced & unit.foreign.keys()


def _report_blackboxes(node, issues):
    if node.is_blackbox:
        issues.append(_issue(
            "blackbox", f"Unresolved module {node.module_name!r} at {node.hierarchical_path}",
            node.instance_source_file, line=node.instance_source_line,
        ))
    for child in node.children:
        _report_blackboxes(child, issues)


def _scan_paths(targets, inventory, progress):
    roots, explicit, selected, files = [], set(), [], {}
    for target in targets:
        try:
            path = Path(target["path"]).resolve(strict=True)
            mode = path.stat().st_mode
        except (KeyError, OSError, TypeError, ValueError, RuntimeError) as error:
            inventory.issues.append(_issue("invalid_target", str(error), target.get("path"), severity="error"))
            continue
        selected.append(path)
        if S_ISDIR(mode):
            roots.append(path)
        elif S_ISREG(mode) and _supported(path):
            if inventory.add(path, 0):
                canonical = inventory.files[path]
                files[canonical] = None
                if target.get("explicit", True):
                    explicit.add(canonical)
        else:
            inventory.issues.append(_issue("unsupported_target", "Unsupported target type", path))

    lookup = list(dict.fromkeys(path.parent for path in selected if path.suffix.lower() in RTL_SUFFIXES))
    scopes = sorted(set([*roots, *lookup]), key=lambda path: (len(path.parts), str(path)))
    inventory.scopes = list(dict.fromkeys([*scopes, *(path.parent for path in files)]))
    visited = set()
    for root in scopes:
        for path in walk_files(
            root, visited=visited, max_depth=inventory.limits["depth"],
            on_depth=lambda path: inventory.truncate(path, "depth"),
            on_error=lambda error: inventory.issues.append(_issue(
                "unreadable_directory", str(error), error.filename, severity="error",
            )),
        ):
            if inventory.full:
                break
            try:
                resolved = path.resolve(strict=True)
            except (OSError, RuntimeError) as error:
                if _supported(path):
                    inventory.issues.append(_issue("unreadable_path", str(error), path, severity="error"))
                continue
            if inventory.add(resolved, 0) and _supported(path):
                files[inventory.files[resolved]] = None
            if len(inventory.identities) % 128 == 0:
                progress("walk", len(inventory.identities))
    progress("walk", len(inventory.identities))
    return sorted(files), set(roots), explicit, selected, visited


def _filelists(files, explicit, inventory):
    manifests = {
        path: parse_filelist(path, admit=inventory.admit)
        for path in files if path.suffix.lower() == ".f"
    }
    nested = {Path(path) for manifest in manifests.values() for path in manifest.nested_filelists}
    entries = [manifest for path, manifest in manifests.items() if path not in nested or path in explicit]
    if not entries and manifests:
        # A cycle can leave every manifest looking like a nested entry.
        entries = [next(iter(manifests.values()))]
    for manifest in entries:
        inventory.issues.extend(manifest.issues)
    return entries


def _header_candidate(path, manager, units):
    consumers = []
    for unit in units:
        for source in unit.primary:
            for include in source.tree.getIncludeDirectives():
                if include.buffer and Path(manager.getFullPath(include.buffer.id)) == path:
                    location = include.syntax.sourceRange.start
                    consumers.append({
                        "path": _path_at(manager, location), "line": _line_at(manager, location),
                        "unitId": unit.id,
                    })
    return {
        "id": _digest(["header", str(path)]), "kind": "header", "path": str(path), "unitId": "",
        "reasons": ["Header included by RTL sources"] if consumers else ["Header without a standalone module"],
        "children": 0, "unresolved": 0, "consumers": consumers,
    }


def _project_record(project, folders, filelists):
    inputs = set(project.sources)
    for manifest in filelists:
        if Path(manifest.filelist_path) in inputs:
            inputs.update(map(Path, [*manifest.rtl_files, *manifest.nested_filelists, *manifest.lib_files]))
    project.sources = sorted(inputs)
    reasons = ["Existing project"]
    if project.explicit:
        reasons.append("Explicitly selected project")
    elif project.path.parent in folders:
        reasons.append("Project at the root of a selected directory")
    return {
        "id": _digest(["project", str(project.path)]), "kind": "project",
        "path": str(project.path), "top": project.top, "unitId": "", "children": 0,
        "unresolved": 0, "reasons": reasons, "coverage": len(inputs),
    }


def _project_selection(projects, folders, explicit, selected, rtl_paths):
    explicit_projects = [project for project in projects if project.explicit]
    root_projects = [project for project in projects if project.path.parent in folders]
    single_rtl = len(set(selected)) == 1 and selected[0].suffix.lower() in RTL_SUFFIXES
    associated = [project for project in projects if single_rtl and selected[0] in project.associated_rtl]
    preferred = explicit_projects or root_projects or associated
    if not preferred and len(projects) == 1 and folders:
        project = projects[0]
        if rtl_paths and all(project.covers(path) for path in rtl_paths):
            preferred = projects
    if len(preferred) > 1:
        return "choose", []
    if preferred:
        project = preferred[0]
        if any(not project.covers(path) for path in explicit if not _is_project(path)):
            return "choose", []
        if any(folder != project.path.parent and not project.covers(folder) for folder in folders):
            return "choose", []
        return "project", [_digest(["project", str(project.path)])]
    if len(projects) > 1 and folders:
        return "choose", []
    return None, []


def _is_targeted(record, source_path, folders, explicit, unit_manifests):
    paths = (Path(source_path), Path(record["path"]))
    if any(path in explicit for path in paths):
        return True
    if any(path.is_relative_to(folder) for folder in folders for path in paths):
        return True
    manifest_path = unit_manifests.get(record["unitId"])
    if manifest_path is not None and (
        manifest_path in explicit or any(manifest_path.is_relative_to(folder) for folder in folders)
    ):
        return True
    return False


def _classify(
    projects, folders, explicit, selected, rtl_paths, modules, headers, referenced, inventory,
    unit_manifests=None,
):
    unit_manifests = unit_manifests or {}
    records = [record for record, _, _, _ in modules]
    explicit_rtl = {path for path in explicit if path.suffix.lower() in RTL_SUFFIXES}
    incomplete = inventory.truncated or any(
        issue["severity"] == "error" or issue["code"] in _INCOMPLETE_FILELIST | {"hierarchy_truncated"}
        for issue in inventory.issues
    )
    project_intent, project_ids = _project_selection(projects, folders, explicit, selected, rtl_paths)
    if project_intent:
        return ("choose", []) if inventory.truncated else (project_intent, project_ids)

    all_boundaries = [
        (record, source) for record, root, _, source in modules
        if root and (record["unitId"], record["top"]) not in referenced
    ]
    targeted_boundaries = [
        record for record, source in all_boundaries
        if _is_targeted(record, source, folders, explicit, unit_manifests)
    ]
    boundaries = targeted_boundaries or [record for record, _ in all_boundaries]
    selected_rtl = [
        record for record, _, direct, source in modules
        if direct and (Path(source) in explicit_rtl or Path(record["path"]) in explicit_rtl)
    ]
    single_explicit_rtl = (
        len(explicit_rtl) == 1
        and not (explicit - explicit_rtl)
        and all(next(iter(explicit_rtl)).is_relative_to(folder) for folder in folders)
    )
    if single_explicit_rtl:
        wrappers = [record for record in selected_rtl if record["kind"] == "wrapper" and record in boundaries]
        candidates = wrappers or [record for record in selected_rtl if record in boundaries] or selected_rtl
        if candidates:
            if incomplete or len(candidates) != 1 or "Possible simulation top" in candidates[0]["reasons"]:
                return "choose", []
            return candidates[0]["kind"], [candidates[0]["id"]]
        matching_headers = [header for header in headers if Path(header["path"]) in explicit_rtl]
        if matching_headers:
            return ("choose", []) if incomplete else ("header", [matching_headers[0]["id"]])

    if incomplete or any("Possible simulation top" in candidate["reasons"] for candidate in boundaries):
        return ("choose", []) if records or headers or projects else ("empty", [])
    if len(boundaries) == 1:
        root = boundaries[0]
        if root["unresolved"]:
            return "choose", []
        return root["kind"], [root["id"]]
    if len(boundaries) > 1:
        wrappers = [record for record in boundaries if record["kind"] == "wrapper"]
        if len(wrappers) == 1 and len(set(selected)) == 1 and all(
            record["unitId"] == wrappers[0]["unitId"] for record in boundaries
        ):
            return "choose", []
        return "composition", [record["id"] for record in boundaries]
    if records:
        return "choose", []
    if len(headers) == 1:
        return "header", [headers[0]["id"]]
    if headers:
        return "choose", []
    return "empty", []


def inspect_targets(scan_id: str, targets: list[dict], limits: dict | None = None, on_progress=None) -> dict:
    """Inspect local input paths and return a JSON-serializable snapshot for resolve_design.

    The optional callback receives {scanId, phase, done, total?}. It can raise to cancel.
    """
    limits = {key: (limits or {}).get(key, default) for key, default in _LIMITS.items()}
    if any(type(value) is not int or value < 0 for value in limits.values()):
        raise ValueError("Scan limits must be nonnegative integers")
    inventory = _Inventory(limits)

    def progress(phase, done, total=None):
        if on_progress is not None:
            event = {"scanId": scan_id, "phase": phase, "done": done}
            if total is not None:
                event["total"] = total
            on_progress(event)

    progress("walk", 0)
    files, folders, explicit, selected, directories = _scan_paths(targets, inventory, progress)
    progress("parse", 0)
    projects = []
    for path in files:
        if _is_project(path):
            inventory.track(path)
            project = _read_project(path, path in explicit, inventory.issues)
            if project:
                projects.append(project)
    manifests = _filelists(files, explicit, inventory)
    project_records = [_project_record(project, folders, manifests) for project in projects]
    owned = {Path(path) for manifest in manifests for path in [*manifest.rtl_files, *manifest.lib_files]}
    library_dirs = {Path(directory) for manifest in manifests for directory in manifest.lib_dirs}
    rtl = [
        path for path in files if path.suffix.lower() in RTL_SUFFIXES and (
            path in explicit or (
                path not in owned
                and not any(path.is_relative_to(directory) for directory in library_dirs)
                and not _generated(path, inventory.issues)
            )
        ) and path not in owned
    ]
    manager = slang.SourceManager()
    units = {}
    for index, manifest in enumerate(manifests, 1):
        sources = [
            path for path in manifest.rtl_files if Path(path).is_file() and inventory.admit(Path(path), 0)
        ]
        unit = _unit(sources, manager, inventory, manifest)
        units.setdefault(unit.id, unit)
        progress("parse", index, len(manifests) + bool(rtl))
    if rtl:
        unit = _unit(order_files(map(str, rtl)), manager, inventory)
        units[unit.id] = unit
        progress("parse", len(manifests) + 1, len(manifests) + 1)

    providers = defaultdict(list)
    for unit in units.values():
        for source in unit.primary:
            for name in source.declarations:
                providers[name].append((unit, source))
    for unit in units.values():
        _complete_unit(unit, providers, manager, inventory)

    progress("elaborate", 0, len(units))
    module_records, referenced, hierarchies = [], set(), {}
    for index, unit in enumerate(units.values(), 1):
        candidates, foreign = _collect_unit_candidates(
            unit, explicit, manager, inventory.issues, hierarchies, limits["depth"],
        )
        module_records.extend(candidates)
        referenced.update((unit.foreign[name], name) for name in foreign)
        progress("elaborate", index, len(units))
    for name, declarations in providers.items():
        origins = {unit.id for unit, source in declarations if _module_nodes([source]).get(name)}
        if len(origins) > 1:
            for unit, source in declarations:
                inventory.issues.append(_issue(
                    "competing_configurations", f"Module {name!r} is declared by multiple compilation units",
                    source.path, severity="error",
                ))
    if any(issue["code"] == "hierarchy_truncated" for issue in inventory.issues):
        inventory.truncated = True

    module_paths = {Path(record["path"]) for record, _, _, _ in module_records}
    headers = [
        _header_candidate(path, manager, units.values()) for path in files
        if path.suffix.lower() in HEADER_SUFFIXES and path not in module_paths
        and (path in explicit or not module_records)
    ]
    unit_manifests = {
        unit.id: Path(unit.manifest.filelist_path) for unit in units.values() if unit.manifest is not None
    }
    intent, chosen = _classify(
        projects, folders, explicit, selected, set(rtl) | owned, module_records, headers, referenced, inventory,
        unit_manifests=unit_manifests,
    )
    candidates = [*project_records, *(record for record, _, _, _ in module_records), *headers]
    candidates.sort(key=lambda item: (
        item["kind"] != "project", item["id"] not in chosen,
        Path(item["path"]) not in explicit, -item.get("coverage", 0), item["path"], item.get("line", 0), item["id"],
    ))
    chosen = [candidate["id"] for candidate in candidates if candidate["id"] in chosen]
    unit_inputs = {unit.id: unit.inputs() for unit in units.values()}
    input_paths = sorted(inventory.watched)
    directory_stamps = {}
    for path in sorted(directories | library_dirs):
        try:
            directory_stamps[str(path)] = path.stat().st_mtime_ns
        except OSError:
            continue
    fingerprint = _digest([inventory.watched, directory_stamps, unit_inputs, sorted(map(str, selected))])
    return {
        "scanId": scan_id, "fingerprint": fingerprint, "intent": intent, "candidates": candidates,
        "selectedIds": chosen, "issues": _stable_issues(inventory.issues), "truncated": inventory.truncated,
        "units": unit_inputs, "hierarchies": hierarchies, "inputPaths": input_paths,
        "fileFingerprints": inventory.watched, "directoryStamps": directory_stamps,
    }


def _check_fresh(inspection):
    try:
        stale = any(
            list(source_fingerprint(path)) != recorded for path, recorded in inspection["fileFingerprints"].items()
        ) or any(Path(path).stat().st_mtime_ns != recorded for path, recorded in inspection["directoryStamps"].items())
    except OSError as error:
        raise ValueError("Scan inputs changed; inspect the targets again") from error
    if stale:
        raise ValueError("Scan inputs changed; inspect the targets again")


def resolve_design(
    scan_id: str, candidate_ids: list[str], intent: str, *, inspection: dict | None = None,
) -> dict:
    """Validate selections against the exact inspection and return their compilation inputs."""
    if inspection is None or inspection.get("scanId") != scan_id:
        raise ValueError("Scan result is unavailable; inspect the targets again")
    if intent not in {"project", "wrapper", "composition", "leaf", "header"}:
        raise ValueError(f"Invalid design intent {intent!r}")
    _check_fresh(inspection)
    available = {candidate["id"]: candidate for candidate in inspection["candidates"]}
    ids = list(dict.fromkeys(candidate_ids or inspection["selectedIds"]))
    if not ids or any(identifier not in available for identifier in ids):
        raise ValueError("Selection must refer to candidates in the current scan")
    candidates = [available[identifier] for identifier in ids]
    allowed = {"wrapper", "leaf"} if intent == "composition" else {intent}
    if (intent != "composition" and len(candidates) != 1) or any(
        candidate["kind"] not in allowed for candidate in candidates
    ):
        raise ValueError(f"Selected candidates do not support {intent!r} intent")
    inputs = [
        {**inspection["units"][candidate["unitId"]], "top": candidate["top"],
         "path": candidate["path"], "line": candidate["line"]}
        for candidate in candidates if candidate["unitId"]
    ]
    result = {
        "scanId": scan_id, "fingerprint": inspection["fingerprint"], "intent": intent,
        "candidates": candidates, "inputs": inputs, "inputPaths": inspection["inputPaths"],
        "issues": inspection["issues"], "truncated": inspection["truncated"],
        "hierarchies": {identifier: inspection["hierarchies"][identifier] for identifier in ids
                        if identifier in inspection["hierarchies"]},
    }
    if intent == "project":
        result["projectPath"] = candidates[0]["path"]
    elif intent == "wrapper":
        result["originalRtl"] = candidates[0]["path"]
    return result


def _find_instance(root, segments):
    current = root
    while current is not None:
        current_path = _path_segments(current.hierarchicalPath)
        if segments == current_path:
            return current
        if isinstance(current, ast.UninstantiatedDefSymbol):
            break
        current = next((
            child for child in _child_instances(current.body)
            if (child_path := _path_segments(child.hierarchicalPath)) == segments[:len(child_path)]
        ), None)
    raise ValueError(f"Active instance path was not found: {segments!r}")


def analyze_instance(inputs: dict, path_segments: list[str], overrides: dict[str, str] | None = None) -> dict:
    """Analyze the actual instance in its parent elaboration, including indexed generate scopes."""
    configuration = inputs.get("options", {})
    default_context = {
        "rtl_files": inputs.get("rtl_files", inputs.get("files", inputs.get("rtlFiles", []))),
        "include_paths": inputs.get("include_paths", configuration.get("include_paths", [])),
        "defines": inputs.get("defines", configuration.get("defines", [])),
    }
    contexts = inputs.get("contexts") or [default_context]
    top = inputs.get("top", inputs.get("top_module", inputs.get("module")))
    manager = slang.SourceManager()
    trees, issues, fingerprints = [], [], {}
    for context in contexts:
        _, parsed, options, read = _read_sources(
            context["rtl_files"], context.get("include_paths", []), context.get("defines", []), manager=manager,
        )
        trees.extend(parsed)
        fingerprints.update(read.file_fingerprints)
        issues.extend(_issue("unreadable_source", message, severity="error") for message in read.diagnostics)
    if not top and path_segments:
        top = path_segments[0]
    if not top:
        root = _compile(trees).getRoot()
        if len(root.topInstances) != 1:
            raise ValueError("Instance analysis requires a unique top module")
        top = root.topInstances[0].name

    compilation = _compile(trees, [top])
    roots = {instance.name: instance for instance in compilation.getRoot().topInstances}
    if top not in roots:
        raise ValueError(f"Top module {top!r} was not found")
    actual_root = roots[top]
    root_path = _path_segments(actual_root.hierarchicalPath)
    segments = list(path_segments)
    if not segments or segments[0] not in {top, root_path[0]}:
        segments = [*root_path, *segments]
    elif segments[0] == top:
        segments[0] = root_path[0]
    instance = _find_instance(actual_root, segments)
    if overrides:
        if isinstance(instance, ast.UninstantiatedDefSymbol):
            raise ValueError("Cannot override parameters on a blackbox")
        arguments = _override_arguments(instance, overrides, options, qualified=(segments != root_path))
        compilation = _compile(trees, [top], arguments)
        actual_root = next(root for root in compilation.getRoot().topInstances if root.name == top)
        instance = _find_instance(actual_root, segments)

    issues.extend(_diagnostic_issues(manager, compilation.getAllDiagnostics()))
    max_depth = inputs.get("max_depth", 32)
    node = _hierarchy_node(instance, manager, "", max(1, max_depth), set())
    _report_blackboxes(node, issues)
    ports = []
    if isinstance(instance, ast.InstanceSymbol):
        is_ansi = not isinstance(instance.definition.syntax.header.ports, syntax.NonAnsiPortListSyntax)
        ports = [port.to_dict() for port in _module_ports(instance.body, manager, is_ansi)]
    return {**node.to_dict(), "ports": ports, "issues": _stable_issues(issues), "inputPaths": sorted(fingerprints)}
