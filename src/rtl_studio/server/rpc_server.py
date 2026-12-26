"""Newline-delimited JSON-RPC 2.0 service for SoC Composer editors."""

from __future__ import annotations

import contextlib
import inspect
import itertools
import json
import logging
import os
import re
import sys
import tempfile
from collections import OrderedDict
from contextvars import ContextVar
from copy import copy, deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

from rtl_studio import __version__
from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.bus_connect import apply_bus_connection, plan_bus_connection
from rtl_studio.core.bus_templates import (
    NamingConvention, TeamConventions, resolve_bus_templates, resolve_naming_convention,
)
from rtl_studio.core.connection_engine import ConnectionEngine, ConnectionValidationError
from rtl_studio.core.models import (
    ConnectionStatus, InstanceStatus, NetType, PortDirection, WidthMapping, parse_endpoint_ref,
)
from rtl_studio.core.smart_wiring import (
    allowed_width_mappings, apply_wiring_plan, plan_bus_bundle_match,
    plan_clock_reset_broadcast, plan_exact_name_match,
)
from rtl_studio.core.sv_interface import connect_interface, disconnect_interface, parse_interface_port
from rtl_studio.core.table_io import export_connection_table, import_connection_table
from rtl_studio.generator.ipxact_export import _infer_project_bus_interfaces, write_project_ipxact
from rtl_studio.generator.review_pack import ReviewPackOptions, build_review_pack, write_review_pack
from rtl_studio.generator.surgical_patch import apply_project_surgical_patch
from rtl_studio.generator.verilator import run_verilator_lint, verilator_version
from rtl_studio.generator.wrapper_gen import GenerationOptions, normalize_output_path
from rtl_studio.parser.dependency import collect_source_inputs
from rtl_studio.parser.hierarchy import analyze_hierarchy, analyze_project_hierarchy
from rtl_studio.parser.ipxact import ipxact_to_ip_package, ipxact_to_module_info, parse_ipxact_file
from rtl_studio.parser.reverse_import import reverse_import_top
from rtl_studio.parser.sync_diff import apply_ip_sync_migrations, compute_ip_sync_diff

from .protocol import build_canvas_state, instance_package, resolve_bus_groups
from .smart_session import (
    RpcError as _RpcError, apply_stitch, inspect_targets, open_smart, prepare_save_as, project_inputs,
    reverse_issues, snapshot_fingerprint, stitch_plan, validate_choices, validate_doc, validate_tie_off_literal,
)
from .yaml_spec import (
    INTENTIONAL_NC_REASON, _StitchProject, _editor_name_available, _existing_package_for, _wrapper_lines,
    connect_bus, dump_stitch_yaml, edit_layout, edit_regions, edit_stitch_yaml, find_sub_spec, import_stitch_ip,
    import_stitch_sources, is_legacy_text, layout_positions, load_rtl_preview, load_stitch_yaml, normalize_regions,
    parse_bus_template_dict, parse_naming_dict, promote_top_port, read_project_text, reconcile_wrapper,
    rename_stitch_net, rename_top_port, render_wrapper, require_instance_port, snapshot_spec, wrapper_path,
)

_LOG = logging.getLogger(__name__)
_ABSENT = object()
_TIE_OFF_CONSTANT = re.compile(r"\d+'[bBdDhHoO][0-9a-fA-F_xXzZ?]+|'[01xzXZ]|\d+", re.ASCII)
_LAYOUT_CACHE = OrderedDict()
_BASELINE_CACHE = OrderedDict()
_NOTIFY = ContextVar("rpc_notify", default=lambda method, params: None)


def _atomic_write(path, content, *, replace=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            if replace and path.exists():
                temporary.chmod(path.stat().st_mode & 0o777)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def _loaded(filePath, text=None):
    if text is None:
        filePath = Path(filePath).resolve()
    text = read_project_text(filePath) if text is None else text
    return load_stitch_yaml(filePath, text_override=text), text


def _state(loaded, bundle_buses):
    return build_canvas_state(loaded, DrcChecker.run(loaded.project), bundle_buses=bundle_buses)


def _remember_snapshot(key, loaded, payload):
    _LAYOUT_CACHE[key] = (loaded, deepcopy(payload))
    _LAYOUT_CACHE.move_to_end(key)
    while len(_LAYOUT_CACHE) > 4:
        _LAYOUT_CACHE.popitem(last=False)


def _cache_path(path):
    try:
        return Path(path).resolve()
    except OSError:
        return Path(os.path.abspath(path))


def _remember_baseline(path, text, loaded):
    if path is None or loaded.rtl_path is not None:
        return
    key = _cache_path(path)
    _BASELINE_CACHE[key] = (text, deepcopy(loaded))
    _BASELINE_CACHE.move_to_end(key)
    while len(_BASELINE_CACHE) > 8:
        _BASELINE_CACHE.popitem(last=False)


def _baseline_loaded(filePath, text=None):
    path = Path(filePath).resolve() if text is None else Path(os.path.abspath(filePath))
    original = read_project_text(path) if text is None else text
    cached = _BASELINE_CACHE.get(_cache_path(path))
    if cached is not None and cached[0] == original:
        return deepcopy(cached[1]), original
    return load_stitch_yaml(path, text_override=original), original


def _response(loaded, text, bundle_buses, *, cache=True):
    paths = project_inputs(loaded, text)
    state = _state(loaded, bundle_buses)
    payload = {
        "state": state, "yamlText": text, "fingerprint": snapshot_fingerprint(loaded, text, paths),
        "inputPaths": paths, "issues": state["issues"], "lossless": loaded.lossless,
    }
    if cache and loaded.yaml_path and loaded.rtl_path is None:
        _remember_snapshot((loaded.yaml_path, bundle_buses), loaded, payload)
        _remember_baseline(loaded.yaml_path, text, loaded)
    return payload


def _edit(file_path, text, bundle_buses, operation, **options):
    loaded, original = _loaded(file_path, text)
    return _edit_loaded(loaded, original, bundle_buses, operation, **options)


def _edit_loaded(loaded, original, bundle_buses, operation, *, reelaborated_instance=None, renamed_instance=None,
                 cache=True):
    file_path = loaded.yaml_path
    before = None if is_legacy_text(file_path, original) else snapshot_spec(loaded.project)
    result = operation(loaded.project) or {}
    if result.get("needsWidthMapping"):
        return result
    revised = edit_stitch_yaml(loaded, original, before, reelaborated_instance=reelaborated_instance,
                               renamed_instance=renamed_instance)
    current = loaded if revised == original else load_stitch_yaml(file_path, text_override=revised)
    return {**_response(current, revised, bundle_buses, cache=cache), **result}


def _ping():
    return {
        "ok": True,
        "version": __version__,
        "pyslang": version("pyslang"),
        "verilator": verilator_version(),
        "methods": sorted(_METHODS.keys()),
    }


def _capabilities():
    return {"api": 1, "canvas": 2, "methods": sorted(_METHODS), "pyslang": version("pyslang"),
            "backendVersion": __version__}


def _inspect_targets(scanId, targets, limits):
    return inspect_targets(scanId, targets, limits, lambda params: _NOTIFY.get()("workspace.scanProgress", params))


def _open_smart(scanId, fingerprint, intent, candidateIds, draftPath, bundleBuses, addTo=None):
    loaded, text, mode, original = open_smart(scanId, fingerprint, intent, candidateIds, draftPath, bundleBuses, addTo)
    if mode == "inspect":
        state = _response(loaded, text, bundleBuses, cache=False)
        state["state"]["hierarchyContext"].update(mode="readonly_rtl", canPromoteEditable=bool(text))
    else:
        state = _response(loaded, text, bundleBuses)
    return {**state, "mode": mode, **({"originalRtl": original} if original else {})}


def _prepare_save_as(filePath, text, bundleBuses, destination, originalRtl=None):
    loaded, updated, output = prepare_save_as(filePath, text, bundleBuses, destination, originalRtl)
    return {**_response(loaded, updated, bundleBuses), "outputPath": output}


def _plan_stitch(filePath, text, bundleBuses, scope):
    validate_doc({"filePath": filePath, "text": text, "bundleBuses": bundleBuses})
    loaded, _ = _loaded(filePath, text)
    fingerprint = snapshot_fingerprint(loaded, text, project_inputs(loaded, text))
    plan, _, _ = stitch_plan(loaded.project, scope, fingerprint)
    return plan


def _apply_stitch(filePath, text, bundleBuses, scope, planId, fingerprint, selected):
    validate_doc({"filePath": filePath, "text": text, "bundleBuses": bundleBuses})
    validate_choices(selected)
    if not isinstance(planId, str) or not planId or not isinstance(fingerprint, str) or not fingerprint:
        raise ValueError("Expected a planId and fingerprint")
    try:
        loaded, _ = _loaded(filePath, text)
        current = snapshot_fingerprint(loaded, text, project_inputs(loaded, text))
    except (OSError, ValueError) as error:
        raise _RpcError(-32010, f"The stitch inputs changed: {error}", retryable=True) from error
    if current != fingerprint:
        raise _RpcError(-32010, "The stitch inputs changed", retryable=True)
    plan, native, native_plan = stitch_plan(loaded.project, scope, current)
    if plan["planId"] != planId:
        raise _RpcError(-32010, "The stitch plan no longer matches the current scope", retryable=True)
    if not selected:
        return {**_response(loaded, text, bundleBuses), "applied": 0}
    if not loaded.lossless:
        raise _RpcError(-32011, "A partial model cannot apply a stitch plan")
    return _edit_loaded(
        loaded, text, bundleBuses,
        lambda project: {"applied": apply_stitch(project, plan, native, native_plan, selected)},
    )


def _scan(workspaceRoot):
    root = Path(workspaceRoot).resolve()
    if not root.is_dir():
        raise ValueError(f"Workspace root is not a directory: {root}")
    projects, filelists = [], []
    for directory, subdirs, files in os.walk(root):
        subdirs[:] = sorted(name for name in subdirs if name not in {".git", ".venv", "node_modules", "__pycache__"})
        for name in files:
            lower = name.lower()
            path = str(Path(directory) / name)
            if lower.endswith((".soc.yaml", ".composer.yaml", ".stitch.yaml", ".rtlis", ".ldrit")) or lower == "soc_top.yaml":
                projects.append(path)
            elif lower.endswith(".f"):
                filelists.append(path)
    return {"projects": sorted(projects), "filelists": sorted(filelists)}


def _load(filePath, text=None, bundleBuses=True):
    loaded, original = _loaded(filePath, text)
    return _response(loaded, original, bundleBuses)


def _update(filePath, text, bundleBuses=True):
    return _load(filePath, text, bundleBuses)


@dataclass(frozen=True)
class _RtlInputs:
    files: list[str]
    include_paths: list[str]
    defines: list[str]

    @property
    def options(self):
        return {"include_paths": self.include_paths, "defines": self.defines}

    def hierarchy(self, module):
        return analyze_hierarchy(self.files, top_modules=[module], **self.options)


def _validate_instance_path(instance_path):
    if not isinstance(instance_path, list) or any(not isinstance(step, str) or not step for step in instance_path):
        raise ValueError("instancePath must be a list of nonempty instance names")


def _project_instance_rtl(project, name):
    instance = project.instances.get(name)
    if instance is None:
        raise ValueError(f"Unknown instance {name!r} in {project.settings.top_module_name!r}")
    package = instance_package(project, instance)
    if package is not None and package.rtl_files:
        inputs = _RtlInputs(package.rtl_files, package.include_paths, package.defines)
        report = inputs.hierarchy(instance.module_name)
        if report.roots and not report.unresolved_modules:
            return inputs, report
    inputs = _RtlInputs(project.ordered_rtl_files(), project.settings.include_paths, project.settings.defines)
    return inputs, inputs.hierarchy(instance.module_name)


def _sub_project_target(loaded, instance_path):
    project = loaded.project
    top = project.settings.top_module_name
    breadcrumb = [{"instance": top, "module": top, "sourceFile": str(wrapper_path(project)),
                   "specPath": str(loaded.yaml_path)}]
    for index, name in enumerate(instance_path):
        if project is not None:
            inputs, report = _project_instance_rtl(project, name)
        else:
            child = next((item for item in root.children if item.instance_name == name), None)
            if child is None:
                raise ValueError(f"Unknown instance {name!r} in {root.module_name!r}")
            report = inputs.hierarchy(child.module_name)
        root = next(iter(report.roots), None)
        if root is None or not root.source_file:
            raise ValueError(f"No RTL definition for {' / '.join(instance_path[:index + 1])}")
        sub_spec = find_sub_spec(root.source_file, root.module_name)
        breadcrumb.append({"instance": name, "module": root.module_name, "sourceFile": root.source_file,
                           "specPath": str(sub_spec) if sub_spec else ""})
        if sub_spec is not None and index < len(instance_path) - 1:
            project = load_stitch_yaml(sub_spec).project
        else:
            project = None
    return breadcrumb, inputs, sub_spec


def _hierarchy_result(loaded, breadcrumb, mode, bundle_buses):
    state = _state(loaded, bundle_buses)
    rtl_file, spec_path = state["wrapperPath"], state["yamlPath"]
    state["hierarchyContext"] = {
        "mode": mode, "canPromoteEditable": mode == "readonly_rtl", "rtlFile": rtl_file,
        "specPath": spec_path, "breadcrumb": breadcrumb,
    }
    return {"state": state, "breadcrumb": breadcrumb, "mode": mode, "rtlFile": rtl_file, "subSpecPath": spec_path}


def _inspect_hierarchy(filePath, instancePath, text=None, bundleBuses=True):
    _validate_instance_path(instancePath)
    root, _ = _loaded(filePath, text)
    if not instancePath:
        state = _state(root, bundleBuses)
        context = state["hierarchyContext"]
        return {"state": state, "breadcrumb": context["breadcrumb"], "mode": context["mode"],
                "rtlFile": context["rtlFile"], "subSpecPath": ""}
    breadcrumb, inputs, sub_spec = _sub_project_target(root, instancePath)
    if sub_spec is not None:
        return _hierarchy_result(load_stitch_yaml(sub_spec), breadcrumb, "editable", bundleBuses)
    target = breadcrumb[-1]
    project, report = reverse_import_top(inputs.files, target["module"], **inputs.options)
    loaded = load_rtl_preview(project, target["sourceFile"], inputs.files, warnings=report.warnings, **inputs.options)
    return _hierarchy_result(loaded, breadcrumb, "readonly_rtl", bundleBuses)


def _promote_sub_project(filePath, instancePath, text=None, bundleBuses=True):
    _validate_instance_path(instancePath)
    if not instancePath:
        raise ValueError("instancePath must select a sub-project to promote")
    root, _ = _loaded(filePath, text)
    breadcrumb, inputs, sub_spec = _sub_project_target(root, instancePath)
    if sub_spec is not None:
        loaded, yaml_text = _loaded(sub_spec)
    else:
        target = breadcrumb[-1]
        source = Path(target["sourceFile"])
        module = target["module"]
        sub_spec = source.with_name(f"{module}.soc.yaml")
        project, _ = reverse_import_top(inputs.files, module, **inputs.options)
        project.path = sub_spec
        output = wrapper_path(project)
        for count in itertools.count(1):
            if not output.exists() and output != source and str(output) not in inputs.files:
                break
            suffix = "generated" if count == 1 else f"generated.{count}"
            project.output = f"{module}.{suffix}{output.suffix}"
            output = wrapper_path(project)
        yaml_text = dump_stitch_yaml(project)
        load_stitch_yaml(sub_spec, text_override=yaml_text)
        _atomic_write(sub_spec, yaml_text, replace=False)
        loaded = load_stitch_yaml(sub_spec)
        target["specPath"] = str(sub_spec)
    result = _hierarchy_result(loaded, breadcrumb, "editable", bundleBuses)
    return {**result, "yamlText": yaml_text}


def _add_ip(filePath, sourcePath=None, text=None, ipName=None, autoInstantiate=False, bundleBuses=True, sourcePaths=None):
    raw_paths = []
    if sourcePath is not None:
        if not isinstance(sourcePath, str) or not sourcePath:
            raise ValueError("sourcePath must be a nonempty path string")
        raw_paths.append(sourcePath)
    if sourcePaths is not None:
        if not isinstance(sourcePaths, list) or any(not isinstance(item, str) or not item for item in sourcePaths):
            raise ValueError("sourcePaths must be a list of nonempty path strings")
        raw_paths.extend(sourcePaths)
    if not raw_paths:
        raise ValueError("Expected sourcePath or sourcePaths")

    def add(project):
        packages = import_stitch_sources(project, raw_paths, ip_name=ipName or "")
        if autoInstantiate:
            for package in packages:
                already_placed = any(
                    inst.module_name == package.top_module
                    and (
                        not isinstance(project, _StitchProject)
                        or project.instance_packages.get(inst.instance_name, package.ip_name) == package.ip_name
                    )
                    for inst in project.instances.values()
                )
                if not already_placed:
                    instance = project.add_instance(package.top_module)
                    if isinstance(project, _StitchProject):
                        project.instance_packages[instance.instance_name] = package.ip_name

    return _edit(filePath, text, bundleBuses, add)


def _instantiate_ip(filePath, moduleName=None, text=None, instanceName=None, params=None, bundleBuses=True,
                    packageId=None, position=None):
    if packageId is not None and (not isinstance(packageId, str) or not packageId):
        raise ValueError("packageId must identify an IP package")
    placement = layout_positions({"instance": position})["instance"] if position is not None else None

    def instantiate(project):
        module = moduleName
        if packageId is not None:
            package = project.ip_packages.get(packageId.removeprefix("ip:"))
            if package is None:
                catalog = packageId.removeprefix("ip:")
                if catalog not in project.modules or module is not None and module != catalog:
                    raise ValueError(f"Unknown packageId: {packageId!r}")
                module = catalog
            elif module is not None and module != package.top_module:
                raise ValueError("moduleName and packageId name different module definitions")
            else:
                module = package.top_module
        else:
            package = next((item for item in project.ip_packages.values() if item.top_module == module), None)
        if not isinstance(module, str) or not module:
            raise ValueError("Expected moduleName or packageId")
        if package is None:
            internal = any(module in item.module_names for item in project.ip_packages.values())
            candidates = () if internal else analyze_project_hierarchy(project).top_candidates
            if module not in candidates:
                raise ValueError(f"{module!r} is not an imported IP top module")
        instance = project.add_instance(module, instanceName, {name: str(value) for name, value in (params or {}).items()})
        if isinstance(project, _StitchProject):
            if package is not None:
                project.instance_packages[instance.instance_name] = package.ip_name
            if placement is not None:
                project.saved_positions = {**(project.saved_positions or {}), instance.instance_name: placement}
        elif placement is not None:
            raise ValueError("Manual layout requires a YAML project")

    return _edit(filePath, text, bundleBuses, instantiate)


def _require_instance(project, name):
    if name not in project.instances:
        raise ValueError(f"Unknown instance: {name!r}")
    return project.instances[name]


def _instance_edit(instance_name, new_name, params, *, preview=False):
    if not isinstance(instance_name, str) or (new_name is not None and not isinstance(new_name, str)):
        raise ValueError("Expected instance name strings")
    if params is not None and (
        not isinstance(params, dict) or any(not isinstance(key, str) or not isinstance(value, str)
                                           for key, value in params.items())
    ):
        raise ValueError("Instance overrides must be a mapping of parameter names to strings")

    def update(project):
        instance = _require_instance(project, instance_name)
        name = instance_name
        rename = new_name is not None and new_name != instance_name
        affected = sorted(
            conn.conn_id for conn in project.connections.values()
            if any(parse_endpoint_ref(endpoint)[1] == name for endpoint in (conn.source, conn.destination))
        ) if preview and (rename or params != instance.parameter_overrides) else []
        if params is not None:
            module = project.modules.get(instance.module_name)
            known = {param.name for param in module.parameters if getattr(param, "overridable", True)} if module else set()
            if unknown := params.keys() - known:
                raise ValueError(f"Unknown overridable parameters: {', '.join(sorted(unknown))}")
        if rename:
            project.rename_instance(instance_name, new_name)
            name = new_name
            if isinstance(project, _StitchProject) and project.saved_positions and instance_name in project.saved_positions:
                positions = dict(project.saved_positions)
                positions[name] = positions.pop(instance_name)
                project.saved_positions = positions
            if isinstance(project, _StitchProject) and project.regions:
                for region in project.regions:
                    region["nodes"] = [name if node == instance_name else node for node in region["nodes"]]
        if params is not None:
            updated = project.update_instance_parameters(name, params)
            if updated.status == InstanceStatus.ERROR:
                raise ValueError(updated.status_message)
        return {"affectedConnIds": affected} if preview else None

    return update


def _update_instance(filePath, instanceName, text=None, newName=None, params=None, bundleBuses=True):
    return _edit(
        filePath, text, bundleBuses, _instance_edit(instanceName, newName, params),
        reelaborated_instance=instanceName if params is not None else None, renamed_instance=newName,
    )


def _preview_instance(filePath, text, bundleBuses, instanceName, params, newName=None):
    validate_doc({"filePath": filePath, "text": text, "bundleBuses": bundleBuses})
    if not isinstance(params, dict):
        raise ValueError("Instance overrides must be a mapping of parameter names to strings")
    return _edit(
        filePath, text, bundleBuses, _instance_edit(instanceName, newName, params, preview=True),
        reelaborated_instance=instanceName, renamed_instance=newName, cache=False,
    )


def _remove_instance(filePath, instanceName, text=None, bundleBuses=True):
    def remove(project):
        _require_instance(project, instanceName)
        project.remove_instance(instanceName)
        if isinstance(project, _StitchProject) and project.saved_positions and instanceName in project.saved_positions:
            project.saved_positions = {
                node: position for node, position in project.saved_positions.items() if node != instanceName
            } or None
        if isinstance(project, _StitchProject) and project.regions:
            project.regions = [
                {**region, "nodes": remaining}
                for region in project.regions
                if (remaining := [node for node in region["nodes"] if node != instanceName])
            ]

    return _edit(filePath, text, bundleBuses, remove)


def _duplicate_instance(filePath, instanceName, text=None, newName=None, bundleBuses=True):
    def duplicate(project):
        source = _require_instance(project, instanceName)
        name = newName
        if name is None:
            candidates = (f"{instanceName}_{index}" for index in itertools.count(1))
            name = next(item for item in candidates if _editor_name_available(project, item))
        project._require_name(name)
        project.add_instance(source.module_name, name, source.parameter_overrides)
        if isinstance(project, _StitchProject):
            project.instance_packages[name] = project.instance_packages[instanceName]
        return {"instanceName": name}

    return _edit(filePath, text, bundleBuses, duplicate)


def _rename_net(filePath, netId, newName, text=None, bundleBuses=True):
    return _edit(filePath, text, bundleBuses, lambda project: rename_stitch_net(project, netId, newName))


def _save_layout(filePath, positions, text=None, bundleBuses=True):
    return _patch_layout(filePath, text, bundleBuses, layout_positions(positions))


def _clear_layout(filePath, text=None, bundleBuses=True):
    return _patch_layout(filePath, text, bundleBuses, {}, clear=True)


def _shift_yaml_lines(value, end, delta):
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "yamlLine" and child > end:
                value[key] = child + delta
            else:
                _shift_yaml_lines(child, end, delta)
    elif isinstance(value, list):
        for child in value:
            _shift_yaml_lines(child, end, delta)


def _patch_layout(file_path, text, bundle_buses, positions, *, clear=False):
    path = Path(file_path).resolve() if text is None else Path(os.path.abspath(file_path))
    original = read_project_text(path) if text is None else text
    key = path, bundle_buses
    loaded, payload = _LAYOUT_CACHE.get(key, (None, None))
    if is_legacy_text(path, original):
        if clear:
            return _load(str(path), original, bundle_buses)
        raise ValueError("Manual layout requires a YAML project")
    if (payload is None or payload["yamlText"] != original
            or snapshot_fingerprint(loaded, original, project_inputs(loaded, original)) != payload["fingerprint"]):
        loaded, _ = _loaded(path, original)
        payload = _response(loaded, original, bundle_buses, cache=False)
    revised, saved, end, delta = edit_layout(original, positions, clear=clear)
    payload = deepcopy(payload)
    state = payload["state"]
    if delta and end:
        _shift_yaml_lines(state, end, delta)
        line_index = state["lineIndex"]["yaml"]
        state["lineIndex"]["yaml"] = {
            str(int(line) + delta if int(line) > end else int(line)): ids for line, ids in line_index.items()
        }
    state["savedPositions"] = saved
    payload.update(yamlText=revised, fingerprint=snapshot_fingerprint(loaded, revised, payload["inputPaths"]))
    _remember_snapshot(key, loaded, payload)
    return payload


def _save_regions(filePath, regions, text=None, bundleBuses=True):
    path = Path(filePath).resolve() if text is None else Path(os.path.abspath(filePath))
    original = read_project_text(path) if text is None else text
    if is_legacy_text(path, original):
        raise ValueError("Subsystem regions require a YAML project")
    key = path, bundleBuses
    loaded, payload = _LAYOUT_CACHE.get(key, (None, None))
    if (payload is None or payload["yamlText"] != original
            or snapshot_fingerprint(loaded, original, project_inputs(loaded, original)) != payload["fingerprint"]):
        loaded, _ = _loaded(path, original)
        payload = _response(loaded, original, bundleBuses, cache=False)
    revised, saved, end, delta = edit_regions(original, regions)
    payload = deepcopy(payload)
    state = payload["state"]
    if delta and end:
        _shift_yaml_lines(state, end, delta)
        line_index = state["lineIndex"]["yaml"]
        state["lineIndex"]["yaml"] = {
            str(int(line) + delta if int(line) > end else int(line)): ids for line, ids in line_index.items()
        }
    region_by_node = {}
    for region in saved:
        for node_id in region["nodes"]:
            region_by_node.setdefault(node_id, region["id"])
    for node in state["nodes"]:
        if node["id"] in region_by_node:
            node["regionId"] = region_by_node[node["id"]]
        else:
            node.pop("regionId", None)
    state["regions"] = [
        {"id": region["id"], "label": region["label"], "nodeIds": list(region["nodes"])}
        for region in saved
    ]
    if isinstance(loaded.project, _StitchProject):
        loaded.project.regions = saved
    cache_key = _cache_path(path)
    cached = _BASELINE_CACHE.get(cache_key)
    if cached is not None and cached[0] == original:
        baseline = deepcopy(cached[1])
        if isinstance(baseline.project, _StitchProject):
            baseline.project.regions = deepcopy(saved)
        _BASELINE_CACHE[cache_key] = (revised, baseline)
    payload.update(yamlText=revised, fingerprint=snapshot_fingerprint(loaded, revised, payload["inputPaths"]))
    _remember_snapshot(key, loaded, payload)
    return payload


def _binding_payload(binding):
    return {
        "bindingId": binding.binding_id,
        "interfaceType": binding.interface_type,
        "instanceName": binding.instance_name,
        "source": binding.source,
        "destination": binding.destination,
        "sourceModport": binding.source_modport,
        "destinationModport": binding.destination_modport,
        "params": dict(binding.params),
    }


def _connect_interface(filePath, source, destination, text=None, instanceName="", replaceExisting=False, bundleBuses=True):
    created = {}

    def bind(project):
        binding = connect_interface(
            project, source, destination, instance_name=instanceName or "", replace_existing=replaceExisting,
        )
        created["source"] = binding.source
        created["destination"] = binding.destination
        return {"binding": _binding_payload(binding)}

    response = _edit(filePath, text, bundleBuses, bind)
    edge = next(
        (item for item in response["state"]["edges"]
         if item.get("signalKind") == "sv_interface"
         and item["sourceEndpoint"] == created["source"]
         and item["targetEndpoint"] == created["destination"]),
        None,
    )
    if edge is not None:
        response["binding"]["bindingId"] = edge["netId"]
    return response


def _sync_diff_payload(project, report):
    modules = [
        {
            "module": module_name,
            "addedPorts": list(diff.added_ports),
            "removedPorts": list(diff.removed_ports),
            "widthChangedPorts": list(diff.width_changed_ports),
            "directionChangedPorts": list(diff.direction_changed_ports),
        }
        for module_name, diff in report.module_diffs.items()
    ]
    affected = {}
    for diff in report.instance_diffs.values():
        for row in diff.affected_connections:
            conn = project.connections.get(row["connId"])
            net = project.nets.get(conn.net_id) if conn is not None else None
            enriched = {
                **row,
                **({"netName": net.net_name} if net is not None else {}),
            }
            affected[(row["connId"], row["source"], row["destination"], row["reason"])] = enriched
    suggested = []
    seen_renames = set()
    if report.instance_diffs:
        for owner, diff in report.instance_diffs.items():
            for item in diff.suggested_renames:
                old_ref = f"{owner}.{item['oldPort']}"
                new_ref = f"{owner}.{item['newPort']}"
                key = (old_ref, new_ref)
                if key not in seen_renames:
                    seen_renames.add(key)
                    suggested.append({"oldPort": old_ref, "newPort": new_ref, "confidence": item["confidence"]})
    else:
        for diff in report.module_diffs.values():
            for item in diff.suggested_renames:
                key = (item["oldPort"], item["newPort"])
                if key not in seen_renames:
                    seen_renames.add(key)
                    suggested.append(dict(item))
    return {
        "hasChanges": bool(report.has_changes),
        "modules": modules,
        "affectedConnections": list(affected.values()),
        "suggestedRenames": suggested,
        "diagnostics": list(report.diagnostics),
    }


def _sync_diff(filePath, text=None, bundleBuses=True, fileOverrides=None):
    loaded, _ = _baseline_loaded(filePath, text)
    report = compute_ip_sync_diff(loaded.project, file_overrides=fileOverrides)
    return _sync_diff_payload(loaded.project, report)


def _apply_sync_diff(filePath, text=None, acceptRenames=None, bundleBuses=True, fileOverrides=None):
    renames = []
    if acceptRenames is not None:
        if not isinstance(acceptRenames, list):
            raise ValueError("acceptRenames must be a list of [oldPort, newPort] pairs")
        for item in acceptRenames:
            if isinstance(item, dict) and isinstance(item.get("oldPort"), str) and isinstance(item.get("newPort"), str):
                renames.append((item["oldPort"], item["newPort"]))
            elif isinstance(item, (list, tuple)) and len(item) == 2 and all(isinstance(part, str) for part in item):
                renames.append((item[0], item[1]))
            else:
                raise ValueError("Each rename entry must be a [oldPort, newPort] pair")

    loaded, original = _baseline_loaded(filePath, text)
    file_path = loaded.yaml_path
    legacy = is_legacy_text(file_path, original)
    before = None if legacy else snapshot_spec(loaded.project)
    report = compute_ip_sync_diff(loaded.project, file_overrides=fileOverrides)
    summary = apply_ip_sync_migrations(loaded.project, report, accept_renames=renames)
    if not legacy:
        engine = loaded.project.connection_engine
        removed_conns = 0
        for conn in list(loaded.project.connections.values()):
            if conn.status == ConnectionStatus.STALE:
                verdict = engine.validate(
                    conn.source, conn.destination, conn.width_mapping, conn.mapping_msb, conn.mapping_lsb,
                    conn.mapping_custom, invert=conn.invert, ignore_connection_id=conn.conn_id,
                )
                if verdict.error_code in ("UNKNOWN_ENDPOINT", "DIRECTION_MISMATCH"):
                    engine.disconnect(conn.conn_id)
                    removed_conns += 1
        if removed_conns:
            summary["removed_connections"] = removed_conns
    revised = edit_stitch_yaml(loaded, original, before)
    if fileOverrides:
        code = render_wrapper(loaded.project)
        loaded.wrapper_code = code
        loaded.verilog_line_map = _wrapper_lines(loaded.project, code)
        return {**_response(loaded, revised, bundleBuses, cache=False), "summary": summary}
    current = load_stitch_yaml(file_path, text_override=revised)
    return {**_response(current, revised, bundleBuses), "summary": summary}


def _surgical_patch(filePath, originalRtl, text=None, oldText=None, bundleBuses=True):
    if not isinstance(originalRtl, str) or not originalRtl.strip():
        raise ValueError("originalRtl must be a nonempty RTL string")
    new_loaded, _ = _loaded(filePath, text)
    new_project = new_loaded.project
    if oldText is not None:
        old_project = _loaded(filePath, oldText)[0].project
    else:
        output = wrapper_path(new_project)
        files = [path for path in new_project.ordered_rtl_files() if Path(path) != output]
        includes = list(dict.fromkeys([str(output.parent), str(new_project.path.parent), *new_project.settings.include_paths]))
        with tempfile.TemporaryDirectory(prefix="soc-composer-patch-") as directory:
            wrapper = Path(directory) / output.name
            wrapper.write_text(originalRtl, encoding="utf-8")
            old_project, _ = reverse_import_top(
                [*files, wrapper], new_project.settings.top_module_name,
                include_paths=includes, defines=new_project.settings.defines,
            )
    result = apply_project_surgical_patch(originalRtl, old_project, new_project)
    return {
        "ok": result.ok,
        "patchedText": result.patched_text,
        "unifiedDiff": result.unified_diff,
        "hunks": [
            {
                "startLine": hunk.start_line,
                "endLine": hunk.end_line,
                "before": hunk.before,
                "after": hunk.after,
                "description": hunk.description,
            }
            for hunk in result.hunks
        ],
        "unpatchableReasons": list(result.unpatchable_reasons),
        "preservedCommentCount": result.preserved_comment_count,
    }


def _connect_bus_groups(filePath, sourceGroup, targetGroup, text=None, replaceExisting=False, bundleBuses=True):
    def connect(project):
        source_pins, target_pins = resolve_bus_groups(project, sourceGroup, targetGroup)
        if source_pins == target_pins:
            raise ValueError("Choose two different bus groups")
        preview = project
        if replaceExisting and project.tie_offs:
            # Admit tied targets in the plan. Clear only the ties we actually replace.
            preview = copy(project)
            preview.tie_offs = {}
            preview.connection_engine = ConnectionEngine(preview)
        plan = plan_bus_connection(preview, source_pins, target_pins, replace_existing=replaceExisting)
        with project.transaction("Connect bus groups"):
            if replaceExisting:
                for match in plan.matched:
                    if match.target in project.tie_offs:
                        project.connection_engine.clear_tie_off(match.target)
            applied = apply_bus_connection(project, plan, replace_existing=replaceExisting)
        mismatches = [
            {
                "source": match.source, "target": match.target,
                "sourceWidth": match.source_width, "targetWidth": match.target_width,
                "allowedMappings": match.allowed_mappings, "rule": "Bus / interface bundle",
                "reason": f"Width mismatch: {match.source_width} → {match.target_width}",
            }
            for match in plan.width_mismatches
        ]
        unmatched = set(plan.unmatched)
        skipped = min(len(unmatched.intersection(source_pins)), len(unmatched.intersection(target_pins)))
        return {"applied": len(applied), "skipped": skipped + len(mismatches), "widthMismatches": mismatches}

    return _edit(filePath, text, bundleBuses, connect)


def _connect_pin(project, source, target, mapping, msb, lsb, pad, replace_existing):
    engine = project.connection_engine
    prior = next((conn for conn in project.connections.values()
                  if (conn.source, conn.destination) == (source, target)), None)
    if replace_existing and target in project.tie_offs:
        engine.clear_tie_off(target)
    if mapping is None:
        verdict = engine.validate(
            source, target, replace_existing=replace_existing, ignore_connection_id=prior.conn_id if prior else None,
        )
        if verdict.error_code == "WIDTH_MISMATCH":
            src, dst = project.get_endpoint(source), project.get_endpoint(target)
            allowed = allowed_width_mappings(src, dst)
            if allowed:
                return {
                    "needsWidthMapping": True, "source": source, "target": target,
                    "sourceWidth": src.width, "targetWidth": dst.width, "allowedMappings": allowed,
                }
        mapping = prior.width_mapping if prior else WidthMapping.FULL
        if prior is not None:
            return {"needsWidthMapping": False}
    if prior is not None:
        engine.update_connection_mapping(prior.conn_id, mapping, msb, lsb, pad)
    else:
        engine.connect(source, target, mapping, msb, lsb, pad, replace_existing=replace_existing)
    return {"needsWidthMapping": False}


def _connect(filePath, source, target, text=None, isBus=False, widthMapping=None, msb=None, lsb=None,
             customPad="", replaceExisting=False, bundleBuses=True):
    def connect(project):
        if isBus or "::bus:" in source or "::bus:" in target:
            if not connect_bus(project, source, target, replace_existing=replaceExisting):
                raise ValueError(f"No new compatible bus connections for {source!r} and {target!r}")
            return {"needsWidthMapping": False}
        src_port = project.get_endpoint(source)
        dst_port = project.get_endpoint(target)
        if (src_port is not None and parse_interface_port(src_port) is not None) or (
            dst_port is not None and parse_interface_port(dst_port) is not None
        ):
            binding = connect_interface(project, source, target, replace_existing=replaceExisting)
            return {"needsWidthMapping": False, "binding": _binding_payload(binding)}
        return _connect_pin(project, source, target, widthMapping, msb, lsb, customPad, replaceExisting)

    return _edit(filePath, text, bundleBuses, connect)


def _disconnect(filePath, text=None, connIds=None, endpoint=None, bundleBuses=True):
    def disconnect(project):
        engine = project.connection_engine
        with project.transaction("Disconnect"):
            for conn_id in connIds or ():
                if conn_id in project.interface_bindings:
                    disconnect_interface(project, conn_id)
                else:
                    engine.disconnect(conn_id)
            if endpoint:
                engine.disconnect_endpoint(endpoint)
                for binding_id, binding in list(project.interface_bindings.items()):
                    if endpoint in (binding.source, binding.destination):
                        disconnect_interface(project, binding_id)

    return _edit(filePath, text, bundleBuses, disconnect)


def _toggle_invert(filePath, connId, invert, text=None, bundleBuses=True):
    if not isinstance(connId, str) or not isinstance(invert, bool):
        raise ValueError("Expected a string connection ID and a boolean invert flag")

    def toggle(project):
        connection = project.connections.get(connId)
        if connection is None:
            raise ValueError(f"Unknown connection: {connId!r}")
        if invert and project.nets[connection.net_id].net_type == NetType.INOUT:
            raise ValueError("Inout connections cannot be inverted")
        with project.transaction("Toggle connection inversion"):
            connection.invert = invert

    return _edit(filePath, text, bundleBuses, toggle)


def _set_concat(filePath, target, sources, text=None, bundleBuses=True):
    if not isinstance(target, str) or not isinstance(sources, list) or any(not isinstance(ref, str) for ref in sources):
        raise ValueError("Expected a target endpoint and a list of source endpoints")

    def bind(project):
        engine = project.connection_engine
        if sources:
            prior = project.concats.get(target)
            engine.set_concat(target, sources, comment=prior.comment if prior else "")
        else:
            engine.clear_concat(target)

    return _edit(filePath, text, bundleBuses, bind)


def _set_tie_off(filePath, endpoint, value, text=None, bundleBuses=True):
    if not isinstance(value, str):
        raise ValueError("Tie-off value must be a string")
    value = value.strip()

    def set_tie_off(project):
        require_instance_port(project, endpoint, PortDirection.INPUT)
        engine = project.connection_engine
        if not value:
            engine.clear_tie_off(endpoint)
            return
        port = project.get_endpoint(endpoint)
        validate_tie_off_literal(value, port.width if port else None, project.settings.wrapper_language)
        with project.transaction("Set tie-off"):
            for conn in list(project.connections.values()):
                if conn.destination == endpoint:
                    engine.disconnect(conn.conn_id)
            engine.set_tie_off(endpoint, value)

    return _edit(filePath, text, bundleBuses, set_tie_off)


def _set_floating(filePath, endpoint, floating, text=None, bundleBuses=True):
    if not isinstance(floating, bool):
        raise ValueError("Floating must be a boolean")

    def set_floating(project):
        instance, port = require_instance_port(project, endpoint, PortDirection.OUTPUT)
        waiver_id = f"FLOATING_OUTPUT|{instance}|{port}"
        waiver = project.waivers.get(waiver_id)
        with project.transaction("Set intentional float"):
            if floating:
                for conn in list(project.connections.values()):
                    if conn.source == endpoint:
                        project.connection_engine.disconnect(conn.conn_id)
                for target, binding in list(project.concats.items()):
                    if endpoint in binding.sources:
                        project.connection_engine.clear_concat(target)
                if waiver is None or waiver.reason != INTENTIONAL_NC_REASON:
                    project.add_waiver("FLOATING_OUTPUT", instance, port, INTENTIONAL_NC_REASON)
                project.floating_outputs.add(endpoint)
            else:
                project.floating_outputs.discard(endpoint)
                if waiver is not None:
                    project.remove_waiver(waiver_id)

    return _edit(filePath, text, bundleBuses, set_floating)


def _promote_to_top(filePath, endpoint, text=None, portName=None, bundleBuses=True):
    def promote(project):
        return {"topPortName": promote_top_port(project, endpoint, portName)}

    return _edit(filePath, text, bundleBuses, promote)


def _rename_top_port(filePath, oldName, newName, text=None, bundleBuses=True):
    return _edit(filePath, text, bundleBuses, lambda project: rename_top_port(project, oldName, newName))


def _remove_top_port(filePath, portName, text=None, bundleBuses=True):
    def remove(project):
        if portName not in project.top_ports:
            raise ValueError(f"Unknown top port: {portName!r}")
        project.remove_top_port(portName)

    return _edit(filePath, text, bundleBuses, remove)


def _sync_from_wrapper(filePath, wrapperText, text=None, bundleBuses=True):
    if not isinstance(wrapperText, str) or not wrapperText.strip():
        raise ValueError("wrapperText must contain RTL source")

    loaded, original = _loaded(filePath, text)
    if not loaded.lossless:
        raise _RpcError(-32011, "A partial model cannot synchronize a replacement wrapper")
    if wrapperText == loaded.wrapper_code:
        return {**_response(loaded, original, bundleBuses), "wrapperCode": loaded.wrapper_code}

    def sync(project):
        output = wrapper_path(project)
        files = [path for path in project.ordered_rtl_files() if Path(path) != output]
        includes = list(dict.fromkeys([str(output.parent), str(project.path.parent), *project.settings.include_paths]))
        with tempfile.TemporaryDirectory(prefix="soc-composer-sync-") as directory:
            wrapper = Path(directory) / output.name
            wrapper.write_text(wrapperText, encoding="utf-8")
            try:
                imported, report = reverse_import_top(
                    [*files, wrapper], project.settings.top_module_name, include_paths=includes,
                    defines=project.settings.defines,
                )
            except ValueError as error:
                raise ValueError(f"Cannot sync wrapper: {error}") from error
            if report.warnings:
                raise ValueError("Cannot sync wrapper due to RTL errors:\n" + "\n".join(report.warnings))
            if report.unmapped_expressions:
                unmapped = report.unmapped_expressions[0]
                raise ValueError(f"Cannot sync wrapper at line {unmapped.source_line} ({unmapped.location}): "
                                 f"{unmapped.reason}")
        reconcile_wrapper(project, imported)

    response = _edit_loaded(loaded, original, bundleBuses, sync)
    return {**response, "wrapperCode": response["state"]["wrapperCode"]}


def _quick_fix(filePath, action, endpoint, text=None, ruleId=None, reason=None, bundleBuses=True):
    def apply(project):
        engine = project.connection_engine
        if action == "export_to_top":
            engine.output_to_top_port(endpoint)
        elif action == "import_from_top":
            engine.input_from_top_port(endpoint)
        elif action == "tie_off_0":
            port = project.get_endpoint(endpoint)
            if port is None or not port.type_ok:
                raise ValueError(f"No resolved port at {endpoint!r}")
            engine.set_tie_off(endpoint, f"{port.width}'b0")
        elif action == "waive":
            if not ruleId:
                raise ValueError("ruleId is required for a waiver")
            _, instance, port = parse_endpoint_ref(endpoint or "*.*")
            project.add_waiver(ruleId, instance, port, "Waived in SoC Composer" if reason is None else reason)
        else:
            raise ValueError(f"Unknown quick-fix action {action!r}")

    return _edit(filePath, text, bundleBuses, apply)


def _smart_connect(filePath, text=None, mode="auto", dryRun=False, bundleBuses=True):
    if mode not in ("auto", "clk-rst", "exact", "bus"):
        raise ValueError(f"Unknown smart-connect mode {mode!r}")

    def smart(project):
        connected = skipped = 0
        width_mismatches = {}

        def apply(plan):
            nonlocal connected, skipped
            for proposal in plan.width_mismatches:
                pair = (proposal.source, proposal.destination)
                if pair in width_mismatches:
                    continue
                source, target = map(project.get_endpoint, pair)
                width_mismatches[pair] = {
                    "source": pair[0], "target": pair[1],
                    "sourceWidth": source.width, "targetWidth": target.width,
                    "allowedMappings": allowed_width_mappings(source, target),
                    "rule": proposal.rule, "reason": proposal.conflict_reason,
                }
            count, errors = apply_wiring_plan(project, plan)
            connected += count
            skipped += plan.skipped_count + len(errors)

        if mode in ("auto", "clk-rst"):
            apply(plan_clock_reset_broadcast(project))
        if mode in ("auto", "exact"):
            apply(plan_exact_name_match(project))
        if mode in ("auto", "bus"):
            for source, target in itertools.combinations(("TOP", *project.instances), 2):
                apply(plan_bus_bundle_match(project, source_owner=source, target_owner=target))
        return {
            "connectedCount": connected, "planSummary": f"{connected} ready, {skipped} skipped",
            "applied": connected, "skipped": skipped, "widthMismatches": list(width_mismatches.values()),
        }

    if dryRun:
        loaded, original = _loaded(filePath, text)
        response = _response(loaded, original, bundleBuses)
        return {**response, **smart(loaded.project)}
    return _edit(filePath, text, bundleBuses, smart)


def _export_table(filePath, outputPath, text=None, format=None):
    loaded, _ = _loaded(filePath, text)
    project = loaded.project
    target = (loaded.yaml_path.parent / outputPath).resolve()
    protected = {
        loaded.yaml_path, wrapper_path(project), *map(Path, project.ordered_rtl_files()),
        *map(Path, project.source_fingerprints), *map(Path, project.settings.filelists),
    }
    if target in protected:
        raise ValueError(f"Table output would overwrite a project file: {target}")
    output = export_connection_table(project, target, fmt=format)
    rows = len(project.top_ports) + len(project.connections) + len(project.tie_offs)
    return {"ok": True, "outputPath": str(output), "rows": rows}


def _import_table(filePath, tablePath, text=None, replaceExisting=False, bundleBuses=True):
    def apply(project):
        report = import_connection_table(project, project.path.parent / tablePath, replace_existing=replaceExisting)
        return {
            "imported": report.added_top_ports + report.added_connections + report.added_tie_offs,
            "skipped": report.skipped, "errors": report.errors,
        }

    return _edit(filePath, text, bundleBuses, apply)


def _generate(filePath, text=None, outputPath=None, language=None, ansiStyle=None, force=False):
    loaded, original = _loaded(filePath, text)
    project = loaded.project
    if not loaded.lossless:
        raise _RpcError(-32011, "A partial model cannot generate replacement RTL")
    options = GenerationOptions.from_project(project)
    options.language = language or options.language
    options.force = force
    if ansiStyle is not None:
        options.ansi_style = ansiStyle
    if outputPath:
        target = normalize_output_path(loaded.yaml_path.parent / outputPath, options.language).resolve()
    else:
        target = wrapper_path(project, language=options.language)
    sources = set(project_inputs(loaded, original))
    if target == loaded.yaml_path or str(target) in sources or any(
        module.source_file and target == Path(module.source_file).resolve() for module in project.modules.values()
    ):
        raise ValueError(f"Wrapper output would overwrite a project input: {target}")
    code = render_wrapper(project, options, preview=False)
    _atomic_write(target, code)
    return {"outputPath": str(target), "wrapperCode": code}


def _lint(filePath, text=None, language=None):
    start = perf_counter()
    loaded, _ = _loaded(filePath, text)
    options = GenerationOptions.from_project(loaded.project)
    if language:
        options.language = language
    code = render_wrapper(loaded.project, options) if language else loaded.wrapper_code
    report = run_verilator_lint(loaded.project, code, language=options.language)
    return {
        "available": report.available, "passed": report.passed, "walltimeMs": round((perf_counter() - start) * 1000),
        "exitCode": report.exit_code, "version": report.version, "message": report.message, "stderr": report.stderr,
    }


def _reverse(sources, topModule, outputYamlPath, bundleBuses=True):
    if not isinstance(sources, list) or not sources:
        raise ValueError("sources must be a nonempty list of paths")
    files, options, warnings = collect_source_inputs(sources)
    project, report = reverse_import_top(files, topModule, **options)
    report.warnings.extend(warnings)
    target = Path(outputYamlPath).resolve()
    if str(target) in files or target in (Path(source).resolve() for source in sources):
        raise ValueError(f"YAML output would overwrite an RTL input: {target}")
    project.path = target
    output = wrapper_path(project)
    if output.exists() or str(output) in files:
        # Preserve the input wrapper when the exported YAML is generated later.
        project.output = f"{topModule}.generated{output.suffix}"
    yaml_text = dump_stitch_yaml(project)
    loaded = load_stitch_yaml(target, text_override=yaml_text)
    loaded.issues.extend(reverse_issues(report, None))
    loaded.lossless = not (report.warnings or report.unmapped_expressions)
    _atomic_write(target, yaml_text)
    return {"report": report.to_dict(), **_response(loaded, yaml_text, bundleBuses)}


def _team_conventions_payload(project):
    naming = resolve_naming_convention(project)
    return {
        "busTemplates": [tpl.to_dict() for tpl in resolve_bus_templates(project)],
        "naming": naming.to_dict() if naming is not None else None,
    }


def _get_team_conventions(filePath, text=None):
    loaded, _ = _loaded(filePath, text)
    return _team_conventions_payload(loaded.project)


def _save_team_conventions(
    filePath,
    busTemplates=_ABSENT,
    naming=_ABSENT,
    teamConventions=None,
    text=None,
    bundleBuses=True,
    saveToDisk=None,
):
    if teamConventions is not None:
        if not isinstance(teamConventions, dict):
            raise ValueError("teamConventions must be a mapping")
        if busTemplates is _ABSENT and ("busTemplates" in teamConventions or "bus_templates" in teamConventions):
            busTemplates = teamConventions.get("busTemplates", teamConventions.get("bus_templates"))
        if naming is _ABSENT and "naming" in teamConventions:
            naming = teamConventions.get("naming")

    loaded, original = _loaded(filePath, text)

    parsed_templates = list(loaded.project.bus_templates)
    if busTemplates is not _ABSENT:
        if busTemplates is None:
            parsed_templates = []
        elif isinstance(busTemplates, list):
            parsed_templates = [parse_bus_template_dict(item) for item in busTemplates]
        else:
            raise ValueError("busTemplates must be a list of bus protocol templates")

    parsed_naming = loaded.project.naming_convention
    if naming is not _ABSENT:
        if naming is None:
            parsed_naming = None
        elif isinstance(naming, dict):
            parsed_naming = parse_naming_dict(naming)
        else:
            raise ValueError("naming must be a mapping or null")

    errors = TeamConventions(
        bus_templates=parsed_templates,
        naming=parsed_naming or NamingConvention(),
    ).validate()
    if errors:
        raise ValueError("; ".join(errors))

    def apply(project):
        project.bus_templates = list(parsed_templates)
        project.naming_convention = deepcopy(parsed_naming)

    response = _edit_loaded(loaded, original, bundleBuses, apply)
    should_save = saveToDisk if saveToDisk is not None else (text is None)
    if should_save and loaded.yaml_path is not None and loaded.yaml_path.exists():
        _atomic_write(loaded.yaml_path, response["yamlText"])
        if loaded.lossless:
            refreshed = load_stitch_yaml(loaded.yaml_path, text_override=response["yamlText"])
            report = DrcChecker.run(refreshed.project)
            target = wrapper_path(refreshed.project)
            sources = set(project_inputs(refreshed, response["yamlText"]))
            safe_target = (
                target != loaded.yaml_path
                and str(target) not in sources
                and not any(
                    module.source_file and target == Path(module.source_file).resolve()
                    for module in refreshed.project.modules.values()
                )
            )
            if report.passed and safe_target:
                options = GenerationOptions.from_project(refreshed.project)
                code = render_wrapper(refreshed.project, options, report, preview=False)
                _atomic_write(target, code)
    return {
        **response,
        "canvasState": response["state"],
        "teamConventions": response["state"]["teamConventions"],
    }


def _import_ipxact(filePath, xmlPath, place=False, text=None, bundleBuses=True, saveToDisk=None):
    if not isinstance(xmlPath, str) or not xmlPath.strip():
        raise ValueError("xmlPath must be a nonempty path string")
    if not isinstance(place, bool):
        raise ValueError("place must be a boolean")

    loaded, original = _loaded(filePath, text)
    base = loaded.yaml_path.parent if loaded.yaml_path is not None else Path.cwd()
    raw_path = Path(xmlPath)
    resolved_xml = (raw_path if raw_path.is_absolute() else base / raw_path).resolve()
    if not resolved_xml.is_file():
        raise FileNotFoundError(f"IP-XACT XML file does not exist: {resolved_xml}")

    comp = parse_ipxact_file(resolved_xml)
    mod = ipxact_to_module_info(comp)
    ipxact_to_ip_package(comp)

    def apply(project):
        existing = _existing_package_for(project, str(resolved_xml))
        if existing is not None:
            package = existing
        else:
            package = import_stitch_ip(project, str(resolved_xml))
        if place:
            instance = project.add_instance(package.top_module)
            if isinstance(project, _StitchProject):
                project.instance_packages[instance.instance_name] = package.ip_name
        elif isinstance(project, _StitchProject):
            project.declared_packages.add(package.ip_name)

    response = _edit_loaded(loaded, original, bundleBuses, apply)
    should_save = saveToDisk if saveToDisk is not None else (text is None)
    if should_save and loaded.yaml_path is not None and loaded.yaml_path.exists():
        _atomic_write(loaded.yaml_path, response["yamlText"])
    return {
        **response,
        "vlnv": comp.vlnv.as_id(),
        "moduleName": mod.module_name,
        "portCount": len(mod.ports),
        "busInterfaceCount": len(comp.bus_interfaces),
        "warnings": list(comp.warnings),
        "canvasState": response["state"],
    }


def _export_ipxact(
    filePath,
    outputPath=None,
    vendor="soc.composer",
    library="soc",
    version="1.0",
    schemaVersion="1685-2014",
    text=None,
):
    if schemaVersion not in ("1685-2014", "1685-2009"):
        raise ValueError(f"Unsupported IP-XACT schemaVersion: {schemaVersion!r}")
    loaded, original = _loaded(filePath, text)
    project = loaded.project
    top_name = project.settings.top_module_name
    base = loaded.yaml_path.parent if loaded.yaml_path is not None else Path.cwd()
    if outputPath:
        candidate = Path(outputPath)
        target = (candidate if candidate.is_absolute() else base / candidate).resolve()
    else:
        target = (base / f"{top_name}.ipxact.xml").resolve()
    protected = {
        loaded.yaml_path,
        wrapper_path(project),
        *map(Path, project.ordered_rtl_files()),
        *map(Path, project.source_fingerprints),
        *map(Path, project.settings.filelists),
    }
    if target in protected:
        raise ValueError(f"IP-XACT output would overwrite a project file: {target}")
    write_project_ipxact(
        project,
        target,
        vendor=vendor,
        library=library,
        version=version,
        schema_version=schemaVersion,
    )
    bus_interfaces = _infer_project_bus_interfaces(project)
    return {
        "xmlPath": str(target),
        "vlnv": f"{vendor}:{library}:{top_name}:{version}",
        "schemaVersion": schemaVersion,
        "portCount": len(project.top_ports),
        "busInterfaceCount": len(bus_interfaces),
    }


def _export_review_pack(
    filePath,
    outputDir=None,
    lang="en",
    canvasSvg=None,
    title=None,
    author="",
    revision="v1.0",
    text=None,
    includeDrc=True,
    includeCdc=True,
):
    loaded, _ = _loaded(filePath, text)
    project = loaded.project
    base = loaded.yaml_path.parent if loaded.yaml_path is not None else Path.cwd()
    if outputDir:
        candidate = Path(outputDir)
        out_dir = (candidate if candidate.is_absolute() else base / candidate).resolve()
    else:
        out_dir = (base / "review_pack").resolve()
    effective_author = author or (project.naming_convention.author if project.naming_convention else "")
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    options = ReviewPackOptions(
        lang="zh" if str(lang).lower().startswith("zh") else "en",
        title=title,
        author=effective_author,
        revision=revision or "v1.0",
        canvas_svg=canvasSvg,
        include_drc=bool(includeDrc),
        include_cdc=bool(includeCdc),
        generated_at=generated_at,
    )
    written = write_review_pack(project, out_dir, options)
    summary = build_review_pack(project, options).summary
    return {
        "outputDir": str(out_dir),
        "markdownPath": str(written["markdown"]),
        "htmlPath": str(written["html"]),
        "svgPath": str(written["svg"]),
        "summary": summary,
    }


_METHODS = {
    "ping": _ping,
    "backend.capabilities": _capabilities,
    "workspace.inspectTargets": _inspect_targets,
    "workspace.scan": _scan,
    "project.load": _load,
    "project.updateText": _update,
    "project.openSmart": _open_smart,
    "project.prepareSaveAs": _prepare_save_as,
    "project.planStitch": _plan_stitch,
    "project.applyStitch": _apply_stitch,
    "project.previewInstance": _preview_instance,
    "project.inspectHierarchy": _inspect_hierarchy,
    "project.promoteSubProject": _promote_sub_project,
    "project.addIp": _add_ip,
    "project.instantiateIp": _instantiate_ip,
    "project.updateInstance": _update_instance,
    "project.removeInstance": _remove_instance,
    "project.duplicateInstance": _duplicate_instance,
    "project.renameNet": _rename_net,
    "project.saveLayout": _save_layout,
    "project.clearLayout": _clear_layout,
    "project.saveRegions": _save_regions,
    "project.connectBus": _connect_bus_groups,
    "project.connectInterface": _connect_interface,
    "project.connect": _connect,
    "project.disconnect": _disconnect,
    "project.syncDiff": _sync_diff,
    "project.applySyncDiff": _apply_sync_diff,
    "project.surgicalPatch": _surgical_patch,
    "project.toggleInvert": _toggle_invert,
    "project.setConcat": _set_concat,
    "project.setTieOff": _set_tie_off,
    "project.setFloating": _set_floating,
    "project.promoteToTop": _promote_to_top,
    "project.renameTopPort": _rename_top_port,
    "project.removeTopPort": _remove_top_port,
    "project.syncFromWrapper": _sync_from_wrapper,
    "project.applyQuickFix": _quick_fix,
    "project.smartConnect": _smart_connect,
    "project.exportTable": _export_table,
    "project.importTable": _import_table,
    "project.generateWrapper": _generate,
    "project.runVerilator": _lint,
    "project.reverseImport": _reverse,
    "project.getTeamConventions": _get_team_conventions,
    "project.saveTeamConventions": _save_team_conventions,
    "project.importIpxact": _import_ipxact,
    "project.exportIpxact": _export_ipxact,
    "project.exportReviewPack": _export_review_pack,
}


def _error(code, message, request_id=None, data=None):
    body = {"code": code, "message": message}
    if data is not None:
        body["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": body}


def _dispatch(request):
    if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
            or not isinstance(request.get("method"), str)):
        return _error(-32600, "Invalid Request")
    request_id = request.get("id", _ABSENT)
    if request_id is not _ABSENT and request_id is not None and type(request_id) not in (str, int, float):
        return _error(-32600, "Invalid Request")
    try:
        method = _METHODS.get(request["method"])
        if method is None:
            raise _RpcError(-32601, "Method not found")
        params = request.get("params", {})
        try:
            if isinstance(params, dict):
                arguments = inspect.signature(method).bind(**params)
            elif isinstance(params, list):
                arguments = inspect.signature(method).bind(*params)
            else:
                raise TypeError("params must be an object or an array")
            result = method(*arguments.args, **arguments.kwargs)
        except ConnectionValidationError as error:
            raise _RpcError(-32602, str(error), {"reason": error.result.error_code}) from error
        except (ValueError, TypeError, AttributeError, OSError) as error:
            raise _RpcError(-32602, str(error)) from error
        response = {"jsonrpc": "2.0", "id": request_id, "result": result}
    except _RpcError as error:
        response = _error(error.code, str(error), request_id, error.data)
    except Exception:
        _LOG.exception("JSON-RPC method failed: %s", request["method"])
        response = _error(-32603, "Internal error", request_id)
    return None if request_id is _ABSENT else response


def _message(request):
    if isinstance(request, list):
        if not request:
            return _error(-32600, "Invalid Request")
        return [response for item in request if (response := _dispatch(item)) is not None] or None
    return _dispatch(request)


def _invalid_number(token):
    raise ValueError(f"Invalid JSON number: {token}")


def main():
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    output = sys.stdout

    def send(message):
        print(json.dumps(message, ensure_ascii=True), file=output, flush=True)

    token = _NOTIFY.set(lambda method, params: send({"jsonrpc": "2.0", "method": method, "params": params}))
    try:
        with contextlib.redirect_stdout(sys.stderr):
            for line in sys.stdin:
                try:
                    request = json.loads(line, parse_constant=_invalid_number)
                except (ValueError, RecursionError):
                    response = _error(-32700, "Parse error")
                else:
                    response = _message(request)
                if response is not None:
                    send(response)
    finally:
        _NOTIFY.reset(token)


if __name__ == "__main__":
    main()
