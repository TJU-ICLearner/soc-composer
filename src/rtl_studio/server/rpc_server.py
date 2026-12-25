"""Newline-delimited JSON-RPC 2.0 service for SoC Composer editors."""

from __future__ import annotations

import contextlib
import inspect
import itertools
import json
import logging
import os
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

from rtl_studio import __version__
from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.connection_engine import ConnectionValidationError
from rtl_studio.core.models import PortDirection, WidthMapping, parse_endpoint_ref
from rtl_studio.core.smart_wiring import (
    apply_wiring_plan, plan_bus_bundle_match, plan_clock_reset_broadcast, plan_exact_name_match,
)
from rtl_studio.generator.verilator import run_verilator_lint, verilator_version
from rtl_studio.generator.wrapper_gen import GenerationOptions, normalize_output_path
from rtl_studio.parser.dependency import collect_source_inputs
from rtl_studio.parser.hierarchy import analyze_project_hierarchy
from rtl_studio.parser.reverse_import import reverse_import_top

from .protocol import build_canvas_state
from .yaml_spec import (
    _StitchProject, connect_bus, dump_stitch_yaml, edit_stitch_yaml, import_stitch_ip, is_legacy_text,
    load_stitch_yaml, promote_top_port, read_project_text, reconcile_wrapper, rename_top_port, render_wrapper,
    snapshot_spec, wrapper_path,
)

_LOG = logging.getLogger(__name__)
_ABSENT = object()


class _RpcError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.data = data


def _atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            if path.exists():
                temporary.chmod(path.stat().st_mode & 0o777)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def _loaded(filePath, text=None):
    text = read_project_text(filePath) if text is None else text
    return load_stitch_yaml(filePath, text_override=text), text


def _response(loaded, text, bundle_buses):
    return {
        "state": build_canvas_state(loaded, DrcChecker.run(loaded.project), bundle_buses=bundle_buses),
        "yamlText": text,
    }


def _edit(file_path, text, bundle_buses, operation):
    loaded, original = _loaded(file_path, text)
    before = None if is_legacy_text(file_path, original) else snapshot_spec(loaded.project)
    result = operation(loaded.project) or {}
    if result.get("needsWidthMapping"):
        return result
    revised = edit_stitch_yaml(loaded, original, before)
    current = load_stitch_yaml(file_path, text_override=revised)
    return {**_response(current, revised, bundle_buses), **result}


def _ping():
    return {"ok": True, "version": __version__, "pyslang": version("pyslang"), "verilator": verilator_version()}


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


def _add_ip(filePath, sourcePath, text=None, ipName=None, autoInstantiate=False, bundleBuses=True):
    def add(project):
        package = import_stitch_ip(project, sourcePath, ip_name=ipName or "")
        if autoInstantiate:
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
            allowed = []
            if src.direction != PortDirection.INOUT:
                if src.width < dst.width:
                    allowed = [WidthMapping.EXTEND_ZERO, WidthMapping.EXTEND_SIGN, WidthMapping.EXTEND_CUSTOM]
                elif src.width > dst.width:
                    allowed = [WidthMapping.TRUNCATE, WidthMapping.PART_SELECT]
                    if dst.width == 1:
                        allowed.append(WidthMapping.BIT_SELECT)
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

        def apply(plan):
            nonlocal connected, skipped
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
        return {"connectedCount": connected, "planSummary": f"{connected} ready, {skipped} skipped"}

    if dryRun:
        loaded, original = _loaded(filePath, text)
        response = _response(loaded, original, bundleBuses)
        return {**response, **smart(loaded.project)}
    return _edit(filePath, text, bundleBuses, smart)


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
    "project.addIp": _add_ip,
    "project.instantiateIp": _instantiate_ip,
    "project.connect": _connect,
    "project.disconnect": _disconnect,
    "project.promoteToTop": _promote_to_top,
    "project.renameTopPort": _rename_top_port,
    "project.removeTopPort": _remove_top_port,
    "project.syncFromWrapper": _sync_from_wrapper,
    "project.applyQuickFix": _quick_fix,
    "project.smartConnect": _smart_connect,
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
