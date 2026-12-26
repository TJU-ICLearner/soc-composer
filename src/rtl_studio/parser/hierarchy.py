"""Read-only top module detection and elaborated RTL hierarchy reports."""

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pyslang as slang
from pyslang import ast, syntax

from rtl_studio.core.project import Project

from .slang_parser import (
    _compile,
    _diagnostic_issues,
    _line_at,
    _module_definitions,
    _parameter_metadata,
    _parameter_value,
    _path_at,
    _read_sources,
    _safe_override,
)


@dataclass
class HierarchyNode:
    """An instance linked to its definition, or to its use site for a blackbox."""

    instance_name: str
    module_name: str
    hierarchical_path: str
    source_file: str = ""
    source_line: int = 0
    parameters: dict[str, str] = field(default_factory=dict)
    port_count: int = 0
    is_blackbox: bool = False
    children: list["HierarchyNode"] = field(default_factory=list)
    path_segments: list[str] = field(default_factory=list)
    instance_source_file: str = ""
    instance_source_line: int = 0
    parameter_details: list[dict] = field(default_factory=list)
    inactive_instances: list[dict] = field(default_factory=list)
    truncated: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def total_instances(self) -> int:
        return 1 + sum(child.total_instances for child in self.children)

    @property
    def max_depth(self) -> int:
        return 1 + max((child.max_depth for child in self.children), default=0)

    @property
    def leaf_modules(self) -> list[str]:
        if not self.children:
            return [self.module_name]
        return list(dict.fromkeys(name for child in self.children for name in child.leaf_modules))


@dataclass
class HierarchyReport:
    roots: list[HierarchyNode]
    top_candidates: list[str]
    all_modules: list[str]
    unresolved_modules: list[str]
    diagnostics: list[str]
    total_instances: int
    max_depth: int
    truncated: bool = False
    issues: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _top_candidates(definitions: dict[str, ast.DefinitionSymbol]) -> list[str]:
    referenced = set()
    for name, definition in definitions.items():
        def record_instance(node):
            target = node.type.valueText
            if target != name:
                referenced.add(target)

        # Collect declarations even in generate branches disabled by the default parameters.
        definition.syntax.visit(lookup_table={
            syntax.SyntaxKind.HierarchyInstantiation: record_instance,
        })
    return sorted(definitions.keys() - referenced)


def _child_instances(
    members: Iterable[ast.Symbol],
    *,
    inactive: list | None = None,
) -> Iterator[ast.InstanceSymbol | ast.UninstantiatedDefSymbol]:
    for member in members:
        if isinstance(member, ast.UninstantiatedDefSymbol) or (
            isinstance(member, ast.InstanceSymbol) and member.isModule
        ):
            yield member
        elif isinstance(member, (ast.GenerateBlockSymbol, ast.GenerateBlockArraySymbol)):
            if not member.isUninstantiated:
                yield from _child_instances(member, inactive=inactive)
            elif inactive is not None:
                inactive.extend(_child_instances(member, inactive=inactive))
        elif isinstance(member, ast.InstanceArraySymbol):
            yield from _child_instances(member.elements, inactive=inactive)


_SEGMENTS = re.compile(r"\\\S+ ?|[^.\\]+")


def _path_segments(path):
    # Slang renders escaped identifiers with a trailing delimiter and retains array indices.
    return _SEGMENTS.findall(path)


def _instance_location(instance, manager):
    location = instance.location
    if location:
        location = manager.getFullyExpandedLoc(location)
    return {
        "path_segments": _path_segments(instance.hierarchicalPath),
        "instance_source_file": _path_at(manager, location),
        "instance_source_line": _line_at(manager, location),
    }


def _override_arguments(instance, overrides, options, *, qualified=False):
    parameters = {parameter.name: parameter for parameter in instance.body.parameters if not parameter.isLocalParam}
    prefix = instance.hierarchicalPath + "." if qualified else ""
    arguments = []
    for name, value in overrides.items():
        parameter = parameters.get(name)
        if parameter is None:
            raise ValueError(f"Unknown overridable parameter {name!r} in {instance.definition.name}")
        if isinstance(parameter, ast.TypeParameterSymbol):
            raise ValueError(f"Type parameter {name!r} requires an explicit RTL parameter binding")
        spelling = parameter.syntax.name.rawText
        if spelling.startswith("\\"):
            spelling += " "
        arguments.append(f"{prefix}{spelling}={_safe_override(str(value), False, options)}")
    return arguments


def _hierarchy_node(
    instance: ast.InstanceSymbol | ast.UninstantiatedDefSymbol,
    manager: slang.SourceManager,
    parent_path: str,
    remaining_depth: int,
    unresolved: set[str],
) -> HierarchyNode:
    path = instance.hierarchicalPath
    name = path.removeprefix(parent_path + ".") if parent_path else instance.name
    if isinstance(instance, ast.UninstantiatedDefSymbol):
        unresolved.add(instance.definitionName)
        location = _instance_location(instance, manager)
        return HierarchyNode(
            name, instance.definitionName, path,
            location["instance_source_file"], location["instance_source_line"],
            is_blackbox=True, **location,
        )

    definition = instance.definition
    body = instance.body
    parameters = {
        parameter.name: _parameter_value(parameter)
        for parameter in body.parameters
        if isinstance(parameter, ast.ParameterSymbol) and not parameter.isLocalParam
    }
    node = HierarchyNode(
        name, definition.name, path,
        _path_at(manager, definition.location), _line_at(manager, definition.location),
        parameters=parameters, port_count=len(body.portList),
        parameter_details=_parameter_metadata(body, manager), **_instance_location(instance, manager),
    )
    inactive = []
    children = list(_child_instances(body, inactive=inactive))
    node.inactive_instances = [
        {**_instance_location(child, manager), "module_name": (
            child.definitionName if isinstance(child, ast.UninstantiatedDefSymbol) else child.definition.name
        )}
        for child in inactive
    ]
    if remaining_depth > 1:
        node.children = [
            _hierarchy_node(child, manager, path, remaining_depth - 1, unresolved)
            for child in children
        ]
    node.truncated = (remaining_depth <= 1 and bool(children)) or any(child.truncated for child in node.children)
    return node


def analyze_hierarchy(
    rtl_files: Sequence[str | Path],
    *,
    include_paths: Sequence[str | Path] = (),
    defines: Sequence[str] = (),
    top_modules: Sequence[str] = (),
    max_depth: int = 32,
    overrides: Mapping[str, str] | None = None,
) -> HierarchyReport:
    """Load RTL read-only and elaborate selected tops, counting each root at depth one."""
    manager, trees, options, sources = _read_sources(rtl_files, include_paths, defines)
    return _analyze_hierarchy(manager, trees, options, sources.diagnostics, top_modules, max_depth, overrides)


def _analyze_hierarchy(manager, trees, options, diagnostics, top_modules=(), max_depth=32, overrides=None):
    diagnostics = list(diagnostics)
    initial = _compile(trees)
    definitions = _module_definitions(initial)
    candidates = _top_candidates(definitions)
    modules = sorted(definitions)
    selected = list(dict.fromkeys(top_modules)) or candidates
    if not selected and modules:
        selected = modules
        diagnostics.append("No top candidates found. Elaborating each defined module as a root.")

    roots = []
    unresolved = set()
    issues = []
    if trees:
        compilation = _compile(trees, selected)
        instances = {instance.name: instance for instance in compilation.getRoot().topInstances}
        if overrides:
            if len(selected) != 1 or selected[0] not in instances:
                raise ValueError("Parameter overrides require one known top module")
            arguments = _override_arguments(instances[selected[0]], overrides, options)
            compilation = _compile(trees, selected, arguments)
            instances = {instance.name: instance for instance in compilation.getRoot().topInstances}
        if max_depth > 0:
            roots = [
                _hierarchy_node(instances[name], manager, "", max_depth, unresolved)
                for name in selected if name in instances
            ]
        compiler_diagnostics = compilation.getAllDiagnostics()
        messages = slang.DiagnosticEngine.reportAll(manager, compiler_diagnostics).strip()
        issues.extend(_diagnostic_issues(manager, compiler_diagnostics))
        if messages:
            diagnostics.append(messages)
        if not modules and not diagnostics:
            diagnostics.append("No module definitions found.")
    elif not diagnostics:
        diagnostics.append("No RTL sources provided.")

    return HierarchyReport(
        roots, candidates, modules, sorted(unresolved), diagnostics,
        sum(node.total_instances for node in roots),
        max((node.max_depth for node in roots), default=0),
        (max_depth <= 0 and bool(selected)) or any(node.truncated for node in roots), issues,
    )


def analyze_project_hierarchy(
    project: Project, *, top_modules: Sequence[str] = (),
) -> HierarchyReport:
    """Analyze a project's RTL using its file order and preprocessing settings."""
    return analyze_hierarchy(
        project.ordered_rtl_files(), include_paths=project.settings.include_paths,
        defines=project.settings.defines, top_modules=top_modules,
    )


def detect_top_candidates(
    rtl_files: Sequence[str | Path],
    *,
    include_paths: Sequence[str | Path] = (),
    defines: Sequence[str] = (),
) -> list[str]:
    """Find modules with no instantiation in another module's source."""
    _, trees, _, _ = _read_sources(rtl_files, include_paths, defines)
    return _top_candidates(_module_definitions(_compile(trees)))


def format_hierarchy_tree(
    report: HierarchyReport, *, show_params: bool = True, show_ports: bool = True,
) -> str:
    """Render module instances in a Unicode tree."""
    def label(node: HierarchyNode, *, root: bool = False) -> str:
        text = node.module_name if root else f"{node.instance_name}: {node.module_name}"
        if show_params and node.parameters:
            params = ", ".join(f"{name}={value}" for name, value in node.parameters.items())
            text += f" ({params})"
        if node.is_blackbox:
            text += " [blackbox]"
        elif show_ports:
            ports = f"{node.port_count} port" + ("" if node.port_count == 1 else "s")
            text += f" ({ports})" if root else f" [{ports}]"
        return text

    def render_children(node: HierarchyNode, prefix: str) -> None:
        for index, child in enumerate(node.children):
            last = index == len(node.children) - 1
            branch = "└── " if last else "├── "
            lines.append(prefix + branch + label(child))
            render_children(child, prefix + ("    " if last else "│   "))

    lines = []
    for root in report.roots:
        lines.append(label(root, root=True))
        render_children(root, "")
    return "\n".join(lines)
