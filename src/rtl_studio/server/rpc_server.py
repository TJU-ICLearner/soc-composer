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
from copy import copy
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

from rtl_studio import __version__
from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.bus_connect import apply_bus_connection, plan_bus_connection
from rtl_studio.core.connection_engine import ConnectionEngine, ConnectionValidationError
from rtl_studio.core.models import NetType, PortDirection, WidthMapping, parse_endpoint_ref
from rtl_studio.core.smart_wiring import (
    allowed_width_mappings, apply_wiring_plan, plan_bus_bundle_match,
    plan_clock_reset_broadcast, plan_exact_name_match,
)
from rtl_studio.core.table_io import export_connection_table, import_connection_table
from rtl_studio.generator.verilator import run_verilator_lint, verilator_version
from rtl_studio.generator.wrapper_gen import GenerationOptions, normalize_output_path
from rtl_studio.parser.dependency import collect_source_inputs
from rtl_studio.parser.hierarchy import analyze_hierarchy, analyze_project_hierarchy
from rtl_studio.parser.reverse_import import reverse_import_top

from .protocol import build_canvas_state, instance_package, resolve_bus_groups
from .yaml_spec import (
    INTENTIONAL_NC_REASON, _StitchProject, _editor_name_available, connect_bus, dump_stitch_yaml, edit_stitch_yaml,
    find_sub_spec, import_stitch_ip, import_stitch_sources, is_legacy_text, layout_positions,
    load_rtl_preview, load_stitch_yaml, promote_top_port, read_project_text, reconcile_wrapper,
    rename_stitch_net, rename_top_port, render_wrapper, require_instance_port, snapshot_spec, wrapper_path,
)

_LOG = logging.getLogger(__name__)
_ABSENT = object()
_TIE_OFF_CONSTANT = re.compile(r"\d+'[bBdDhHoO][0-9a-fA-F_xXzZ?]+|'[01xzXZ]|\d+", re.ASCII)


class _RpcError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.data = data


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
    text = read_project_text(filePath) if text is None else text
    return load_stitch_yaml(filePath, text_override=text), text


def _state(loaded, bundle_buses):
    return build_canvas_state(loaded, DrcChecker.run(loaded.project), bundle_buses=bundle_buses)


def _response(loaded, text, bundle_buses):
    return {"state": _state(loaded, bundle_buses), "yamlText": text}


def _edit(file_path, text, bundle_buses, operation, *, reelaborated_instance=None):
    loaded, original = _loaded(file_path, text)
    before = None if is_legacy_text(file_path, original) else snapshot_spec(loaded.project)
    result = operation(loaded.project) or {}
    if result.get("needsWidthMapping"):
        return result
    revised = edit_stitch_yaml(loaded, original, before, reelaborated_instance=reelaborated_instance)
    current = load_stitch_yaml(file_path, text_override=revised)
    return {**_response(current, revised, bundle_buses), **result}


def _ping():
    return {
        "ok": True,
        "version": __version__,
        "pyslang": version("pyslang"),
        "verilator": verilator_version(),
        "methods": sorted(_METHODS.keys()),
    }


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
        if sourcePaths is None and len(raw_paths) == 1:
            packages = [import_stitch_ip(project, raw_paths[0], ip_name=ipName or "")]
        else:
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


def _instantiate_ip(filePath, moduleName, text=None, instanceName=None, params=None, bundleBuses=True):
    def instantiate(project):
        package = next((item for item in project.ip_packages.values() if item.top_module == moduleName), None)
        if package is None:
            internal = any(moduleName in item.module_names for item in project.ip_packages.values())
            candidates = () if internal else analyze_project_hierarchy(project).top_candidates
            if moduleName not in candidates:
                raise ValueError(f"{moduleName!r} is not an imported IP top module")
        instance = project.add_instance(moduleName, instanceName, {name: str(value) for name, value in (params or {}).items()})
        if package is not None and isinstance(project, _StitchProject):
            project.instance_packages[instance.instance_name] = package.ip_name

    return _edit(filePath, text, bundleBuses, instantiate)


def _require_instance(project, name):
    if name not in project.instances:
        raise ValueError(f"Unknown instance: {name!r}")
    return project.instances[name]


def _update_instance(filePath, instanceName, text=None, newName=None, params=None, bundleBuses=True):
    if params is not None and (
        not isinstance(params, dict) or any(not isinstance(key, str) or not isinstance(value, str)
                                           for key, value in params.items())
    ):
        raise ValueError("Instance overrides must be a mapping of parameter names to strings")

    def update(project):
        _require_instance(project, instanceName)
        name = instanceName
        if newName is not None and newName != instanceName:
            project.rename_instance(instanceName, newName)
            name = newName
            if isinstance(project, _StitchProject) and project.saved_positions and instanceName in project.saved_positions:
                positions = dict(project.saved_positions)
                positions[name] = positions.pop(instanceName)
                project.saved_positions = positions
        if params is not None:
            project.update_instance_parameters(name, params)

    return _edit(
        filePath, text, bundleBuses, update, reelaborated_instance=instanceName if params is not None else None,
    )


def _remove_instance(filePath, instanceName, text=None, bundleBuses=True):
    def remove(project):
        _require_instance(project, instanceName)
        project.remove_instance(instanceName)
        if isinstance(project, _StitchProject) and project.saved_positions and instanceName in project.saved_positions:
            project.saved_positions = {
                node: position for node, position in project.saved_positions.items() if node != instanceName
            } or None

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
    positions = layout_positions(positions)

    def save(project):
        if not isinstance(project, _StitchProject):
            raise ValueError("Manual layout requires a YAML project")
        if positions:
            project.saved_positions = {**(project.saved_positions or {}), **positions}

    return _edit(filePath, text, bundleBuses, save)


def _clear_layout(filePath, text=None, bundleBuses=True):
    def clear(project):
        if isinstance(project, _StitchProject):
            project.saved_positions = None

    return _edit(filePath, text, bundleBuses, clear)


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
        return _connect_pin(project, source, target, widthMapping, msb, lsb, customPad, replaceExisting)

    return _edit(filePath, text, bundleBuses, connect)


def _disconnect(filePath, text=None, connIds=None, endpoint=None, bundleBuses=True):
    def disconnect(project):
        engine = project.connection_engine
        with project.transaction("Disconnect"):
            for conn_id in connIds or ():
                engine.disconnect(conn_id)
            if endpoint:
                engine.disconnect_endpoint(endpoint)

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
    if value and not _TIE_OFF_CONSTANT.fullmatch(value):
        raise ValueError(f"Invalid Verilog constant: {value!r}")

    def set_tie_off(project):
        require_instance_port(project, endpoint, PortDirection.INPUT)
        engine = project.connection_engine
        if not value:
            engine.clear_tie_off(endpoint)
            return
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
                if waiver is None or waiver.reason != INTENTIONAL_NC_REASON:
                    project.add_waiver("FLOATING_OUTPUT", instance, port, INTENTIONAL_NC_REASON)
            elif waiver is not None:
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

    response = _edit(filePath, text, bundleBuses, sync)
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
    loaded, _ = _loaded(filePath, text)
    project = loaded.project
    options = GenerationOptions.from_project(project)
    options.language = language or options.language
    options.force = force
    if ansiStyle is not None:
        options.ansi_style = ansiStyle
    if outputPath:
        target = normalize_output_path(loaded.yaml_path.parent / outputPath, options.language).resolve()
    else:
        target = wrapper_path(project, language=options.language)
    sources = {*project.ordered_rtl_files(), *project.source_fingerprints}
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
    _atomic_write(target, yaml_text)
    return {"report": report.to_dict(), **_response(loaded, yaml_text, bundleBuses)}


_METHODS = {
    "ping": _ping,
    "workspace.scan": _scan,
    "project.load": _load,
    "project.updateText": _update,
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
    "project.connectBus": _connect_bus_groups,
    "project.connect": _connect,
    "project.disconnect": _disconnect,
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
    with contextlib.redirect_stdout(sys.stderr):
        for line in sys.stdin:
            try:
                request = json.loads(line, parse_constant=_invalid_number)
            except (ValueError, RecursionError):
                response = _error(-32700, "Parse error")
            else:
                response = _message(request)
            if response is not None:
                print(json.dumps(response, ensure_ascii=True), file=output, flush=True)


if __name__ == "__main__":
    main()
