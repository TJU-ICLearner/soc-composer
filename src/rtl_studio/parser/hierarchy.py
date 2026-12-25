"""Read-only top module detection and elaborated RTL hierarchy reports."""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pyslang as slang
from pyslang import ast, syntax

from rtl_studio.core.project import Project

from .slang_parser import _compile, _line_at, _module_definitions, _path_at, _read_sources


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
) -> Iterator[ast.InstanceSymbol | ast.UninstantiatedDefSymbol]:
    for member in members:
        if isinstance(member, (ast.InstanceSymbol, ast.UninstantiatedDefSymbol)):
            yield member
        elif isinstance(member, (ast.GenerateBlockSymbol, ast.GenerateBlockArraySymbol)):
            if not member.isUninstantiated:
                yield from _child_instances(member)
        elif isinstance(member, ast.InstanceArraySymbol):
            yield from _child_instances(member.elements)


def _parameter_value(parameter: ast.ParameterSymbol) -> str:
    value = parameter.value
    integer = value.value
    if isinstance(integer, slang.SVInt) and not integer.hasUnknown:
        return str(int(integer))
    return str(value)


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
        return HierarchyNode(
            name, instance.definitionName, path,
            _path_at(manager, instance.location), _line_at(manager, instance.location),
            is_blackbox=True,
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
    )
    if remaining_depth > 1:
        node.children = [
            _hierarchy_node(child, manager, path, remaining_depth - 1, unresolved)
            for child in _child_instances(body)
        ]
    return node


def analyze_hierarchy(
    rtl_files: Sequence[str | Path],
    *,
    include_paths: Sequence[str | Path] = (),
    defines: Sequence[str] = (),
    top_modules: Sequence[str] = (),
    max_depth: int = 32,
) -> HierarchyReport:
    """Load RTL read-only and elaborate selected tops, counting each root at depth one."""
    manager, trees, _, sources = _read_sources(rtl_files, include_paths, defines)
    diagnostics = sources.diagnostics
    definitions = _module_definitions(_compile(trees))
    candidates = _top_candidates(definitions)
    modules = sorted(definitions)
    selected = list(dict.fromkeys(top_modules)) or candidates
    if not selected and modules:
        selected = modules
        diagnostics.append("No top candidates found. Elaborating each defined module as a root.")

    roots = []
    unresolved = set()
    if trees:
        compilation = _compile(trees, selected)
        instances = {instance.name: instance for instance in compilation.getRoot().topInstances}
        if max_depth > 0:
            roots = [
                _hierarchy_node(instances[name], manager, "", max_depth, unresolved)
                for name in selected if name in instances
            ]
        messages = slang.DiagnosticEngine.reportAll(manager, compilation.getAllDiagnostics()).strip()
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
