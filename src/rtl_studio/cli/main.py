"""Inspect, edit, and generate RTL integration wrappers."""

import argparse
import importlib
import json
import re
import shutil
import sys
import tempfile
from dataclasses import asdict, replace
from importlib.metadata import version
from pathlib import Path

from rtl_studio import __version__
from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.project import Project
from rtl_studio.core.smart_wiring import (
    apply_wiring_plan, plan_bus_bundle_match, plan_clock_reset_broadcast, plan_exact_name_match,
    plan_regex_prefix_match,
)
from rtl_studio.core.table_io import export_connection_table, import_connection_table
from rtl_studio.generator.verilator import run_verilator_lint, verilator_version
from rtl_studio.generator.wrapper_gen import DrcBlockedError, GenerationOptions, WrapperGenerator
from rtl_studio.parser.dependency import collect_source_inputs


def _json(data):
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _smoke(directory):
    from rtl_studio.parser.slang_parser import parse_files

    source = directory / "rtl_studio_smoke.sv"
    source.write_text("module smoke_cell(input logic a, output logic z); assign z=a; endmodule\n", encoding="utf-8")
    parsed = parse_files([source])
    project = Project("Doctor smoke check")
    project.modules = parsed.modules
    project.add_instance("smoke_cell", "u_smoke")
    project.connection_engine.input_from_top_port("u_smoke.a")
    project.connection_engine.output_to_top_port("u_smoke.z")
    report = DrcChecker.run(project)
    wrapper = WrapperGenerator.generate(project, drc_report=report)
    if report.findings or "smoke_cell u_smoke" not in wrapper:
        raise RuntimeError("The generated smoke design did not match the expected result")


def _doctor(args):
    checks = []

    def record(name, required, passed, detail):
        checks.append({"name": name, "required": required, "passed": passed, "detail": detail})

    python = ".".join(map(str, sys.version_info[:3]))
    record("Python", True, sys.version_info >= (3, 12), python)
    for package, required in (("pyslang", True), ("jinja2", True), ("PySide6", False)):
        try:
            importlib.import_module(package)
            record(package, required, True, version(package))
        except (ImportError, OSError) as error:
            record(package, required, False, str(error) if required else "Unavailable")
    verilator = verilator_version()
    record("Verilator", False, bool(verilator), verilator or "Unavailable")
    try:
        with tempfile.TemporaryDirectory(prefix="rtl-studio-doctor-") as directory:
            root = Path(directory)
            probe = root / "write-check"
            probe.write_text("ok", encoding="utf-8")
            if probe.read_text(encoding="utf-8") != "ok":
                raise OSError("Temporary file read-back failed")
            record("Temporary directory", True, True, "Write and read-back passed")
            try:
                _smoke(root)
                record("Integration smoke check", True, True, "Parse, connect, DRC and generation passed")
            except (ImportError, OSError, ValueError, RuntimeError, KeyError) as error:
                record("Integration smoke check", True, False, str(error))
    except OSError as error:
        record("Temporary directory", True, False, str(error))
    passed = all(check["passed"] or not check["required"] for check in checks)
    if args.json:
        _json({"passed": passed, "checks": checks})
    else:
        for check in checks:
            status = "OK" if check["passed"] else "FAIL" if check["required"] else "OPTIONAL"
            print(f"{status:8} {check['name']:<24} {check['detail']}")
        print(f"Doctor {'passed' if passed else 'failed'}")
    return 0 if passed else 1


def _example_path():
    package = Path(__file__).resolve().parents[1]
    roots = [package / "_examples", package.parents[1] / "examples"]
    for root in roots:
        candidate = root / "acceptance_example" / "acceptance_example.rtlis"
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("The bundled acceptance project could not be found")


def _example(args):
    path = _example_path()
    if args.dest is not None:
        root = path.parent
        target = args.dest.resolve()
        if target.is_relative_to(root):
            raise ValueError("Example destination must be outside the bundled example")
        entries = [entry for entry in root.rglob("*") if "__pycache__" not in entry.parts]
        for entry in entries:
            destination = target / entry.relative_to(root)
            if destination.exists() and (entry.is_file() or not destination.is_dir()):
                raise FileExistsError(f"Example destination already exists: {destination}")
        shutil.copytree(root, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        path = target / path.name
    print(path)
    return 0


def _parse(args):
    project = Project.load(args.project)
    result = {
        "project_name": project.project_name,
        "module_count": len(project.modules),
        "instance_count": len(project.instances),
        "modules": [
            {"name": mod.module_name, "ports": len(mod.ports), "parameters": len(mod.parameters), "status": mod.parse_status}
            for mod in project.modules.values()
        ],
        "instances": [
            {"name": inst.instance_name, "module": inst.module_name, "status": inst.status}
            for inst in project.instances.values()
        ],
    }
    if args.check_changes:
        from rtl_studio.parser.sync import detect_source_changes

        diff = detect_source_changes(project)
        result["source_changes"] = {
            "has_changes": diff.has_changes, "changed_files": diff.changed_files,
            "added_modules": diff.added_modules, "removed_modules": diff.removed_modules,
            "changed_modules": diff.changed_modules,
            "port_diffs": {name: asdict(ports) for name, ports in diff.port_diffs.items()},
        }
    if args.json:
        _json(result)
    else:
        print(f"{project.project_name} — {len(project.modules)} module(s), {len(project.instances)} instance(s)")
        for module in result["modules"]:
            print(f"  {module['name']}: {module['ports']} port(s), {module['parameters']} parameter(s) [{module['status']}]")
        for instance in result["instances"]:
            print(f"  {instance['name']} ({instance['module']}) [{instance['status']}]")
        if args.check_changes:
            print(f"Source changes: {len(diff.changed_files)} file(s)")
            for path in diff.changed_files:
                print(f"  {path}")
            for label, modules in (
                ("Added", diff.added_modules), ("Removed", diff.removed_modules), ("Changed", diff.changed_modules),
            ):
                if modules:
                    print(f"  {label} modules: {', '.join(modules)}")
    return 0


def _drc(args):
    report = DrcChecker.run(Project.load(args.project))
    if args.json:
        _json(report.to_dict())
    else:
        state = "PASSED" if report.passed else "NOT PASSED"
        print(f"DRC {state}: {report.error_count} error(s), {report.warning_count} warning(s), "
              f"{report.info_count} info, {report.waived_count} waived")
        if report.findings:
            print(report.format_table())
    return 0 if report.passed else 1


def _generation_options(project, args):
    defaults = GenerationOptions.from_project(project)
    return replace(
        defaults, top_module_name=getattr(args, "top", None) or defaults.top_module_name,
        language=args.lang or defaults.language, ansi_style=defaults.ansi_style and not args.non_ansi,
        force=args.force,
    )


def _generate(args):
    project = Project.load(args.project)
    options = _generation_options(project, args)
    default_dir = Path(project.settings.output_dir) if project.settings.output_dir else project.path.parent
    target = WrapperGenerator.save(project, args.output or default_dir / options.top_module_name, options)
    print(target)
    return 0


def _lint(args):
    project = Project.load(args.project)
    options = _generation_options(project, args)
    wrapper = WrapperGenerator.generate(project, options)
    result = run_verilator_lint(project, wrapper, top_module_name=options.top_module_name, language=options.language)
    if result.stdout:
        print(result.stdout.rstrip())
    if result.stderr:
        print(result.stderr.rstrip(), file=sys.stderr)
    print(result.message, file=sys.stdout if result.passed else sys.stderr)
    return 0 if result.passed else 1


def _build_wiring_plan(project, args):
    match args.mode:
        case "exact":
            return plan_exact_name_match(project)
        case "clk-rst":
            return plan_clock_reset_broadcast(project, clock_source=args.clock, reset_source=args.reset)
        case "regex":
            return plan_regex_prefix_match(
                project, source_pattern=args.source_pattern, target_pattern=args.target_pattern,
                source_owner=args.source_owner, target_owner=args.target_owner,
            )
        case "bus":
            return plan_bus_bundle_match(
                project, source_owner=args.source_owner, target_owner=args.target_owner,
                source_prefix=args.source_prefix, target_prefix=args.target_prefix,
            )


def _auto_connect(args):
    project = Project.load(args.project)
    plan = _build_wiring_plan(project, args)
    applied_count, errors = (0, []) if args.dry_run else apply_wiring_plan(project, plan)
    if args.save and not args.dry_run:
        project.save()
    if args.json:
        _json({
            **asdict(plan), "mode": args.mode, "dry_run": args.dry_run, "summary": plan.summary(),
            "valid_count": plan.valid_count, "skipped_count": plan.skipped_count,
            "applied_count": applied_count, "errors": errors,
        })
    else:
        print(f"Smart wiring plan ({args.mode}) · {plan.summary()}")
        if args.dry_run:
            for proposal in plan.proposals:
                if proposal.valid:
                    print(f"  {proposal.source} → {proposal.destination} ({proposal.rule})")
        if not args.dry_run:
            print(f"Applied {applied_count} connection(s)")
        for proposal in [*plan.proposals, *plan.skipped]:
            if not proposal.valid:
                print(f"  Skipped {proposal.destination or proposal.source} · {proposal.conflict_reason}")
        for error in errors:
            print(error, file=sys.stderr)
    return 1 if errors and not applied_count else 0


def _export_table(args):
    print(export_connection_table(Project.load(args.project), args.output, fmt=args.format))
    return 0


def _import_table(args):
    project = Project.load(args.project)
    report = import_connection_table(
        project, args.table_path, fmt=args.format, dry_run=args.dry_run, replace_existing=args.replace,
    )
    if args.save and not args.dry_run:
        project.save()
    if args.json:
        _json(asdict(report))
    else:
        state = "Dry run" if args.dry_run else "Import applied" if report.applied else "No changes applied"
        print(f"{state}. {report.summary()}")
        for error in report.errors:
            print(error)
    return 1 if report.errors and not report.applied else 0


def _import_ip(args):
    if args.project is not None and args.project.exists():
        project = Project.load(args.project)
    elif args.project is not None:
        project = Project(args.project.stem, path=args.project)
    else:
        project = Project()

    first, *other_sources = args.sources
    if not other_sources and (first.is_dir() or first.suffix.lower() == ".f"):
        if not first.exists():
            raise FileNotFoundError(f"Source does not exist: {first}")
        source = first
    else:
        if any(path.suffix.lower() == ".f" and not path.is_dir() for path in args.sources):
            raise ValueError("Import an IP from one filelist or from RTL files and directories")
        source, _, _ = collect_source_inputs(args.sources)

    package = project.import_ip(
        source, ip_name=args.name, top_module=args.top, auto_instantiate=args.instantiate,
    )
    if package.top_module not in package.module_names:
        message = f"Top module {args.top!r} was not found" if args.top else "No IP top module was found"
        raise ValueError("\n".join([message, *package.diagnostics]))
    if args.save:
        project.save()
    summary = {
        "name": package.ip_name, "top_module": package.top_module, "candidate_tops": package.candidate_tops,
        "internal_modules": package.internal_modules, "file_count": len(package.rtl_files),
    }
    if args.json:
        _json(summary)
    else:
        print(f"{package.ip_name} — top module {package.top_module} ({summary['file_count']} RTL file(s))")
        print(f"  Candidate tops: {', '.join(package.candidate_tops) or '—'}")
        print(f"  Internal modules: {', '.join(package.internal_modules) or '—'}")
    return 0


def _hierarchy(args):
    from rtl_studio.parser.hierarchy import analyze_hierarchy, analyze_project_hierarchy, format_hierarchy_tree

    tops = [args.top] if args.top else []
    if not args.target.is_dir() and args.target.suffix.lower() in {".rtlis", ".ldrit"}:
        report = analyze_project_hierarchy(Project.load(args.target), top_modules=tops)
    else:
        files, options, diagnostics = collect_source_inputs([args.target])
        report = analyze_hierarchy(files, top_modules=tops, **options)
        report.diagnostics[:0] = diagnostics
    if args.json:
        _json(report.to_dict())
    else:
        tree = format_hierarchy_tree(report)
        if tree:
            print(tree)
        for diagnostic in report.diagnostics:
            print(diagnostic, file=sys.stderr)
    return 0


def _import_top(args):
    from rtl_studio.parser.reverse_import import reverse_import_top

    files, options, diagnostics = collect_source_inputs(args.sources)
    project, report = reverse_import_top(files, args.top, **options)
    report.warnings[:0] = diagnostics
    project.save(args.output)
    if args.json:
        _json(report.to_dict())
    else:
        print(report.summary())
    return 0


def _gui(args):
    try:
        from rtl_studio.gui.app import launch_gui
    except ImportError as error:
        if (error.name or "").split(".")[0] not in {"PySide6", "shiboken6"}:
            raise
        print("The Qt GUI is unavailable. Install it with `uv sync --extra gui`.", file=sys.stderr)
        return 1
    return launch_gui(args.project, open_example=args.example)


def _serve_rpc(_args):
    from rtl_studio.server.rpc_server import main as serve_rpc

    serve_rpc()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rtl-studio", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    subcommands = parser.add_subparsers(dest="command")
    rpc = subcommands.add_parser("serve-rpc", help="Serve newline-delimited JSON-RPC over standard I/O")
    rpc.set_defaults(run=_serve_rpc)
    doctor = subcommands.add_parser("doctor", help="Check dependencies and run a smoke design")
    doctor.add_argument("--json", action="store_true")
    doctor.set_defaults(run=_doctor)

    example = subcommands.add_parser("example", help="Locate or copy the acceptance example")
    example.add_argument("--dest", type=Path)
    example.set_defaults(run=_example)

    gui = subcommands.add_parser("gui", help="Open the Qt workbench")
    target = gui.add_mutually_exclusive_group()
    target.add_argument("project", nargs="?", help="path to a .rtlis or .ldrit project")
    target.add_argument("--example", action="store_true", help="open the bundled acceptance project")
    gui.set_defaults(run=_gui)

    for name, handler, help_text in (
        ("parse", _parse, "Show the saved RTL catalog and instances"),
        ("drc", _drc, "Check the project for design rule violations"),
        ("generate", _generate, "Write a wrapper"),
        ("lint", _lint, "Lint the generated wrapper with Verilator"),
    ):
        command = subcommands.add_parser(name, help=help_text)
        command.add_argument("project", type=Path)
        command.set_defaults(run=handler)
        if name in ("parse", "drc"):
            command.add_argument("--json", action="store_true")
        if name == "parse":
            command.add_argument("--check-changes", action="store_true")
        if name in ("generate", "lint"):
            command.add_argument("--lang", choices=("verilog", "sv"))
            command.add_argument("--non-ansi", action="store_true")
            command.add_argument("--force", action="store_true")
        if name == "generate":
            command.add_argument("-o", "--output", type=Path)
            command.add_argument("--top")

    auto_connect = subcommands.add_parser("auto-connect", help="Preview or apply a smart wiring plan")
    auto_connect.add_argument("project", type=Path)
    auto_connect.add_argument("--mode", choices=("exact", "clk-rst", "regex", "bus"), required=True)
    auto_connect.add_argument("--clock", metavar="REF")
    auto_connect.add_argument("--reset", metavar="REF")
    auto_connect.add_argument("--source-pattern", metavar="REGEX")
    auto_connect.add_argument("--target-pattern", metavar="REGEX")
    auto_connect.add_argument("--source-owner", metavar="NAME")
    auto_connect.add_argument("--target-owner", metavar="NAME")
    auto_connect.add_argument("--source-prefix", metavar="STR", default="")
    auto_connect.add_argument("--target-prefix", metavar="STR", default="")
    auto_connect.add_argument("--dry-run", action="store_true")
    auto_connect.add_argument("--save", action="store_true")
    auto_connect.add_argument("--json", action="store_true")
    auto_connect.set_defaults(run=_auto_connect)

    export_table = subcommands.add_parser("export-table", help="Export a connection table")
    export_table.add_argument("project", type=Path)
    export_table.add_argument("-o", "--output", type=Path, required=True)
    export_table.add_argument("--format", choices=("csv", "json", "yaml"))
    export_table.set_defaults(run=_export_table)

    import_table = subcommands.add_parser("import-table", help="Preview or import a connection table")
    import_table.add_argument("project", type=Path)
    import_table.add_argument("table_path", type=Path)
    import_table.add_argument("--format", choices=("csv", "json", "yaml"))
    import_table.add_argument("--dry-run", action="store_true")
    import_table.add_argument("--replace", action="store_true")
    import_table.add_argument("--save", action="store_true")
    import_table.add_argument("--json", action="store_true")
    import_table.set_defaults(run=_import_table)

    import_ip = subcommands.add_parser("import-ip", help="Import an IP package and optionally instantiate its top")
    import_ip.add_argument("sources", nargs="+", type=Path)
    import_ip.add_argument("--name", metavar="IP", default="")
    import_ip.add_argument("--top", metavar="MODULE", default="")
    import_ip.add_argument("--project", type=Path)
    import_ip.add_argument("--instantiate", action="store_true")
    import_ip.add_argument("--save", action="store_true")
    import_ip.add_argument("--json", action="store_true")
    import_ip.set_defaults(run=_import_ip)

    hierarchy = subcommands.add_parser("hierarchy", help="Show the RTL module and instance hierarchy")
    hierarchy.add_argument("target", type=Path, help="a project, filelist, directory, or RTL file")
    hierarchy.add_argument("--top", metavar="MODULE")
    hierarchy.add_argument("--json", action="store_true")
    hierarchy.set_defaults(run=_hierarchy)

    import_top = subcommands.add_parser("import-top", help="Reconstruct a project from an RTL wrapper")
    import_top.add_argument("sources", nargs="+", type=Path)
    import_top.add_argument("--top", metavar="MODULE", required=True)
    import_top.add_argument("-o", "--output", type=Path, required=True)
    import_top.add_argument("--json", action="store_true")
    import_top.set_defaults(run=_import_top)

    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "auto-connect":
        if args.mode == "regex" and (args.source_pattern is None or args.target_pattern is None):
            auto_connect.error("regex mode requires --source-pattern and --target-pattern")
        if args.mode == "bus" and (not args.source_owner or not args.target_owner):
            auto_connect.error("bus mode requires --source-owner and --target-owner")
    if args.command == "import-ip" and args.save and args.project is None:
        import_ip.error("--save requires --project")
    try:
        return args.run(args)
    except DrcBlockedError as error:
        print(error, file=sys.stderr)
        table = error.report.format_table()
        if table:
            print(table, file=sys.stderr)
        return 2
    except (OSError, KeyError, ValueError, re.error) as error:
        print(f"rtl-studio: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
