"""Build an editable wrapper project from the direct bindings in existing RTL."""

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from json import dumps
from pathlib import Path

import pyslang as slang
from pyslang import ast, syntax

from rtl_studio.core.models import PortDirection, ProjectSettings, WidthMapping, make_inst_ref, make_top_ref
from rtl_studio.core.naming import is_scope_name_available
from rtl_studio.core.project import Project

from .hierarchy import _hierarchy_node, _override_arguments
from .slang_parser import (
    _compile,
    _diagnostic_issues,
    _expanded,
    _line_at,
    _module_definitions,
    _module_ports,
    _parameter_metadata,
    _path_at,
    _port_range_expressions,
    _read_sources,
    parse_files,
)


@dataclass
class UnmappedExpression:
    location: str
    expression: str
    reason: str
    source_line: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ReverseImportReport:
    top_module: str
    imported_top_ports: int = 0
    imported_instances: int = 0
    imported_connections: int = 0
    imported_tie_offs: int = 0
    unmapped_expressions: list[UnmappedExpression] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)
    lossless: bool = True
    parameters: list[dict] = field(default_factory=list)
    port_ranges: dict[str, dict] = field(default_factory=dict)
    hierarchy: dict = field(default_factory=dict)
    imported_concats: int = 0

    def to_dict(self) -> dict:
        return asdict(self)

    def summary(self) -> str:
        return (
            f"Imported {self.top_module}: {self.imported_top_ports} top ports, "
            f"{self.imported_instances} instances, {self.imported_connections} connections, "
            f"{self.imported_tie_offs} tie-offs, {len(self.unmapped_expressions)} unmapped "
            f"expressions, {len(self.warnings)} warnings"
        )


@dataclass(frozen=True)
class _Binding:
    location: str
    text: str
    line: int
    path: str


@dataclass(frozen=True)
class _Mapping:
    signal: ast.ValueSymbol
    mode: WidthMapping = WidthMapping.FULL
    msb: int | None = None
    lsb: int | None = None
    custom_pad: str = ""
    invert: bool = False


@dataclass(frozen=True)
class _Concat:
    signals: tuple[ast.ValueSymbol, ...]


def _unwrap(expression):
    while isinstance(expression, ast.ConversionExpression) and expression.isImplicit:
        expression = expression.operand
    return expression


def _signal(expression):
    if isinstance(expression, ast.NamedValueExpression) and isinstance(
        expression.symbol, (ast.NetSymbol, ast.VariableSymbol)
    ):
        return expression.symbol
    return None


def _constant_int(expression, scope):
    value = expression.eval(ast.EvalContext(scope)).value
    if isinstance(value, slang.SVInt) and not value.hasUnknown:
        return int(value)
    return None


def _bit_offset(expression, index):
    if index is None or not expression.type.isSimpleBitVector:
        return None
    bounds = expression.type.fixedRange
    return bounds.translateIndex(index) if bounds.lower <= index <= bounds.upper else None


def _width_mapping(expression, width, scope):
    if expression is None or expression.bad or expression.type.bitWidth != width:
        return None
    signal = _signal(expression)
    if signal is not None:
        return _Mapping(signal)

    if isinstance(expression, (ast.ElementSelectExpression, ast.RangeSelectExpression)):
        signal = _signal(expression.value)
        if signal is None:
            return None
        if isinstance(expression, ast.ElementSelectExpression):
            index = _bit_offset(expression.value, _constant_int(expression.selector, scope))
            if index is not None and width == 1:
                return _Mapping(signal, WidthMapping.BIT_SELECT, lsb=index)
        elif expression.selectionKind == ast.RangeSelectionKind.Simple:
            msb = _bit_offset(expression.value, _constant_int(expression.left, scope))
            lsb = _bit_offset(expression.value, _constant_int(expression.right, scope))
            if msb is not None and lsb is not None and msb - lsb + 1 == width:
                if lsb == 0 and width < signal.type.bitWidth:
                    return _Mapping(signal, WidthMapping.TRUNCATE)
                return _Mapping(signal, WidthMapping.PART_SELECT, msb=msb, lsb=lsb)

    if isinstance(expression, ast.ConcatenationExpression) and len(expression.operands) == 2:
        pad, value = (_unwrap(operand) for operand in expression.operands)
        signal = _signal(value)
        if signal is None:
            return None
        if isinstance(pad, ast.ReplicationExpression) and len(pad.concat.operands) == 1:
            bit = pad.concat.operands[0]
            if isinstance(bit, ast.IntegerLiteral) and bit.type.bitWidth == 1 and _constant_int(bit, scope) == 0:
                return _Mapping(signal, WidthMapping.EXTEND_ZERO)
            if (
                isinstance(bit, ast.ElementSelectExpression)
                and _signal(bit.value) == signal
                and _bit_offset(bit.value, _constant_int(bit.selector, scope)) == signal.type.bitWidth - 1
            ):
                return _Mapping(signal, WidthMapping.EXTEND_SIGN)
        if isinstance(pad, ast.IntegerLiteral) and pad.syntax is not None:
            literal = re.sub(r"[\s_]", "", _expanded(pad.syntax))
            if re.fullmatch(r"\d+'[bB][01xzXZ?]+", literal):
                bits = "".join(str(pad.value[index]) for index in reversed(range(pad.value.bitWidth)))
                return _Mapping(signal, WidthMapping.EXTEND_CUSTOM, custom_pad=bits)
    return None


def _connection_expression(expression, width, scope):
    if expression is None:
        return None
    invert = False
    while isinstance(expression, ast.UnaryExpression) and expression.op == ast.UnaryOperator.BitwiseNot:
        invert = not invert
        expression = _unwrap(expression.operand)
    mapping = _width_mapping(expression, width, scope)
    if mapping is not None:
        return replace(mapping, invert=invert)
    if not invert and isinstance(expression, ast.ConcatenationExpression) and expression.type.bitWidth == width:
        signals = tuple(_signal(_unwrap(operand)) for operand in expression.operands)
        if signals and all(signal is not None for signal in signals):
            return _Concat(signals)
    return None


def _parameter_overrides(instance):
    assignments = instance.syntax.parent.parameters
    if assignments is None:
        return {}
    parameters = {param.name: param for param in instance.body.parameters if not param.isLocalParam}
    ordered = iter(parameters)
    overrides = {}
    for assignment in assignments.parameters:
        if not isinstance(assignment, (syntax.NamedParamAssignmentSyntax, syntax.OrderedParamAssignmentSyntax)):
            continue
        if isinstance(assignment, syntax.NamedParamAssignmentSyntax):
            name = assignment.name.valueText
        else:
            name = next(ordered, "")
        param = parameters.get(name)
        if param is None or not param.isOverridden or assignment.expr is None:
            continue
        value = _expanded(assignment.expr).strip()
        # Wrapper-local constants are absent when the IP is elaborated by itself.
        if isinstance(param, ast.ParameterSymbol) and param.initializer is not None:
            references = []
            param.initializer.visit(
                lambda node: references.append(node)
                if isinstance(node, (ast.ValueExpressionBase, ast.CallExpression)) else None
            )
            if references:
                constant = param.value.value
                if isinstance(constant, (slang.SVInt, int, float)):
                    value = str(param.value)
                elif isinstance(constant, str):
                    value = dumps(constant, ensure_ascii=False)
        elif isinstance(param, ast.TypeParameterSymbol) and param.typeAlias.canonicalType.isSimpleBitVector:
            target = param.targetType.type
            if target.isAlias and target.lexicalPath.startswith(f"{instance.parentScope.containingInstance.name}."):
                value = str(target.canonicalType)
        overrides[name] = value
    return overrides


class _WrapperBindings:
    def __init__(self, project, report, manager, scope):
        self.project = project
        self.engine = project.connection_engine
        self.report = report
        self.manager = manager
        self.scope = scope
        self.drivers = defaultdict(list)
        self.inouts = defaultdict(list)
        self.readers = []
        self.top_outputs = {}
        self.assignments = {}

    def binding(self, location, node, fallback=None):
        if node is None:
            return _Binding(location, "", _line_at(self.manager, fallback), _path_at(self.manager, fallback))
        printer = syntax.SyntaxPrinter(self.manager).setIncludeDirectives(False)
        raw = printer.print(node).str().strip() or _expanded(node).strip()
        start = self.manager.getFullyExpandedLoc(node.sourceRange.start)
        source = start or fallback
        return _Binding(location, raw, _line_at(self.manager, source), _path_at(self.manager, source))

    def unmapped(self, binding, reason, code="unsupported_expression"):
        self.report.unmapped_expressions.append(
            UnmappedExpression(binding.location, binding.text, reason, binding.line)
        )
        self.loss(binding, reason, code)

    def loss(self, binding, reason, code):
        issue = {"code": code, "severity": "warning", "message": reason, "expression": binding.text}
        if binding.path and binding.line:
            issue.update(path=binding.path, line=binding.line)
        self.report.issues.append(issue)
        self.report.lossless = False

    def add_port(self, port, symbol):
        binding = self.binding(port.port_name, symbol.syntax, symbol.location)
        if not is_scope_name_available(self.project, port.port_name):
            self.unmapped(binding, "The project cannot represent this port name")
            return
        self.project.add_top_port(
            port.port_name, port.direction, width=port.width, range=port.range,
            data_type=port.data_type, signed=port.signed, order=port.declaration_order,
        )
        signal = getattr(symbol, "internalSymbol", None)
        if not port.type_ok or signal is None:
            self.unmapped(binding, port.type_reason or "The port has no single internal signal")
            return
        ref = make_top_ref(port.port_name)
        if port.direction == PortDirection.INPUT:
            self.drivers[signal].append(ref)
        elif port.direction == PortDirection.INOUT:
            self.inouts[signal].append((ref, binding))
        else:
            self.top_outputs[ref] = (signal, binding)

    def add_connection(self, instance, connection: ast.PortConnection):
        ref = make_inst_ref(instance.name, connection.port.name)
        expression = connection.expression
        if isinstance(connection.port, ast.InterfacePortSymbol):
            self.unmapped(
                self.binding(ref, instance.syntax, instance.location),
                "Interface bindings are unsupported",
            )
            return
        if isinstance(expression, ast.AssignmentExpression):
            expression = expression.left
        original = expression
        expression = _unwrap(expression)
        if expression is None or isinstance(expression, ast.EmptyArgumentExpression):
            return
        binding = self.binding(ref, expression.syntax or original.syntax, instance.location)
        port = self.project.get_endpoint(ref)
        if port is None or not port.type_ok:
            self.unmapped(binding, (port.type_reason if port else "") or "The IP port type could not be resolved")
        elif port.direction == PortDirection.INPUT:
            if isinstance(expression, (ast.IntegerLiteral, ast.UnbasedUnsizedIntegerLiteral)):
                self.engine.set_tie_off(ref, _expanded(expression.syntax).strip())
            else:
                mapping = _connection_expression(expression, port.width, self.scope)
                if mapping is None:
                    self.unmapped(binding, "Expected a signal, concatenation, supported width mapping, or integer literal")
                else:
                    self.readers.append((ref, mapping, binding))
        else:
            signal = _signal(expression)
            if signal is None or signal.type.bitWidth != port.width:
                self.unmapped(binding, "Expected a whole signal matching the port width")
            elif port.direction == PortDirection.INOUT:
                self.inouts[signal].append((ref, binding))
            else:
                self.drivers[signal].append(ref)

    def add_explicit_nc(self, instance):
        for node in instance.syntax.connections:
            if not isinstance(node, syntax.NamedPortConnectionSyntax):
                continue
            if not node.closeParen or node.expr is not None:
                continue
            endpoint = self.project.get_endpoint(make_inst_ref(instance.name, node.name.valueText))
            if endpoint is None or endpoint.direction != PortDirection.OUTPUT:
                continue
            end = self.manager.getFullyOriginalLoc(node.sourceRange.end)
            tail = self.manager.getSourceText(end.buffer)[end.offset:]
            if re.match(r"[ \t]*/\*\s*NC\s*\*/", tail):
                self.project.add_waiver("FLOATING_OUTPUT", instance.name, endpoint.port_name, "Intentional NC")

    def add_assignment(self, signal, expression, binding, *, timed=False):
        if signal is None:
            self.unmapped(binding, "Expected a whole signal on the assignment left-hand side")
            return
        mapping = None if timed else _connection_expression(_unwrap(expression), signal.type.bitWidth, self.scope)
        self.assignments[signal] = binding
        self.drivers[signal].append(mapping)
        if mapping is None:
            self.unmapped(binding, "Expected an untimed signal assignment with a supported width mapping")

    def add_assign_symbol(self, symbol):
        assignment = symbol.assignment
        if not isinstance(assignment, ast.AssignmentExpression):
            self.unmapped(self.binding("assign", symbol.syntax, symbol.location), "Invalid continuous assignment")
            return
        signal = _signal(assignment.left)
        location = f"assign {signal.name}" if signal is not None else "assign"
        self.add_assignment(
            signal, assignment.right,
            self.binding(location, assignment.syntax, symbol.location),
            timed=symbol.delay is not None or any(strength is not None for strength in symbol.driveStrength),
        )

    def connect(self):
        for ref, (signal, binding) in self.top_outputs.items():
            if signal in self.drivers or signal in self.inouts:
                self.readers.append((ref, _Mapping(signal), self.assignments.get(signal, binding)))

        for ref, mapping, binding in self.readers:
            self.connect_reader(ref, mapping, binding)
        for signal, members in self.inouts.items():
            if signal in self.drivers:
                for _, binding in members:
                    self.unmapped(binding, "The signal mixes bidirectional and directional drivers")
                continue
            first, _ = members[0]
            for ref, binding in members[1:]:
                self.connect_endpoints(first, ref, _Mapping(signal), signal, binding)

    def resolve_reader(self, mapping, binding):
        if isinstance(mapping, _Concat):
            return self.resolve_concat(mapping, binding)
        signal = mapping.signal
        seen = set()
        while signal not in seen:
            seen.add(signal)
            drivers = self.drivers.get(signal, ())
            if signal in self.inouts or len(drivers) != 1:
                break
            driver = drivers[0]
            if isinstance(driver, str):
                return driver, mapping, signal
            if driver is None:
                if self.assignments[signal] != binding:
                    self.unmapped(binding, f"{signal.name!r} is driven by an unsupported assignment")
                return
            if isinstance(driver, _Concat):
                if mapping.mode != WidthMapping.FULL or mapping.invert:
                    self.unmapped(binding, "A concatenation also has a width mapping or inversion")
                    return
                return self.resolve_concat(driver, binding, seen)
            if driver.mode != WidthMapping.FULL and mapping.mode != WidthMapping.FULL:
                self.unmapped(binding, "The signal passes through multiple width mappings")
                return
            if driver.invert and mapping.mode in (WidthMapping.EXTEND_ZERO, WidthMapping.EXTEND_CUSTOM):
                self.unmapped(binding, "The signal is inverted before constant extension")
                return
            mode = driver if driver.mode != WidthMapping.FULL else mapping
            mapping = replace(mode, invert=driver.invert != mapping.invert)
            signal = driver.signal
        self.unmapped(binding, f"Could not resolve a single directional driver for {signal.name!r}")

    def resolve_concat(self, concat, binding, seen=()):
        sources = []
        for signal in concat.signals:
            # Resolve plain aliases, but concatenation sources must each be complete endpoints.
            alias = signal
            source = None
            visited = set(seen)
            while alias not in visited:
                visited.add(alias)
                drivers = self.drivers.get(alias, ())
                if alias in self.inouts or len(drivers) != 1:
                    break
                driver = drivers[0]
                if isinstance(driver, str):
                    source = driver
                    break
                if not isinstance(driver, _Mapping) or driver.invert or driver.mode != WidthMapping.FULL:
                    break
                alias = driver.signal
            if source is None:
                self.unmapped(binding, f"Expected a whole driven signal in concatenation: {signal.name!r}")
                return None
            sources.append(source)
        return sources

    def connect_reader(self, ref, mapping, binding):
        resolved = self.resolve_reader(mapping, binding)
        if isinstance(resolved, list):
            validation = self.engine.validate_concat(ref, resolved)
            if validation.ok:
                self.engine.set_concat(ref, resolved)
            else:
                self.unmapped(binding, validation.message)
        elif resolved is not None:
            source, mapping, signal = resolved
            self.connect_endpoints(source, ref, mapping, signal, binding)

    def connect_endpoints(self, source, target, mapping, signal, binding):
        args = (source, target, mapping.mode, mapping.msb, mapping.lsb, mapping.custom_pad)
        result = self.engine.validate(*args, invert=mapping.invert)
        if not result.ok:
            self.unmapped(binding, result.message)
            return
        connection = self.engine.connect(*args, invert=mapping.invert)
        net = self.project.nets[connection.net_id]
        refs = [net.driver, *net.sinks, *net.inout_members]
        if net.net_name != signal.name and is_scope_name_available(
            self.project, signal.name, ignore_net_id=net.net_id,
            allow_top_port=signal.name if make_top_ref(signal.name) in refs else None,
        ):
            self.engine.rename_net(net.net_id, signal.name)


def _source_chain(manager, location):
    """Return the definition's file and the files that included it."""
    while location:
        location = manager.getFullyExpandedLoc(location)
        yield _path_at(manager, location)
        location = manager.getIncludedFrom(location.buffer)


def reverse_import_top(
    rtl_files: Sequence[str | Path], top_module: str, *,
    include_paths: Sequence[str | Path] = (), defines: Sequence[str] = (), project_name: str = "",
    overrides: Mapping[str, str] | None = None,
) -> tuple[Project, ReverseImportReport]:
    """Read a wrapper's direct IP instances, ports, and representable wiring."""
    files = list(dict.fromkeys(str(Path(path).resolve()) for path in rtl_files))
    includes = [str(Path(path).resolve()) for path in include_paths]
    manager, trees, options, read_result = _read_sources(files, includes, defines)
    compilation = _compile(trees, [top_module])
    definitions = _module_definitions(compilation)
    if top_module not in definitions:
        details = "\n".join(read_result.diagnostics)
        raise ValueError(f"Top module {top_module!r} was not found" + (f"\n{details}" if details else ""))
    top = next(instance for instance in compilation.getRoot().topInstances if instance.name == top_module)
    if overrides:
        arguments = _override_arguments(top, overrides, options)
        compilation = _compile(trees, [top_module], arguments)
        top = next(instance for instance in compilation.getRoot().topInstances if instance.name == top_module)
        definitions = _module_definitions(compilation)
    definition = definitions[top_module]
    wrapper_file, *including_files = _source_chain(manager, definition.location)
    related_files = {wrapper_file, *including_files}
    for item in [*compilation.getDefinitions(), *compilation.getPackages()]:
        if item != definition:
            related_files.difference_update(_source_chain(manager, item.location))
    files = [path for path in files if path not in related_files]

    is_ansi = not isinstance(definition.syntax.header.ports, syntax.NonAnsiPortListSyntax)
    settings = ProjectSettings(
        rtl_files=files, include_paths=includes, defines=list(defines), top_module_name=top_module,
        wrapper_language="sv" if Path(wrapper_file).suffix.lower() == ".sv" else "verilog", ansi_style=is_ansi,
    )
    project = Project(project_name or top_module, settings=settings)
    parsed = parse_files(files, includes, defines)
    project.modules = {name: module for name, module in parsed.modules.items() if name != top_module}
    project.source_fingerprints = parsed.file_fingerprints
    diagnostics = [diag for diag in compilation.getAllDiagnostics() if diag.isError()]
    report = ReverseImportReport(top_module, warnings=list(read_result.diagnostics))
    report.issues.extend(
        {"code": "unreadable_source", "severity": "error", "message": message}
        for message in read_result.diagnostics
    )
    report.issues.extend(_diagnostic_issues(manager, diagnostics))
    report.lossless = not report.issues
    report.parameters = _parameter_metadata(top.body, manager)
    report.hierarchy = _hierarchy_node(top, manager, "", 32, set()).to_dict()
    if diagnostics:
        report.warnings.append(slang.DiagnosticEngine.reportAll(manager, diagnostics).strip())
    bindings = _WrapperBindings(project, report, manager, top)
    unsupported_members = (
        ast.InstanceArraySymbol, ast.UninstantiatedDefSymbol, ast.PrimitiveInstanceSymbol,
        ast.GenerateBlockSymbol, ast.GenerateBlockArraySymbol,
    )
    with project.transaction("Import RTL wrapper"):
        if definition.syntax.header.parameters is not None or any(
            parameter["overridable"] for parameter in report.parameters
        ):
            parameter_list = definition.syntax.header.parameters
            bindings.loss(
                bindings.binding(top_module, parameter_list, definition.location),
                "The wrapper's public parameter declarations require the original RTL",
                "top_parameters",
            )
        if wrapper_file in files:
            bindings.loss(
                bindings.binding(top_module, None, definition.location),
                "A source containing the original wrapper also provides imported dependencies",
                "shared_wrapper_source",
            )
        for port in _module_ports(top.body, manager, is_ansi):
            symbol = top.body.portList[port.declaration_order]
            expression = _port_range_expressions(symbol)
            report.port_ranges[port.port_name] = {
                "expression": expression, "range": port.range, "width": port.width,
                "path": _path_at(manager, symbol.location), "line": port.source_line,
            }
            bindings.add_port(port, symbol)
            normalized = f"[{port.width - 1}:0]" if port.width and port.width > 1 else ""
            if port.type_ok and port.range and port.range != normalized:
                bindings.loss(
                    bindings.binding(port.port_name, symbol.syntax, symbol.location),
                    "The wrapper's original port range requires preservation",
                    "original_port_range",
                )
        for symbol in top.body:
            if isinstance(symbol, ast.InstanceSymbol):
                if (
                    symbol.definition.name not in project.modules
                    or not is_scope_name_available(project, symbol.name)
                ):
                    bindings.unmapped(
                        bindings.binding(symbol.name, symbol.syntax, symbol.location),
                        "Expected a module and instance name supported by the project",
                    )
                    continue
                project.add_instance(symbol.definition.name, symbol.name, _parameter_overrides(symbol))
                bindings.add_explicit_nc(symbol)
                for connection in symbol.portConnections:
                    bindings.add_connection(symbol, connection)
            elif isinstance(symbol, ast.ContinuousAssignSymbol):
                bindings.add_assign_symbol(symbol)
            elif isinstance(symbol, ast.NetSymbol) and symbol.initializer is not None:
                bindings.add_assignment(
                    symbol, symbol.initializer,
                    bindings.binding(f"assign {symbol.name}", symbol.syntax, symbol.location),
                    timed=symbol.delay is not None,
                )
            elif isinstance(symbol, ast.VariableSymbol) and symbol.initializer is not None:
                bindings.unmapped(
                    bindings.binding(symbol.name, symbol.syntax, symbol.location),
                    "A variable initializer requires manual implementation",
                )
            elif isinstance(symbol, ast.ProceduralBlockSymbol):
                keyword = symbol.syntax.getFirstToken().valueText
                bindings.unmapped(
                    bindings.binding(keyword, symbol.syntax, symbol.location),
                    "Procedural glue logic requires manual implementation",
                    "procedural_block",
                )
            elif isinstance(symbol, unsupported_members):
                code = "unsupported_generate" if isinstance(
                    symbol, (ast.GenerateBlockSymbol, ast.GenerateBlockArraySymbol, ast.InstanceArraySymbol),
                ) else "blackbox" if isinstance(symbol, ast.UninstantiatedDefSymbol) else "unsupported_member"
                bindings.unmapped(
                    bindings.binding(symbol.name or symbol.kind.name, symbol.syntax, symbol.location),
                    "Unsupported wrapper member", code,
                )
        bindings.connect()

    project.refresh_connection_states()
    project._undo_stack.clear()
    project.dirty = False
    report.imported_top_ports = len(project.top_ports)
    report.imported_instances = len(project.instances)
    report.imported_connections = len(project.connections)
    report.imported_tie_offs = len(project.tie_offs)
    report.imported_concats = len(project.concats)
    return project, report
