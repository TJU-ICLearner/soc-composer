"""Read-only SystemVerilog analysis using pyslang's syntax and semantic APIs."""

from collections import defaultdict
from dataclasses import dataclass, field
from hashlib import file_digest
from os import fstat
from pathlib import Path

import pyslang as slang
from pyslang import ast, parsing, syntax

from rtl_studio.core.models import (
    InstanceStatus,
    ModuleDefinition,
    ModuleParseStatus,
    ParameterInfo,
    PortDirection,
    PortInfo,
    PortTypeStatus,
)

from .dependency import HEADER_SUFFIXES
from .filelist import library_candidates


@dataclass
class ParseResult:
    modules: dict[str, ModuleDefinition] = field(default_factory=dict)
    diagnostics: list[str] = field(default_factory=list)
    file_fingerprints: dict[str, tuple[float, str]] = field(default_factory=dict)
    source_paths: list[str] = field(default_factory=list)


def source_fingerprint(path) -> tuple[float, str]:
    with Path(path).open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
        return fstat(stream.fileno()).st_mtime, digest


def _path_at(manager, location):
    if not location:
        return ""
    location = manager.getFullyOriginalLoc(location)
    return str(manager.getFullPath(location.buffer))


def _line_at(manager, location):
    return manager.getLineNumber(manager.getFullyOriginalLoc(location)) if location else 0


def _preprocess_options(files, include_paths, defines):
    options = parsing.PreprocessorOptions()
    options.additionalIncludePaths = list(dict.fromkeys(
        [str(Path(path).resolve()) for path in include_paths] + [str(Path(file).parent) for file in files]
    ))
    options.predefines = [define.removeprefix("-D") for define in defines]
    return slang.Bag([options])


def _compile(trees, tops=(), overrides=()):
    options = ast.CompilationOptions()
    options.topModules = set(tops)
    options.paramOverrides = list(overrides)
    options.flags |= (
        ast.CompilationFlags.IgnoreUnknownModules
        | ast.CompilationFlags.AllowInvalidTop
        | ast.CompilationFlags.AllowTopLevelIfacePorts
    )
    compilation = ast.Compilation(slang.Bag([options]))
    for tree in trees:
        compilation.addSyntaxTree(tree)
    return compilation


def _read_sources(rtl_files, include_paths, defines, *, manager=None, admit=None):
    files = list(dict.fromkeys(str(Path(file).resolve()) for file in rtl_files))
    options = _preprocess_options(files, include_paths, defines)
    if manager is None:
        manager = slang.SourceManager()
    trees = []
    diagnostics = []
    fingerprints = {}
    included = set()
    source_paths = []

    def read(path):
        try:
            if admit is not None and not admit(Path(path), 0):
                return
            fingerprints[path] = source_fingerprint(path)
            tree = syntax.SyntaxTree.fromFile(path, manager, options)
        except (OSError, RuntimeError, ValueError) as error:
            diagnostics.append(f"{path}: {error}")
            return
        usable = True
        for directive in tree.getIncludeDirectives():
            if not directive.buffer:
                continue
            included_path = str(manager.getFullPath(directive.buffer.id))
            if not included_path or not Path(included_path).is_absolute():
                continue
            included.add(included_path)
            if included_path not in fingerprints:
                try:
                    depth = 1
                    location = manager.getIncludedFrom(directive.buffer.id)
                    while location and manager.isIncludedFileLoc(location):
                        depth += 1
                        location = manager.getIncludedFrom(location.buffer)
                    if admit is not None and not admit(Path(included_path), depth):
                        usable = False
                        continue
                    fingerprints[included_path] = source_fingerprint(included_path)
                except OSError as error:
                    diagnostics.append(f"{included_path}: {error}")
        if usable:
            trees.append(tree)
            source_paths.append(path)

    header_suffixes = HEADER_SUFFIXES | {".h"}
    for path in files:
        if Path(path).suffix.lower() not in header_suffixes:
            read(path)
    for path in files:
        if Path(path).suffix.lower() in header_suffixes and path not in included:
            read(path)
    return manager, trees, options, ParseResult(
        diagnostics=diagnostics, file_fingerprints=fingerprints, source_paths=source_paths,
    )


_DECLARATIONS = (
    syntax.SyntaxKind.ModuleDeclaration, syntax.SyntaxKind.InterfaceDeclaration, syntax.SyntaxKind.PackageDeclaration,
)


@dataclass
class _SyntaxSource:
    path: str
    tree: syntax.SyntaxTree
    context: tuple
    declarations: dict
    references: set


def _syntax_source(path, tree, context):
    declarations = defaultdict(list)
    references = set()

    def declare(node):
        declarations[node.header.name.valueText].append(node)

    def scoped(node):
        if isinstance(node.left, syntax.IdentifierNameSyntax):
            references.add(node.left.identifier.valueText)

    def named_type(node):
        if isinstance(node.name, syntax.IdentifierNameSyntax):
            references.add(node.name.identifier.valueText)

    tree.root.visit(lookup_table={
        **dict.fromkeys(_DECLARATIONS, declare),
        syntax.SyntaxKind.HierarchyInstantiation: lambda node: references.add(node.type.valueText),
        syntax.SyntaxKind.PackageImportItem: lambda node: references.add(node.package.valueText),
        syntax.SyntaxKind.ScopedName: scoped,
        syntax.SyntaxKind.InterfacePortHeader: lambda node: references.add(node.nameOrKeyword.valueText),
        syntax.SyntaxKind.NamedType: named_type,
    })
    return _SyntaxSource(path, tree, context, dict(declarations), references)


class _LibrarySearch:
    """Resolve module providers in filelist library order, caching parsed library files."""

    def __init__(self, filelist, load):
        self.filelist = filelist
        self.load = load
        self.by_name = {}
        self.by_path = {}
        if filelist and filelist.lib_files:
            for source in load(filelist.lib_files):
                self.by_path[source.path] = source
                for name in source.declarations:
                    self.by_name.setdefault(name, source)

    def find(self, name):
        if self.filelist is None or name in self.by_name:
            return self.by_name.get(name)
        for path in library_candidates([name], self.filelist.lib_dirs, self.filelist.lib_exts):
            if path not in self.by_path:
                self.by_path[path] = next(iter(self.load([path])), None)
            source = self.by_path[path]
            if source is not None and name in source.declarations:
                return source
        return None


def filelist_compilation_files(filelist, additional_sources=()):
    """Return ordered filelist sources and only the library files they reference."""
    files = dict.fromkeys(filelist.rtl_files)
    if not (filelist.lib_dirs or filelist.lib_files):
        return list(files)
    manager = slang.SourceManager()
    context = (filelist.include_paths, filelist.defines)

    def load(paths):
        _, trees, _, read = _read_sources(paths, *context, manager=manager)
        return [_syntax_source(path, tree, context) for path, tree in zip(read.source_paths, trees)]

    sources = load([*files, *additional_sources])
    if not any(source.declarations or source.references for source in sources):
        for path in filelist.resolve_library_files():
            files[path] = None
        return list(files)
    library = _LibrarySearch(filelist, load)
    known = {name for source in sources for name in source.declarations}
    checked = set()
    for source in sources:
        for name in sorted(source.references - known - checked):
            checked.add(name)
            provider = library.find(name)
            if provider is not None and provider.path not in files:
                files[provider.path] = None
                sources.append(provider)
                known.update(provider.declarations)
    return list(files)


def _module_definitions(compilation):
    return {
        definition.name: definition for definition in compilation.getDefinitions()
        if definition.definitionKind == ast.DefinitionKind.Module
    }


def _declared_modules(trees):
    """Keep every module declaration, including duplicate names rejected by elaboration."""
    declarations = {}

    def record(node):
        if node.header.moduleKeyword.kind == parsing.TokenKind.ModuleKeyword:
            declarations.setdefault(node.header.name.valueText, []).append(node)

    for tree in trees:
        tree.root.visit(lookup_table={syntax.SyntaxKind.ModuleDeclaration: record})
    return declarations


def _diagnostic_issues(manager, diagnostics):
    engine = slang.DiagnosticEngine(manager)
    issues = []
    for diagnostic in diagnostics:
        issue = {
            "code": str(diagnostic.code).removeprefix("DiagCode(").removesuffix(")"),
            "severity": "error" if diagnostic.isError() else "warning",
            "message": engine.formatMessage(diagnostic),
        }
        location = diagnostic.location
        path = _path_at(manager, location)
        if path and Path(path).is_absolute():
            issue.update(path=path, line=_line_at(manager, location))
        issues.append(issue)
    return issues


def _param_initializer(node):
    if isinstance(node, syntax.TypeAssignmentSyntax):
        assignment = node.assignment
        return assignment, assignment.type if assignment is not None else None
    initializer = node.initializer
    return initializer, initializer.expr if initializer is not None else None


def _expanded(node):
    return (
        syntax.SyntaxPrinter().setExpandMacros(True).setExpandIncludes(True)
        .setIncludeDirectives(False).print(node).str()
    )


def _parameter_info(parameter, manager):
    _, value_node = _param_initializer(parameter.syntax)
    value_int = None
    if isinstance(parameter, ast.ParameterSymbol):
        value = parameter.value.value
        if isinstance(value, slang.SVInt) and not value.hasUnknown:
            value_int = int(value)
    return ParameterInfo(
        parameter.name, _expanded(value_node).strip() if value_node is not None else "", value_int,
        _line_at(manager, parameter.location), value_node is not None,
    )


def _parameter_value(parameter):
    if isinstance(parameter, ast.TypeParameterSymbol):
        return str(parameter.targetType.type)
    value = parameter.value
    integer = value.value
    if isinstance(integer, slang.SVInt) and not integer.hasUnknown:
        return str(int(integer))
    return str(value)


def _parameter_metadata(body, manager):
    result = []
    for parameter in body.parameters:
        if parameter.syntax is None:
            continue
        info = _parameter_info(parameter, manager)
        declaration = parameter.syntax.parent
        result.append({
            "name": parameter.name, "defaultExpr": info.default_value,
            "effective": _parameter_value(parameter), "overridable": not parameter.isLocalParam,
            "sourceLine": info.source_line,
            "path": _path_at(manager, parameter.location),
            "declaration": str(declaration).strip(),
        })
    return result


def _port_range_expressions(port):
    symbol = getattr(port, "internalSymbol", None)
    declared = symbol.declaredType if symbol is not None else None
    return "".join(str(dimension).strip() for dimension in getattr(
        declared.typeSyntax if declared is not None else None, "dimensions", (),
    ))


_DIRECTIONS = {
    ast.ArgumentDirection.In: PortDirection.INPUT,
    ast.ArgumentDirection.Out: PortDirection.OUTPUT,
    ast.ArgumentDirection.InOut: PortDirection.INOUT,
    ast.ArgumentDirection.Ref: PortDirection.INOUT,
}


def _has_integral_dimension(port):
    symbol = getattr(port, "internalSymbol", None)
    data_type = symbol.declaredType.typeSyntax if symbol is not None and symbol.declaredType else None
    return isinstance(data_type, (syntax.IntegerTypeSyntax, syntax.ImplicitTypeSyntax)) and bool(data_type.dimensions)


def _port_info(port, index, manager, is_ansi):
    source_line = _line_at(manager, port.location)
    if isinstance(port, ast.InterfacePortSymbol):
        interface = port.interfaceDef.name if port.interfaceDef is not None else "interface"
        canonical = f"{interface}.{port.modport}" if port.modport else interface
        data_type = f"interface:{canonical}" if canonical != "interface" else canonical
        return PortInfo(
            port.name, PortDirection.INOUT, data_type=data_type, declaration_order=index,
            source_line=source_line, type_status=PortTypeStatus.UNSUPPORTED_INTERFACE,
            type_reason=f"Interface port requires an interface connection ({canonical})",
            canonical_type=canonical, is_ansi=is_ansi,
        )

    port_type = port.type
    canonical = port_type.canonicalType
    declared = port_type
    ranges = []
    while declared.isPackedArray and not declared.isAlias:
        declared = declared.canonicalType
        ranges.append(str(declared.range))
        declared = declared.elementType
    if not ranges and canonical.isPackedArray and canonical.isSimpleBitVector:
        ranges.append(str(canonical.range))
    type_name = declared.name or str(declared)
    canonical_name = port_type.lexicalPath if port_type.isAlias else str(port_type)
    status = PortTypeStatus.OK
    reason = ""
    width = None
    if port.direction == ast.ArgumentDirection.Ref:
        status, reason = PortTypeStatus.UNSUPPORTED_TYPE, "Ref ports are unsupported"
    elif port_type.isVirtualInterface:
        status, reason = PortTypeStatus.UNSUPPORTED_INTERFACE, "Virtual interface ports are unsupported"
    elif port_type.isError:
        if _has_integral_dimension(port):
            status, reason = PortTypeStatus.UNKNOWN, "Packed integral width could not be determined"
        else:
            status, reason = PortTypeStatus.UNRESOLVED_TYPE, "Type could not be resolved"
    elif not port_type.isIntegral:
        status, reason = PortTypeStatus.UNSUPPORTED_TYPE, f"Expected a packed integral type, found {port_type}"
    elif port_type.bitWidth <= 0:
        status, reason = PortTypeStatus.UNKNOWN, "Packed integral width could not be determined"
    else:
        width = port_type.bitWidth
    return PortInfo(
        port.name, _DIRECTIONS[port.direction], width, "".join(ranges), type_name,
        port_type.isSigned, index, source_line, status, reason, canonical_name, is_ansi,
    )


def _module_ports(body, manager, is_ansi):
    return [
        _port_info(port, index, manager, is_ansi)
        for index, port in enumerate(body.portList) if port.name
    ]


def _in_definition(manager, diagnostic, definition):
    location = diagnostic.location
    if not location:
        return False
    if manager.isMacroLoc(location):
        location = manager.getFullyExpandedLoc(location)
    bounds = definition.syntax.sourceRange
    return (
        location.buffer == bounds.start.buffer == bounds.end.buffer
        and bounds.start.offset <= location.offset <= bounds.end.offset
    )


def _dependencies(definition, packages):
    modules = {}
    imports = {}

    def visit(node):
        if isinstance(node, syntax.HierarchyInstantiationSyntax):
            modules[node.type.valueText] = None
        elif isinstance(node, syntax.PackageImportItemSyntax):
            imports[node.package.valueText] = None
        elif isinstance(node, syntax.ScopedNameSyntax):
            left = str(node.left).strip()
            if left in packages:
                imports[left] = None

    declaration = definition.syntax
    unit = declaration.parent
    if isinstance(unit, syntax.CompilationUnitSyntax):
        for member in unit.members:
            if member == declaration:
                break
            if isinstance(member, syntax.PackageImportDeclarationSyntax):
                member.visit(visit)
    declaration.visit(visit)
    return list(modules), list(imports)


def parse_files(rtl_files, include_paths=(), defines=()) -> ParseResult:
    manager, trees, _, result = _read_sources(rtl_files, include_paths, defines)
    if not trees:
        return result
    names = _module_definitions(_compile(trees))
    compilation = _compile(trees, names)
    definitions = _module_definitions(compilation)
    instances = {instance.name: instance for instance in compilation.getRoot().topInstances}
    diagnostics = list(compilation.getAllDiagnostics())
    if diagnostics:
        result.diagnostics.append(slang.DiagnosticEngine.reportAll(manager, diagnostics).strip())
    packages = {package.name for package in compilation.getPackages()}
    for name, definition in definitions.items():
        path = _path_at(manager, definition.location)
        module = ModuleDefinition(
            name, path, _line_at(manager, definition.location),
            is_ansi=not isinstance(definition.syntax.header.ports, syntax.NonAnsiPortListSyntax),
        )
        module.source_mtime, module.source_hash = result.file_fingerprints.get(path, (0.0, ""))
        own_diagnostics = [diag for diag in diagnostics if _in_definition(manager, diag, definition)]
        if own_diagnostics:
            module.parse_messages.append(slang.DiagnosticEngine.reportAll(manager, own_diagnostics).strip())
        try:
            module.dependencies, module.package_dependencies = _dependencies(definition, packages)
            body = instances[name].body
            module.parameters = [
                _parameter_info(param, manager) for param in body.parameters if not param.isLocalParam
            ]
            module.ports = _module_ports(body, manager, module.is_ansi)
            module.has_inout = any(
                isinstance(port, ast.InterfacePortSymbol)
                or getattr(port, "direction", None) == ast.ArgumentDirection.InOut
                for port in body.portList
            )
            module.has_unknown_types = any(not port.type_ok for port in module.ports)
            if module.has_unknown_types or any(diag.isError() for diag in own_diagnostics):
                module.parse_status = ModuleParseStatus.PARTIAL
                module.parse_messages.extend(
                    f"{port.port_name}: {port.type_reason}" for port in module.ports if not port.type_ok
                )
            elif own_diagnostics:
                module.parse_status = ModuleParseStatus.WARN
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError) as error:
            module.parse_status = ModuleParseStatus.ERROR
            module.parse_messages.append(f"{name}: {error}")
        result.modules[name] = module
    return result


def _safe_override(value, is_type, options):
    declaration = "parameter type P = " if is_type else "parameter P = "
    # Parse the value in isolation to check that it consists of one expression or type.
    tree = syntax.SyntaxTree.fromText(
        f"module rtl_studio_override #({declaration}{value}\n) (); endmodule",
        slang.SourceManager(), options=options,
    )
    root = tree.root
    if not isinstance(root, syntax.ModuleDeclarationSyntax) or any(diag.isError() for diag in tree.diagnostics):
        raise ValueError(f"Invalid parameter override {value!r}")
    declarations = root.header.parameters.declarations
    if len(declarations) != 1 or len(declarations[0].declarators) != 1 or len(root.members) != 0:
        raise ValueError(f"Invalid parameter override {value!r}")
    _, value_node = _param_initializer(declarations[0].declarators[0])
    return _expanded(value_node).strip()


def _rewrite_defaults(tree, replacements):
    # Replace defaults in an expanded, in-memory copy of the compilation unit.
    # This keeps expressions in module scope, where sibling parameters resolve.
    printer = (syntax.SyntaxPrinter().setExpandMacros(True).setExpandIncludes(True)
               .setIncludeDirectives(False))

    def emit(node):
        replacement = None
        original = None
        if isinstance(node, (syntax.DeclaratorSyntax, syntax.TypeAssignmentSyntax)):
            replacement = replacements.get(node.name.location)
            if replacement is not None:
                original, _ = _param_initializer(node)
        for child in node:
            if isinstance(child, parsing.Token):
                printer.print(child)
            elif isinstance(child, syntax.SyntaxNode) and child != original:
                emit(child)
        if replacement is not None:
            printer.append(f" = {replacement} ")

    emit(tree.root)
    return printer.str()


def elaborate_instance(module_name, parameter_overrides, rtl_files, include_paths=(), defines=()):
    manager, trees, options, result = _read_sources(rtl_files, include_paths, defines)
    if not trees:
        return InstanceStatus.ERROR, "\n".join(result.diagnostics) or "No RTL sources", []
    compilation = _compile(trees, [module_name])
    if module_name not in _module_definitions(compilation):
        return InstanceStatus.ERROR, f"Unknown module {module_name!r}", []
    fallback = []
    try:
        body = next(instance.body for instance in compilation.getRoot().topInstances if instance.name == module_name)
        definition = body.definition
        is_ansi = not isinstance(definition.syntax.header.ports, syntax.NonAnsiPortListSyntax)
        fallback = _module_ports(body, manager, is_ansi)
        if parameter_overrides:
            parameters = {param.name: param for param in body.parameters if not param.isLocalParam}
            replacements = {}
            for name, value in parameter_overrides.items():
                if name not in parameters:
                    raise ValueError(f"Unknown overridable parameter {name!r} in {module_name}")
                parameter = parameters[name]
                replacements[parameter.syntax.name.location] = _safe_override(
                    value, isinstance(parameter, ast.TypeParameterSymbol), options,
                )
            definition_tree = next(tree for tree in trees if any(
                node == definition.syntax for node in (
                    tree.root.members if isinstance(tree.root, syntax.CompilationUnitSyntax) else (tree.root,)
                )
            ))
            overridden = syntax.SyntaxTree.fromText(
                _rewrite_defaults(definition_tree, replacements), manager, name=f"{module_name} overrides",
            )
            compilation = _compile([overridden if tree is definition_tree else tree for tree in trees], [module_name])
            body = next(instance.body for instance in compilation.getRoot().topInstances if instance.name == module_name)
            definition = body.definition
        errors = [
            diag for diag in compilation.getAllDiagnostics()
            if diag.isError() and _in_definition(manager, diag, definition)
        ]
        ports = _module_ports(body, manager, is_ansi)
        invalid = [port.port_name for port in ports if port.type_status in (
            PortTypeStatus.UNKNOWN, PortTypeStatus.UNRESOLVED_TYPE,
        )]
        if errors:
            return InstanceStatus.ERROR, slang.DiagnosticEngine.reportAll(manager, errors).strip(), fallback
        if invalid:
            return InstanceStatus.ERROR, f"Could not resolve ports: {', '.join(invalid)}", fallback
        original_lines = {port.port_name: port.source_line for port in fallback}
        for port in ports:
            port.source_line = original_lines.get(port.port_name, port.source_line)
        return InstanceStatus.OK, "", ports
    except (AttributeError, KeyError, RuntimeError, StopIteration, TypeError, ValueError) as error:
        return InstanceStatus.ERROR, str(error) or f"Could not elaborate {module_name}", fallback
