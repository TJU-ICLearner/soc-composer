"""Read-only project sessions and adapters for the discovery and stitch engines."""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field, fields
from importlib import import_module
from itertools import combinations, count
from pathlib import Path
from typing import Callable

from rtl_studio.core.bus_connect import plan_bus_connection
from rtl_studio.core.connection_engine import ConnectionValidationError
from rtl_studio.core.models import ProjectSettings, WidthMapping, parse_endpoint_ref
from rtl_studio.core.smart_wiring import allowed_width_mappings, detect_bus_groups
from rtl_studio.generator.wrapper_gen import has_intentional_float_waiver
from rtl_studio.parser.dependency import HEADER_SUFFIXES, RTL_SUFFIXES, order_files
from rtl_studio.parser.filelist import parse_filelist
from rtl_studio.parser.hierarchy import HierarchyNode, analyze_hierarchy
from rtl_studio.parser.reverse_import import reverse_import_top
from rtl_studio.parser.slang_parser import _read_sources

from .protocol import resolve_bus_groups, spec_issues
from .yaml_spec import (
    _Document, _StitchProject, _clock_kind, dump_stitch_yaml, import_stitch_ip, load_rtl_preview,
    load_stitch_yaml, read_project_text, snapshot_spec, wrapper_path,
)


def issue(code, message, *, severity="warning", path=None, line=None, expression=None):
    return {
        "code": code, "severity": severity, "message": message,
        **({"path": str(path)} if path else {}),
        **({"line": line} if line else {}),
        **({"expression": expression} if expression else {}),
    }


class RpcError(Exception):
    def __init__(self, code, message, data=None, *, issues=(), retryable=False):
        super().__init__(message)
        self.code = code
        self.data = data
        if code in (-32602, -32010, -32011, -32012, -32013):
            self.data = {**(data or {}), "issues": list(issues), "retryable": retryable}


def optional_module(name):
    try:
        return import_module(name)
    except ModuleNotFoundError as error:
        if error.name != name:
            raise
        return None


def digest(*values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=True, sort_keys=True).encode()).hexdigest()


def file_digest(path):
    try:
        checksum = hashlib.sha256()
        with Path(path).open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(chunk)
        return checksum.hexdigest()
    except OSError:
        return None


_PROJECT_SUFFIXES = (".soc.yaml", ".composer.yaml", ".stitch.yaml", ".rtlis", ".ldrit")
_EXCLUDED = frozenset({".git", "node_modules", ".venv", "out", "build", "sim", "__pycache__"})
_INTENTS = frozenset({"project", "wrapper", "composition", "leaf", "header"})
_LIMITS = {"files": 10_000, "bytes": 256 * 1024**2, "depth": 64}
_INCLUDE = re.compile(r'`include\s+"([^"\r\n]+)"')


def _is_project(path):
    name = Path(path).name.lower()
    return name == "soc_top.yaml" or name.endswith(_PROJECT_SUFFIXES)


def _is_input(path):
    return _is_project(path) or Path(path).suffix.lower() in RTL_SUFFIXES | {".f"}


def _declared_paths(text, base):
    doc = _Document(text)
    values = [node.plain() for node in doc.sequence("sources")]
    for section in ("packages", "ips"):
        for node in doc.map(section).values():
            if isinstance(node.value, dict) and "from" in node.value:
                source = node.value["from"].plain()
                values.extend(source if isinstance(source, list) else [source])
    return [str((base / path).resolve()) for path in values if isinstance(path, str) and path]


def _filelist_inputs(filelist):
    return [*filelist.nested_filelists, *filelist.rtl_files, *filelist.resolve_library_files()]


def _header_inputs(paths, include_dirs):
    """Watch literal includes in source-only documents and unresolved include lookups."""
    parents = list(dict.fromkeys([*(str(Path(path).parent) for path in paths), *include_dirs]))
    pending = list(paths)
    seen = set(pending)
    while pending:
        path = Path(pending.pop())
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for name in _INCLUDE.findall(text):
            for directory in dict.fromkeys([str(path.parent), *parents]):
                candidate = str((Path(directory) / name).resolve())
                if candidate not in seen:
                    seen.add(candidate)
                    if Path(candidate).is_file():
                        pending.append(candidate)
                        yield candidate
                if Path(candidate).is_file():
                    break


def project_inputs(loaded, text):
    project = loaded.project
    paths = set(project.ordered_rtl_files()) | set(project.source_fingerprints)
    paths.update(module.source_file for module in project.modules.values() if module.source_file)
    paths.update(project.settings.filelists)
    paths.update(getattr(project, "input_manifests", []))
    paths.update(package.filelist_path for package in project.ip_packages.values() if package.filelist_path)
    includes = list(project.settings.include_paths)
    if loaded.yaml_path and not text.lstrip().startswith("{"):
        for path in _declared_paths(text, loaded.yaml_path.parent):
            if Path(path).is_dir():
                paths.update(str(child.resolve()) for child in Path(path).rglob("*")
                             if child.suffix.lower() in RTL_SUFFIXES and child.is_file())
            else:
                paths.add(path)
    original = loaded.rtl_path or getattr(project, "original_rtl", "")
    if original:
        paths.add(str(original))
    for path in sorted(paths):
        if Path(path).suffix.lower() == ".f":
            parsed = parse_filelist(path)
            paths.update(_filelist_inputs(parsed))
            includes.extend(parsed.include_paths)
    paths.update(_header_inputs([path for path in sorted(paths) if Path(path).suffix.lower() in RTL_SUFFIXES], includes))
    return sorted(paths)


def snapshot_fingerprint(loaded, text, paths):
    return digest(str(loaded.yaml_path or ""), text, [(path, file_digest(path)) for path in paths])


def reverse_issues(report, path):
    if structured := getattr(report, "issues", None):
        return structured
    issues = [
        issue("UNMAPPED_RTL", item.reason, path=path, line=item.source_line, expression=item.expression)
        for item in report.unmapped_expressions
    ]
    return issues + [issue("RTL_IMPORT", message, path=path) for message in report.warnings]


def _remember(cache, key, value, limit):
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > limit:
        cache.popitem(last=False)


@dataclass
class _InputWalk:
    limits: dict
    files: dict = field(default_factory=dict)
    identities: set = field(default_factory=set)
    issues: list = field(default_factory=list)
    size: int = 0
    truncated: bool = False

    def add(self, path, *, dependency=False):
        path = Path(path).resolve()
        if str(path) in self.files:
            return True
        try:
            stat = path.stat()
            if not path.is_file():
                raise OSError("Expected a regular file")
        except OSError as error:
            self.issues.append(issue("MISSING_INPUT", str(error), path=path))
            if dependency:
                self.files[str(path)] = None
            return False
        identity = (stat.st_dev, stat.st_ino)
        if identity not in self.identities:
            if len(self.identities) >= self.limits["files"] or self.size + stat.st_size > self.limits["bytes"]:
                self.truncated = True
                return False
            self.size += stat.st_size
            self.identities.add(identity)
        self.files[str(path)] = file_digest(path)
        return self.files[str(path)] is not None

    def visit(self, targets):
        for target in targets:
            path = Path(target["path"])
            if target["kind"] == "file":
                if _is_input(path):
                    self.add(path)
                else:
                    self.issues.append(issue("UNSUPPORTED_TARGET", "Unsupported target type", path=path))
                continue
            if not path.is_dir():
                self.issues.append(issue("MISSING_INPUT", "Directory does not exist", path=path))
                continue
            for root, dirs, files in os.walk(path, onerror=self._walk_error):
                dirs[:] = sorted(name for name in dirs
                                 if name not in _EXCLUDED and not (Path(root) / name).is_symlink())
                if len(Path(root).relative_to(path).parts) >= self.limits["depth"] and dirs:
                    self.truncated = True
                    dirs.clear()
                for name in sorted(files):
                    if _is_input(name):
                        self.add(Path(root) / name)
                if self.size >= self.limits["bytes"] or len(self.identities) >= self.limits["files"] and self.truncated:
                    break

    def _walk_error(self, error):
        self.issues.append(issue("UNREADABLE_TARGET", str(error), path=error.filename))


@dataclass
class _Design:
    candidate: dict
    files: list = field(default_factory=list)
    include_paths: list = field(default_factory=list)
    defines: list = field(default_factory=list)
    manifest: str = ""
    root: object = None
    contexts: list = field(default_factory=list)


@dataclass
class _Scan:
    result: dict
    targets: list
    limits: dict
    inventory: dict = field(default_factory=dict)
    dependencies: dict = field(default_factory=dict)
    designs: dict = field(default_factory=dict)
    native: object = None
    inspection: dict | None = None


def _candidate(kind, path, unit, *, top=None, line=None, children=0, unresolved=0, reasons=()):
    return {
        "id": digest(kind, path, unit, top, line)[:24], "kind": kind, "path": path,
        **({"top": top} if top else {}), **({"line": line} if line else {}),
        "unitId": unit, "children": children, "unresolved": unresolved, "reasons": list(reasons),
    }


def _project_metadata(path):
    text = read_project_text(path)
    if Path(path).suffix.lower() in (".rtlis", ".ldrit") and text.lstrip().startswith("{"):
        data = json.loads(text)
        if data.get("format") not in (_StitchProject.FORMAT, _StitchProject.LEGACY_FORMAT):
            raise ValueError("Unrecognized legacy project format")
        return data["settings"]["top_module_name"], None
    doc = _Document(text)
    top = doc.get("top", "top_wrapper")
    if not isinstance(top, str):
        raise ValueError("Expected a project top name")
    return top, str(wrapper_path(_StitchProject(Path(path), ProjectSettings(
        top_module_name=top, wrapper_language=doc.get("language", "verilog"),
    ), doc.get("output", ""))))


def _unresolved(root):
    return int(root.is_blackbox) + sum(_unresolved(child) for child in root.children)


def _designs_for_unit(files, includes, defines, manifest, explicit, max_depth, issues):
    if not files:
        return [], set()
    # The discovery engine supplies compilation units when present. For the
    # baseline parser, reuse its hierarchy and preprocessor dependency APIs.
    _, _, _, parsed = _read_sources(files, includes, defines)
    report = analyze_hierarchy(files, include_paths=includes, defines=defines, max_depth=max_depth)
    roots = report.roots
    explicit_files = sorted(path for path in explicit if path in files and Path(path).suffix.lower() in RTL_SUFFIXES)
    if len(explicit_files) == 1 and not any(root.source_file in explicit_files for root in roots):
        # An explicitly selected internal module can be a useful view.
        from rtl_studio.parser.slang_parser import parse_files

        definitions = parse_files(files, includes, defines).modules
        selected = [name for name, module in definitions.items() if module.source_file in explicit_files]
        if selected:
            roots = analyze_hierarchy(files, include_paths=includes, defines=defines,
                                      max_depth=max_depth, top_modules=selected).roots + roots
    for message in report.diagnostics:
        issues.append(issue("RTL_ANALYSIS", message, path=manifest or files[0]))
    unit = digest(manifest, files, includes, defines)[:24]
    designs = []
    for root in roots:
        kind = "wrapper" if root.children else "leaf"
        reasons = ["Active child instances" if root.children else "Standalone module"]
        if root.source_file in explicit:
            reasons.append("Explicit RTL definition")
        if manifest:
            reasons.append(f"Compilation list {manifest}")
        candidate = _candidate(kind, root.source_file, unit, top=root.module_name, line=root.source_line,
                               children=len(root.children), unresolved=_unresolved(root), reasons=reasons)
        designs.append(_Design(candidate, files, includes, defines, manifest, root))
    return designs, set(parsed.file_fingerprints)


def _choose(designs, explicit, folders, truncated, issues):
    projects = [design for design in designs if design.candidate["kind"] == "project"]
    rtl = [design for design in designs if design.candidate["kind"] in ("wrapper", "leaf")]
    project_explicit = [design for design in projects if design.candidate["path"] in explicit]
    explicit_rtl = [path for path in explicit if not _is_project(path) and _is_input(path)]
    if truncated:
        return ("choose" if designs else "empty"), []
    if len(project_explicit) == 1 and not explicit_rtl and not folders:
        return "project", [project_explicit[0].candidate["id"]]
    if projects:
        root_projects = [design for design in projects if str(Path(design.candidate["path"]).parent) in folders]
        if len(folders) == 1 and not explicit_rtl and not project_explicit and len(root_projects) == 1:
            return "project", [root_projects[0].candidate["id"]]
        if len(projects) == 1 and len(explicit_rtl) == 1 and not folders:
            return "project", [projects[0].candidate["id"]]
        return "choose", []
    direct = [design for design in rtl if design.candidate["path"] in explicit]
    if len(explicit_rtl) == 1 and not folders and direct:
        wrappers = [design for design in direct if design.candidate["kind"] == "wrapper"]
        rtl = wrappers or direct
    if not rtl:
        return ("header" if designs else "empty"), [design.candidate["id"] for design in designs]
    if (len({design.candidate["top"] for design in rtl}) != len(rtl)
            or any("duplicate definition" in item["message"].lower()
                   or "redefinition" in item["message"].lower()
                   or "No top candidates found" in item["message"] for item in issues)):
        return "choose", []
    if len(rtl) == 1:
        return rtl[0].candidate["kind"], [rtl[0].candidate["id"]]
    if len(explicit_rtl) == 1 and direct and not folders:
        return "choose", []
    if any(design.candidate["kind"] == "wrapper" for design in rtl) and len({design.candidate["unitId"] for design in rtl}) == 1:
        return "choose", []
    return "composition", [design.candidate["id"] for design in rtl]


def _scan_baseline(scan_id, targets, limits, progress):
    walk = _InputWalk(limits)
    walk.visit(targets)
    inventory = dict(walk.files)
    explicit = {target["path"] for target in targets if target["explicit"] and target["kind"] == "file"}
    folders = {target["path"] for target in targets if target["kind"] == "folder"}
    for path in explicit:
        if walk.files.get(path) is not None and Path(path).suffix.lower() in RTL_SUFFIXES:
            walk.visit([{"path": str(Path(path).parent), "kind": "folder"}])
    discovered = sorted(path for path, checksum in walk.files.items() if checksum is not None)
    progress("walk", len(discovered), len(discovered))
    designs, generated = [], set()
    projects = [path for path in discovered if _is_project(path)]
    for path in projects:
        try:
            top, output = _project_metadata(path)
            if output and output != path:
                generated.add(output)
            if path in explicit or folders or output in explicit:
                if not path.lower().endswith((".rtlis", ".ldrit")):
                    for declared in _declared_paths(read_project_text(path), Path(path).parent):
                        if Path(declared).is_dir():
                            walk.visit([{"path": declared, "kind": "folder"}])
                        else:
                            walk.add(declared, dependency=True)
                designs.append(_Design(_candidate("project", path, digest(path)[:24], top=top,
                                                  reasons=["Project specification"])))
        except (OSError, ValueError, TypeError, KeyError) as error:
            match = re.match(r"^Line (\d+):", str(error))
            walk.issues.append(issue("INVALID_PROJECT", str(error), path=path,
                                     line=int(match[1]) if match else None))
    manifests = [parse_filelist(path) for path in discovered if Path(path).suffix.lower() == ".f"]
    nested = {path for parsed in manifests for path in parsed.nested_filelists}
    covered = set()
    units = []
    for parsed in manifests:
        if parsed.filelist_path in nested and parsed.filelist_path not in explicit:
            continue
        files = [path for path in _filelist_inputs(parsed) if walk.add(path, dependency=True)
                 and Path(path).suffix.lower() in RTL_SUFFIXES]
        if not folders and parsed.filelist_path not in explicit and not explicit.intersection(files):
            continue
        covered.update(files)
        units.append((files, parsed.include_paths, parsed.defines, parsed.filelist_path))
        walk.issues.extend(issue("FILELIST", warning, path=parsed.filelist_path) for warning in parsed.warnings)
    loose = [path for path in discovered if Path(path).suffix.lower() in RTL_SUFFIXES
             and path not in generated and path not in covered]
    if loose:
        units.append((order_files(loose), [], [], ""))
    progress("parse", 0, len(units))
    progress("elaborate", 0, len(units))
    for index, (files, includes, defines, manifest) in enumerate(units, 1):
        dependencies = list(_header_inputs(files, includes))
        within_limits = all([walk.add(path, dependency=True) for path in dependencies])
        if within_limits and not walk.truncated:
            items, used = _designs_for_unit(files, includes, defines, manifest, explicit,
                                             max(2, limits["depth"]), walk.issues)
            designs.extend(items)
            for path in sorted(used):
                walk.add(path, dependency=True)
        progress("parse", index, len(units))
        progress("elaborate", index, len(units))
    direct_rtl = [path for path in explicit if Path(path).suffix.lower() in RTL_SUFFIXES]
    if not any(design.candidate["path"] in explicit for design in designs) and len(direct_rtl) == 1:
        path = direct_rtl[0]
        if Path(path).suffix.lower() in HEADER_SUFFIXES:
            designs = [_Design(_candidate("header", path, digest(path)[:24], reasons=["No standalone module"]))]
    if walk.truncated:
        walk.issues.append(issue("SCAN_LIMIT", "The scan reached an input limit"))
    designs.sort(key=lambda design: (design.candidate["path"] not in explicit,
                                     design.candidate["kind"] != "project", design.candidate["path"],
                                     design.candidate.get("line", 0), design.candidate["id"]))
    intent, selected = _choose(designs, explicit, folders, walk.truncated, walk.issues)
    result = {
        "scanId": scan_id, "fingerprint": digest(targets, limits, walk.files),
        "intent": intent, "candidates": [design.candidate for design in designs],
        "selectedIds": selected, "issues": walk.issues, "truncated": walk.truncated,
    }
    return _Scan(result, targets, limits, inventory, walk.files,
                 {design.candidate["id"]: design for design in designs})


_SCANS: OrderedDict[str, _Scan] = OrderedDict()


def _nonempty(value):
    return isinstance(value, str) and bool(value) and "\0" not in value


def inspect_targets(scan_id, targets, limits, on_progress: Callable):
    if not _nonempty(scan_id) or not isinstance(targets, list) or not isinstance(limits, dict):
        raise ValueError("Expected a scanId, a list of targets, and scan limits")
    if limits.keys() - _LIMITS.keys() or any(type(value) is not int or value < 1 for value in limits.values()):
        raise ValueError("Scan limits must contain positive integer files, bytes and depth")
    limits = {**_LIMITS, **limits}
    unique = {}
    for target in targets:
        if (not isinstance(target, dict) or target.keys() != {"path", "kind", "explicit"}
                or not _nonempty(target["path"]) or target["kind"] not in ("file", "folder")
                or type(target["explicit"]) is not bool):
            raise ValueError("Each target requires a path, file/folder kind and explicit flag")
        path = str(Path(target["path"]).resolve())
        kind = "folder" if Path(path).is_dir() else "file" if Path(path).is_file() else target["kind"]
        key = path, kind
        unique[key] = {"path": path, "kind": kind, "explicit": target["explicit"]
                       or unique.get(key, {}).get("explicit", False)}
    targets = list(unique.values())

    def progress(phase, done, total=None):
        on_progress({"scanId": scan_id, "phase": phase, "done": done,
                     **({"total": total} if total is not None else {})})

    native = optional_module("rtl_studio.parser.smart_open")
    if native is not None:
        raw_inspection = native.inspect_targets(scan_id, targets, limits, on_progress)
        inspection = raw_inspection.to_dict() if hasattr(raw_inspection, "to_dict") else raw_inspection
        result = {key: inspection[key] for key in (
            "scanId", "fingerprint", "intent", "candidates", "selectedIds", "issues", "truncated",
        )}
        scan = _Scan(result, targets, limits, native=native, inspection=inspection)
    else:
        progress("walk", 0)
        scan = _scan_baseline(scan_id, targets, limits, progress)
    _remember(_SCANS, scan_id, scan, 16)
    return scan.result


def analyze_configured_instance(project, package, instance):
    """Elaborate a placed instance in its compilation unit with its overrides."""
    from pyslang import syntax

    from rtl_studio.parser.hierarchy import _hierarchy_node
    from rtl_studio.parser.slang_parser import _compile

    module = instance.module_name
    settings = package or project.settings
    files = package.rtl_files if package else project.ordered_rtl_files()
    if not files:
        return None
    native = optional_module("rtl_studio.parser.smart_open")
    if native is not None:
        inputs = {"files": files, "include_paths": settings.include_paths, "defines": settings.defines,
                  "top": module}
        return _hierarchy_record(native.analyze_instance(inputs, [], instance.parameter_overrides))
    manager, trees, options, _ = _read_sources(files, settings.include_paths, settings.defines)
    top = next(name for index in count() if (name := f"__soc_preview_{index}") not in project.modules)
    params = ", ".join(f".{name}({value})" for name, value in instance.parameter_overrides.items())
    text = f"module {top}; {module} #({params}) ip(); endmodule"
    tree = syntax.SyntaxTree.fromText(text, manager, name=top, options=options)
    compilation = _compile([*trees, tree], [top])
    parent = next((symbol for symbol in compilation.getRoot().topInstances if symbol.name == top), None)
    if parent is None:
        return None
    child = parent.body.find("ip")
    if child is None:
        return None
    return _hierarchy_node(child, manager, parent.hierarchicalPath, 32, set())


def _scan_selection(scan_id, fingerprint, intent, candidate_ids):
    if (not _nonempty(scan_id) or not _nonempty(fingerprint) or intent not in _INTENTS
            or not isinstance(candidate_ids, list) or not candidate_ids
            or any(not _nonempty(item) for item in candidate_ids) or len(set(candidate_ids)) != len(candidate_ids)):
        raise ValueError("Expected a scan ID, fingerprint, supported intent and unique candidate IDs")
    scan = _SCANS.get(scan_id)
    if scan is None:
        raise RpcError(-32013, "This target scan has expired", retryable=True)
    if fingerprint != scan.result["fingerprint"]:
        raise RpcError(-32010, "The inspected targets have changed", retryable=True)
    candidates = {item["id"]: item for item in scan.result["candidates"]}
    if any(item not in candidates for item in candidate_ids):
        raise ValueError("A selected candidate is not part of this scan")
    if scan.result["truncated"]:
        raise RpcError(-32011, "The target scan is incomplete", issues=scan.result["issues"], retryable=True)
    kinds = {candidates[item]["kind"] for item in candidate_ids}
    if intent == "composition":
        if kinds - {"wrapper", "leaf", "composition"}:
            raise ValueError("A composition requires RTL module candidates")
    elif kinds != {intent} or len(candidate_ids) != 1:
        raise ValueError(f"The {intent} intent requires one matching candidate")
    if scan.native is None:
        current = _InputWalk(scan.limits)
        current.visit(scan.targets)
        if current.files != scan.inventory or any(
            file_digest(path) != checksum for path, checksum in scan.dependencies.items()
        ):
            raise RpcError(-32010, "The inspected targets have changed", retryable=True)
        designs = [scan.designs[item] for item in candidate_ids]
    else:
        designs = _resolve_native(scan, scan_id, candidate_ids, intent)
    return scan, designs


def _hierarchy_record(data):
    keys = {item.name for item in fields(HierarchyNode)} - {"children"}
    return HierarchyNode(**{key: data[key] for key in keys & data.keys()},
                         children=[_hierarchy_record(child) for child in data.get("children", [])])


def _resolve_native(scan, scan_id, candidate_ids, intent):
    try:
        params = inspect.signature(scan.native.resolve_design).parameters
        if "inspection" in params:
            resolved = scan.native.resolve_design(scan_id, candidate_ids, intent, inspection=scan.inspection)
        else:
            resolved = scan.native.resolve_design(scan_id, candidate_ids, intent)
    except ValueError as error:
        raise RpcError(-32010, str(error), retryable=True) from error
    resolved = resolved.to_dict() if hasattr(resolved, "to_dict") else resolved
    designs = []
    for candidate in resolved["candidates"]:
        unit = scan.inspection["units"].get(candidate["unitId"], {})
        root = resolved["hierarchies"].get(candidate["id"])
        designs.append(_Design(
            candidate, unit.get("rtl_files", []), unit.get("include_paths", []), unit.get("defines", []),
            unit.get("filelist") or "", _hierarchy_record(root) if root else None, unit.get("contexts", []),
        ))
    return designs


def _make_composition(designs, draft_path, project=None):
    tops = [design.candidate["top"] for design in designs]
    if len(set(tops)) != len(tops):
        raise RpcError(-32012, "Selected candidates contain competing definitions of the same top")
    if project is None:
        reserved = set(tops)
        for design in designs:
            if design.root:
                reserved.update(_module_names(design.root))
        top = next(name for index in count() if (name := f"soc_top_{index}" if index else "soc_top") not in reserved)
        project = _StitchProject(draft_path, ProjectSettings(top_module_name=top, wrapper_language="sv"),
                                 f"{top}.generated.sv")
    if not isinstance(project, _StitchProject):
        raise ValueError("Adding targets requires an editable YAML project")
    for design in designs:
        candidate = design.candidate
        if not design.files:
            raise RpcError(-32011, f"No compilation inputs for {candidate['top']!r}", retryable=True)
        if candidate["unresolved"]:
            raise RpcError(-32011, f"Unresolved dependencies for {candidate['top']!r}", retryable=True)
        try:
            source = design.manifest or _module_sources(design)
            package = next((package for package in project.ip_packages.values()
                            if package.top_module == candidate["top"] and (
                                package.filelist_path == source if isinstance(source, str)
                                else set(package.rtl_files) == set(source)
                            )), None)
            package = package or import_stitch_ip(project, source, top_module=candidate["top"])
        except ValueError as error:
            raise RpcError(-32012, str(error)) from error
        if not any(name == package.ip_name for name in project.instance_packages.values()):
            instance = project.add_instance(package.top_module)
            project.instance_packages[instance.instance_name] = package.ip_name
            positions = project.saved_positions or {}
            index = len(project.instances) - 1
            project.saved_positions = {**positions, instance.instance_name: {
                "x": 360 * (index % 2), "y": 360 * (index // 2),
            }}
    return project


def _module_names(root):
    yield root.module_name
    for child in root.children:
        yield from _module_names(child)


def _module_sources(design):
    if len(design.files) <= 1:
        return design.files
    from rtl_studio.parser.slang_parser import parse_files

    modules = parse_files(design.files, design.include_paths, design.defines).modules
    known_files = {module.source_file for module in modules.values()}
    needed = set()
    pending = [design.candidate["top"]]
    seen = set()
    while pending:
        name = pending.pop()
        if name not in seen and name in modules:
            seen.add(name)
            needed.add(modules[name].source_file)
            pending.extend(modules[name].dependencies)
    if design.root is not None:
        pending_nodes = [design.root]
        while pending_nodes:
            node = pending_nodes.pop()
            needed.add(node.source_file)
            pending_nodes.extend(node.children)
    return [
        path for path in design.files
        if path in needed or (path not in known_files and Path(path).suffix.lower() not in HEADER_SUFFIXES)
    ] or design.files


def open_smart(scan_id, fingerprint, intent, candidate_ids, draft_path, bundle_buses, add_to=None):
    if not _nonempty(draft_path) or not isinstance(bundle_buses, bool):
        raise ValueError("Expected a logical draftPath and boolean bundleBuses")
    path = Path(os.path.abspath(draft_path))
    scan, designs = _scan_selection(scan_id, fingerprint, intent, candidate_ids)
    if any(Path(design.candidate["path"]) == path for design in designs) and intent != "project":
        raise RpcError(-32012, "The draft path overlaps a selected input")
    if add_to is not None:
        validate_doc(add_to)
        if intent in ("project", "header"):
            raise ValueError("Adding targets requires RTL module candidates")
        destination = Path(os.path.abspath(add_to["filePath"]))
        base = load_stitch_yaml(destination, text_override=add_to["text"])
        if not base.lossless:
            raise RpcError(-32011, "A partial model cannot accept new targets", issues=spec_issues(base))
        before = snapshot_spec(base.project) if isinstance(base.project, _StitchProject) else None
        project = _make_composition(designs, destination, project=base.project)
        from .yaml_spec import edit_stitch_yaml

        text = edit_stitch_yaml(base, add_to["text"], before)
        loaded = load_stitch_yaml(destination, text_override=text)
        loaded.issues.extend(scan.result["issues"])
        return loaded, text, "draft", None
    design = designs[0]
    candidate = design.candidate
    if intent == "project":
        try:
            text = read_project_text(candidate["path"])
            loaded = load_stitch_yaml(candidate["path"], text_override=text)
        except (OSError, ValueError, TypeError) as error:
            raise RpcError(-32011, str(error), issues=scan.result["issues"], retryable=True) from error
        loaded.issues.extend(scan.result["issues"])
        return loaded, text, "existing", getattr(loaded.project, "original_rtl", None)
    if intent == "header":
        from .yaml_spec import LoadedSpec

        original = Path(candidate["path"])
        project = _StitchProject(path, ProjectSettings(top_module_name="header_view"), "")
        loaded = LoadedSpec(project, None, {}, {}, read_project_text(original), [], rtl_path=original,
                            issues=list(scan.result["issues"]), lossless=False)
        return loaded, "", "inspect", None
    if intent == "wrapper":
        return _open_wrapper(design, path, scan.result["issues"])
    project = _make_composition(designs, path)
    text = dump_stitch_yaml(project)
    loaded = load_stitch_yaml(path, text_override=text)
    loaded.issues.extend(scan.result["issues"])
    return loaded, text, "draft", None


def _open_wrapper(design, path, scan_issues):
    candidate = design.candidate
    original = candidate["path"]
    options = {"include_paths": design.include_paths, "defines": design.defines}
    try:
        project, report = reverse_import_top(design.files, candidate["top"], **options)
        loaded = load_rtl_preview(project, original, design.files, warnings=[], **options)
    except (ValueError, OSError, StopIteration) as error:
        raise RpcError(-32011, str(error), issues=scan_issues, retryable=True) from error
    project.path = path
    project.original_rtl = original
    project.input_manifests = [design.manifest] if design.manifest else []
    suffix = ".v" if project.settings.wrapper_language == "verilog" else ".sv"
    project.output = f"{candidate['top']}.generated{suffix}"
    loaded.yaml_path = path
    loaded.issues = [*scan_issues, *reverse_issues(report, original)]
    loaded.lossless = project.lossless = getattr(
        report, "lossless", not (report.warnings or report.unmapped_expressions),
    ) and not candidate["unresolved"]
    loaded.rtl_root = design.root
    # Partially mapped imports can be saved as labeled models. Their source
    # view remains available even when the current graph cannot be serialized.
    try:
        text = dump_stitch_yaml(project)
        draft = load_stitch_yaml(path, text_override=text)
        if _design_signature(project) != _design_signature(draft.project):
            raise ValueError("Imported graph does not round-trip through YAML")
    except (ValueError, OSError) as error:
        loaded.issues.append(issue("UNSERIALIZABLE_IMPORT", str(error), path=original))
        text = ""
        loaded.lossless = False
    return loaded, text, "inspect", original


def validate_doc(doc):
    if (not isinstance(doc, dict) or doc.keys() != {"filePath", "text", "bundleBuses"}
            or not _nonempty(doc["filePath"]) or not isinstance(doc["text"], str)
            or not isinstance(doc["bundleBuses"], bool)):
        raise ValueError("Expected filePath, text and boolean bundleBuses")


def _design_signature(project):
    return (
        project.settings.top_module_name,
        [(port.port_name, port.direction, port.width, port.effective_range, port.signed, port.data_type)
         for port in project.top_ports.values()],
        [(instance.instance_name, instance.module_name, instance.parameter_overrides, instance.status,
          [(port.port_name, port.direction, port.width, port.effective_range, port.signed, port.data_type)
           for port in instance.resolved_ports]) for instance in project.instances.values()],
        {(conn.source, conn.destination, conn.width_mapping, conn.mapping_msb, conn.mapping_lsb,
          conn.mapping_custom, conn.invert, project.nets[conn.net_id].net_name)
         for conn in project.connections.values()},
        project.tie_offs, project.concats, project.waivers, getattr(project, "saved_positions", None),
    )


def prepare_save_as(file_path, text, bundle_buses, destination, original_rtl=None):
    validate_doc({"filePath": file_path, "text": text, "bundleBuses": bundle_buses})
    if not _nonempty(destination) or (original_rtl is not None and not _nonempty(original_rtl)):
        raise ValueError("Expected destination and optional originalRtl paths")
    requested = Path(os.path.abspath(destination))
    target = requested.parent.resolve() / requested.name
    if os.path.lexists(requested) or os.path.lexists(target):
        raise RpcError(-32012, f"Save As destination already exists: {requested}")
    if not text.strip():
        raise RpcError(-32011, "Cannot save an empty or unserializable model")
    loaded = load_stitch_yaml(file_path, text_override=text)
    project = loaded.project
    if original_rtl:
        project.original_rtl = str(Path(original_rtl).resolve())
    inputs = set(project_inputs(loaded, text))
    if getattr(project, "original_rtl", ""):
        inputs.add(project.original_rtl)
    if str(target) in inputs or (loaded.yaml_path and os.path.lexists(loaded.yaml_path)
                                 and target == loaded.yaml_path.resolve()):
        raise RpcError(-32012, f"Save As destination conflicts with a project input: {target}")
    top = project.settings.top_module_name
    extension = ".v" if project.settings.wrapper_language == "verilog" else ".sv"
    for index in count():
        suffix = f".{index}" if index else ""
        output = target.with_name(f"{top}.generated{suffix}{extension}")
        if str(output) not in inputs and output != target and not os.path.lexists(output):
            break
    project.path = target
    project.output = str(output)
    signature = _design_signature(project)
    updated = dump_stitch_yaml(project)
    rebased = load_stitch_yaml(target, text_override=updated)
    if _design_signature(rebased.project) != signature or project_inputs(rebased, updated) != sorted(inputs):
        raise RpcError(-32011, "Rebasing changed the project model or its inputs", issues=spec_issues(rebased))
    return rebased, updated, str(output)


def validate_scope(project, scope):
    if (not isinstance(scope, dict) or scope.keys() - {"mode", "owners", "groups", "domains"}
            or scope.get("mode") not in ("auto", "exact", "clk-rst", "bus")
            or not isinstance(scope.get("owners"), list)
            or any(not _nonempty(owner) or owner not in ("TOP", *project.instances) for owner in scope["owners"])):
        raise ValueError("Invalid stitch scope mode or owners")
    owners = sorted(set(scope["owners"]))
    domains = scope.get("domains", {})
    if (not isinstance(domains, dict) or any(
        (owner not in ("TOP", *project.instances) and project.get_endpoint(owner) is None) or not _nonempty(domain)
        for owner, domain in domains.items()
    )):
        raise ValueError("Stitch domains must map known owners to nonempty domain names")
    groups = scope.get("groups")
    if groups is not None and (not isinstance(groups, list) or len(groups) != 2
                               or any(not _nonempty(group) for group in groups) or groups[0] == groups[1]):
        raise ValueError("Stitch groups must contain two distinct group IDs")
    return {**scope, "owners": owners, **({"domains": domains} if domains else {})}


def _owner(endpoint):
    is_top, owner, _ = parse_endpoint_ref(endpoint)
    return "TOP" if is_top else owner


def _active_low(name):
    return name.lower().endswith("n")


def _fallback_plan(project, scope):
    """Conservative v2.0 adapters for the separately developed stitch engine."""
    from rtl_studio.core.smart_wiring import _pins

    mode = scope["mode"]
    owners = set(scope["owners"])
    pins = [pin for pin in _pins(project) if not owners or pin.owner in owners]
    drivers = defaultdict(list)
    for pin in pins:
        if pin.drives:
            drivers[pin.port.port_name].append(pin)
    proposals = {}
    domains = scope.get("domains", {})

    def propose(source, target, rule, confidence="high", ambiguity=False):
        key = source, target
        if key in proposals:
            return
        src, dst = map(project.get_endpoint, key)
        options = []
        status = "blocked"
        src_owner, dst_owner = _owner(source), _owner(target)
        verdict = project.connection_engine.validate(source, target)
        reason = verdict.message
        if any((conn.source, conn.destination) == key for conn in project.connections.values()):
            status, reason = "already", "The endpoints are already connected"
        elif ambiguity:
            reason = "Multiple possible drivers"
        elif domains.get(source, domains.get(src_owner)) != domains.get(target, domains.get(dst_owner)):
            reason = "The owners have different or unspecified domains"
        elif any(owner != "TOP" and has_intentional_float_waiver(project, owner, port.port_name)
                 for owner, port in ((src_owner, src), (dst_owner, dst)) if port is not None):
            reason = "An endpoint is marked NC"
        elif verdict.ok:
            status = "ready" if confidence == "high" else "review"
            reason = rule
        elif verdict.error_code == "WIDTH_MISMATCH" and (options := allowed_width_mappings(src, dst)):
            status = "width"
        proposals[key] = {
            "id": digest(source, target, rule)[:24], "source": source, "target": target, "rule": rule, "reason": reason,
            "status": status, "confidence": confidence, "checked": status == "ready",
            "sourceWidth": src.width if src else None, "targetWidth": dst.width if dst else None,
            "allowedMappings": options,
        }

    if mode in ("auto", "clk-rst"):
        timing_drivers = defaultdict(list)
        for pin in pins:
            timing = _clock_kind(pin.ref)
            if timing and pin.drives and pin.port.width == 1:
                timing_drivers[timing].append(pin)
        for pin in pins:
            timing = _clock_kind(pin.ref)
            if not timing or not pin.receives or pin.port.width != 1:
                continue
            matches = [driver for driver in timing_drivers[timing] if driver.owner != pin.owner]
            for driver in matches:
                opposite = timing == "rst" and _active_low(driver.ref) != _active_low(pin.ref)
                propose(driver.ref, pin.ref, "Clock broadcast" if timing == "clk" else "Reset broadcast",
                        ambiguity=len(matches) > 1)
                if opposite and proposals[driver.ref, pin.ref]["status"] != "already":
                    proposals[driver.ref, pin.ref].update(
                        status="blocked", reason="Reset polarity differs", checked=False, allowedMappings=[],
                    )
    if mode in ("auto", "exact"):
        for pin in pins:
            if not pin.receives or _clock_kind(pin.ref):
                continue
            matches = [driver for driver in drivers[pin.port.port_name] if driver.owner != pin.owner]
            for driver in matches:
                propose(driver.ref, pin.ref, "Exact name match", ambiguity=len(matches) > 1)
    if mode in ("auto", "bus"):
        if groups := scope.get("groups"):
            pairs = [resolve_bus_groups(project, *groups)]
        else:
            groups = [group for group in detect_bus_groups(project) if not owners or group["owner"] in owners]
            pairs = [(left["ports"], right["ports"]) for left, right in combinations(groups, 2)
                     if left["owner"] != right["owner"] and left["protocol"] == right["protocol"]]
        for first, second in pairs:
            if owners and any(_owner(ref) not in owners for ref in (*first, *second)):
                raise ValueError("The selected bus groups are outside the stitch owners")
            bus = plan_bus_connection(project, first, second)
            for pair in (*bus.matched, *bus.width_mismatches):
                if not (_clock_kind(pair.source) or _clock_kind(pair.target)):
                    propose(pair.source, pair.target, "Bus / interface bundle", confidence="medium")

    competing = defaultdict(set)
    for source, target in proposals:
        competing[target].add(source)
    for row in proposals.values():
        if len(competing[row["target"]]) > 1 and row["status"] != "already":
            row.update(status="blocked", reason="Multiple possible drivers", checked=False, allowedMappings=[])
    rows = [proposals[key] for key in sorted(proposals)]
    matched = {row["target"] for row in rows}
    return {
        "rows": rows, "issues": [],
        "unmatched": sorted(pin.ref for pin in pins if pin.receives and pin.ref not in matched),
        "planned": sum(row["status"] in ("ready", "review", "width") for row in rows),
        "skipped": sum(row["status"] in ("blocked", "already") for row in rows),
    }


_BASED_LITERAL = re.compile(r"^(?:(\d+))?'([sS]?)([bBdDhHoO])([0-9a-fA-F_xXzZ?]+)$", re.ASCII)
_BASE_DIGITS = {
    "b": frozenset("01xz?_"),
    "o": frozenset("01234567xz?_"),
    "d": frozenset("0123456789_"),
    "h": frozenset("0123456789abcdefxz?_"),
}


def validate_tie_off_literal(value, width, language="verilog"):
    """Validate a single Verilog/SV tie-off constant, delegating to core when present."""
    native = optional_module("rtl_studio.core.stitch_plan")
    if native is not None and hasattr(native, "validate_literal"):
        verdict = native.validate_literal(value, width, language)
        if isinstance(verdict, tuple):
            ok, message = verdict
            if not ok:
                raise ValueError(message)
        return
    if re.fullmatch(r"'(?:[01xzXZ])", value, re.ASCII):
        return
    if re.fullmatch(r"\d[\d_]*", value, re.ASCII):
        return
    match = _BASED_LITERAL.fullmatch(value)
    if not match:
        raise ValueError(f"Invalid Verilog constant: {value!r}")
    size_text, _, base, digits = match.groups()
    if size_text is not None and int(size_text) < 1:
        raise ValueError(f"Invalid Verilog constant width: {value!r}")
    stripped = digits.replace("_", "").lower()
    if not stripped:
        raise ValueError(f"Invalid Verilog constant: {value!r}")
    allowed = _BASE_DIGITS[base.lower()]
    if base.lower() == "d" and stripped in ("x", "z", "?"):
        return
    if any(char not in allowed for char in stripped):
        raise ValueError(f"Invalid base-{base.lower()} digit in Verilog constant: {value!r}")


def stitch_plan(project, scope, fingerprint):
    scope = validate_scope(project, scope)
    native = optional_module("rtl_studio.core.stitch_plan")
    if native is not None:
        stitch_error = getattr(native, "StitchPlanError", ())
        try:
            result = native.plan_stitch(project, scope)
        except stitch_error as error:
            raise RpcError(error.code, str(error), retryable=error.code == -32010) from error
    else:
        result = _fallback_plan(project, scope)
    payload = result if isinstance(result, dict) else result.to_dict()
    plan_id = digest("stitch-v1", fingerprint, scope, payload["rows"])
    return {**payload, "planId": plan_id, "fingerprint": fingerprint}, native, result


def validate_choices(selected):
    if not isinstance(selected, list):
        raise ValueError("Expected a list of selected stitch rows")
    ids = set()
    for choice in selected:
        if (not isinstance(choice, dict) or choice.keys() - {"id", "widthMapping", "msb", "lsb", "customPad"}
                or not _nonempty(choice.get("id")) or choice["id"] in ids
                or ("widthMapping" in choice and choice["widthMapping"] not in tuple(WidthMapping))
                or any(type(choice[key]) is not int or choice[key] < 0 for key in ("msb", "lsb") if key in choice)
                or ("customPad" in choice and not _nonempty(choice["customPad"]))):
            raise ValueError("Each stitch choice requires a unique row ID and valid mapping fields")
        ids.add(choice["id"])


def apply_stitch(project, plan, native, native_plan, selected):
    rows = {row["id"]: row for row in plan["rows"]}
    for choice in selected:
        row = rows.get(choice["id"])
        if row is None:
            raise ValueError("Unknown stitch row ID")
        if row["status"] not in ("ready", "review", "width"):
            raise RpcError(-32012, f"Cannot apply stitch row: {row['reason']}")
        mapping = choice.get("widthMapping", WidthMapping.FULL)
        if row["status"] == "width" and mapping not in row["allowedMappings"]:
            raise ValueError("The selected stitch row requires a supported width mapping")
        if row["status"] != "width" and (mapping != WidthMapping.FULL or choice.keys() & {"msb", "lsb", "customPad"}):
            raise ValueError("A matched stitch row does not require a width mapping")
    try:
        with project.transaction("Apply stitch selection"):
            if native is not None:
                stitch_error = getattr(native, "StitchPlanError", ())
                try:
                    outcome = native.apply_stitch(project, native_plan, selected)
                    return outcome["applied"] if isinstance(outcome, dict) else getattr(outcome, "applied", outcome)
                except stitch_error as error:
                    raise RpcError(error.code, str(error), retryable=error.code == -32010) from error
            for choice in selected:
                row = rows[choice["id"]]
                project.connection_engine.connect(
                    row["source"], row["target"], choice.get("widthMapping", WidthMapping.FULL),
                    choice.get("msb"), choice.get("lsb"), choice.get("customPad"),
                )
    except ConnectionValidationError as error:
        raise RpcError(-32012, str(error), {"reason": error.result.error_code}) from error
    return len(selected)
