"""Plan atomic, source-range edits to a handwritten Verilog wrapper."""

import re
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import unified_diff
from typing import Literal

import pyslang as slang
from pyslang import parsing, syntax

from rtl_studio.core.models import NetType, PortDirection, make_inst_ref
from rtl_studio.core.naming import is_valid_identifier
from rtl_studio.core.project import Project

from .wrapper_gen import _normalize_language, _range, _WrapperLayout, has_intentional_float_waiver


@dataclass
class PatchEdit:
    kind: Literal["rebind_port", "set_tie_off", "set_nc", "update_param", "add_wire", "add_top_port"]
    instance: str = ""
    port: str = ""
    expr: str = ""
    param_name: str = ""
    param_value: str = ""
    wire_name: str = ""
    wire_width: int = 1
    wire_type: str = "logic"
    direction: str = ""


@dataclass
class PatchHunk:
    start_line: int
    end_line: int
    before: str
    after: str
    description: str


@dataclass
class SurgicalPatchResult:
    ok: bool
    patched_text: str
    unified_diff: str
    hunks: list[PatchHunk]
    unpatchable_reasons: list[str]
    preserved_comment_count: int


@dataclass(frozen=True)
class _Change:
    start: int
    end: int
    text: bytes
    description: str


_COMMENTS = {parsing.TriviaKind.LineComment, parsing.TriviaKind.BlockComment}
_NEWLINE = re.compile(rb"\r\n|\n|\r")
_NC_MARKER = re.compile(rb"[ \t]*/\*\s*NC\s*\*/")
_CONDITIONAL_START = {"`ifdef", "`ifndef"}
_PORT_EDITS = {"rebind_port", "set_tie_off", "set_nc"}


class _Unpatchable(ValueError):
    pass


class _Source:
    def __init__(self, text, settings):
        self.data = text.encode("utf-8")
        self.line_ends = [match.end() for match in _NEWLINE.finditer(self.data)]
        self.newline = next((match[0] for match in _NEWLINE.finditer(self.data)), b"\n")
        self.manager = slang.SourceManager()
        self.options = slang.Bag()
        if settings is not None:
            options = parsing.PreprocessorOptions()
            options.predefines = [define.removeprefix("-D") for define in settings.defines]
            options.additionalIncludePaths = settings.include_paths
            self.options = slang.Bag([options])
        self.tree = syntax.SyntaxTree.fromText(text, self.manager, options=self.options)
        self.buffer = self.manager.getAllBuffers()[0]

        # Lex the unpreprocessed text for original trivia, including inactive branches.
        allocator = slang.BumpAllocator()
        diagnostics = slang.Diagnostics()
        buffer = self.manager.assignText(text)
        lexer = parsing.Lexer(buffer, allocator, diagnostics, self.manager)
        self.comments = []
        self.directives = []
        while True:
            token = lexer.lex()
            offset = token.location.offset
            for trivia in reversed(token.trivia):
                start = offset - len(trivia.getRawText().encode("utf-8"))
                if trivia.kind in _COMMENTS:
                    self.comments.append((start, offset))
                offset = start
            if token.kind == parsing.TokenKind.Directive:
                self.directives.append((token.location.offset, token.rawText))
            if token.kind == parsing.TokenKind.EndOfFile:
                break
        self.comments.sort()
        self.comment_starts = [start for start, _ in self.comments]
        self.directive_starts = [offset for offset, _ in self.directives]

    def bounds(self, item):
        if isinstance(item, parsing.Token):
            if item.isMissing or not item.rawText:
                raise _Unpatchable("Required source token is missing")
            span = item.range
        else:
            span = item.sourceRange
        for location in (span.start, span.end):
            if self.manager.isMacroLoc(location):
                raise _Unpatchable("Target is part of a macro expansion")
            if not location or location.buffer != self.buffer or not self.manager.isFileLoc(location):
                raise _Unpatchable("Target has no range in the supplied source")
        start, end = span.start.offset, span.end.offset
        if not 0 <= start <= end <= len(self.data):
            raise _Unpatchable("Target has an invalid source range")
        return start, end

    def guard(self, start, end):
        index = bisect_right(self.directive_starts, start - 1)
        if index < len(self.directives) and self.directive_starts[index] < end:
            raise _Unpatchable("Target crosses a preprocessor directive or macro invocation")

    def line(self, offset):
        return bisect_right(self.line_ends, offset) + 1

    def line_start(self, offset):
        line = self.line(offset)
        return self.line_ends[line - 2] if line > 1 else 0

    def indent(self, offset):
        return re.match(rb"[ \t]*", self.data[self.line_start(offset):offset])[0]

    def expression_change(self, binding, replacement, description):
        left = self.bounds(binding.openParen)[1]
        right = self.bounds(binding.closeParen)[0]
        self.guard(self.bounds(binding.name)[1], right)
        if binding.expr is None:
            return _Change(left, left, replacement, description)
        start, end = self.bounds(binding.expr)
        if not left <= start < end <= right:
            raise _Unpatchable("Expression is outside its named binding")
        if self.data[start:end] == replacement:
            return _Change(start, end, replacement, description)
        index = bisect_right(self.comment_starts, start - 1)
        if index < len(self.comments) and self.comment_starts[index] < end:
            # Replace tokens while retaining the original gaps and comment bytes.
            token_ranges = []

            def collect(token):
                if isinstance(token, parsing.Token) and token.rawText:
                    token_ranges.append(self.bounds(token))

            binding.expr.visit(collect)
            gaps = [self.data[a_end:b_start] for (_, a_end), (b_start, _) in zip(token_ranges, token_ranges[1:])]
            replacement += b"".join(gaps)
        return _Change(start, end, replacement, description)

    def append_list(self, node, items, additions, description):
        left = self.bounds(node.openParen)[1]
        right = self.bounds(node.closeParen)[0]
        self.guard(left, right)
        last_end = self.bounds(items[-1])[1] if items else left
        close_line = self.line_start(right)
        if close_line >= last_end and not self.data[close_line:right].strip():
            close_indent = self.data[close_line:right]
            indent = self.indent(self.bounds(items[-1])[0]) if items else close_indent + b"    "
            if not indent.startswith(close_indent) or indent == close_indent:
                indent = close_indent + b"    "
            block = (b"," + self.newline).join(indent + item for item in additions) + self.newline
            changes = [_Change(close_line, close_line, block, description)]
            if items:
                changes.insert(0, _Change(last_end, last_end, b",", description))
            return changes
        if items and self.data[last_end:right].strip():
            # Keep a trailing comment next to the original final entry.
            return [_Change(last_end, last_end, b",", description),
                    _Change(right, right, b" " + b", ".join(additions), description)]
        prefix = b", " if items else b""
        return [_Change(last_end, last_end, prefix + b", ".join(additions), description)]

    def body_insertion(self, module, statements, declarations):
        anchor = module.endmodule
        if statements:
            member = statements[0]
            while member.parent != module:
                member = member.parent
            anchor = member.getFirstToken()
        offset, _ = self.bounds(anchor)
        header_end = self.bounds(module.header.semi)[1]
        indent = self.indent(offset)
        if not statements:
            indent += b"    "

        # Put the declarations in the module scope even if its first instance
        # is in a conditional branch. Ignore directives in macro definitions.
        conditionals = []
        macro_end = 0
        for position, directive in self.directives:
            if position >= offset:
                break
            if position < header_end or position < macro_end:
                continue
            if directive == "`define":
                for newline in _NEWLINE.finditer(self.data, position):
                    macro_end = newline.end()
                    if self.data[newline.start() - 1:newline.start()] != b"\\":
                        break
            elif directive in _CONDITIONAL_START:
                conditionals.append(position)
            elif directive == "`endif" and conditionals:
                conditionals.pop()
        if conditionals:
            offset = conditionals[0]

        # Insert above contiguous standalone comments attached to the instance.
        for start, end in reversed(self.comments[:bisect_right(self.comment_starts, offset - 1)]):
            gap = self.data[end:offset]
            if start < header_end or end > offset or gap.strip() or len(_NEWLINE.findall(gap)) > 1:
                break
            if self.data[self.line_start(start):start].strip():
                break
            offset = start
        line_start = self.line_start(offset)
        description = "Insert declarations before the first instance" if statements else "Insert module declarations"
        if line_start >= header_end and not self.data[line_start:offset].strip():
            block = b"".join(indent + declaration + self.newline for declaration in declarations)
            return _Change(line_start, line_start, block, description)
        return _Change(offset, offset, b" ".join(declarations) + b" ", description)


def _syntax_errors(tree):
    return Counter(str(diag.code) for diag in tree.diagnostics if diag.isError())


def _value(text, *, parameter=False):
    value = text.strip()
    if not value:
        return b""
    prefix = "module m; c #(.P(" if parameter else "module m; c u (.p("
    suffix = ")) u (); endmodule" if parameter else ")); endmodule"
    tree = syntax.SyntaxTree.fromText(prefix + value + " " + suffix, slang.SourceManager())
    if not _syntax_errors(tree):
        bindings = []
        kind = syntax.SyntaxKind.NamedParamAssignment if parameter else syntax.SyntaxKind.NamedPortConnection
        tree.root.visit(lookup_table={kind: bindings.append})
        expr = bindings[0].expr if len(bindings) == 1 else None
        if expr is not None:
            bounds = expr.sourceRange
            main_buffer = tree.sourceManager.getAllBuffers()[0]
            encoded = value.encode("utf-8")
            if (bounds.start.buffer == bounds.end.buffer == main_buffer
                    and bounds.start.offset == len(prefix)
                    and bounds.end.offset == len(prefix) + len(encoded)):
                return encoded + b" " if expr.getLastToken().rawText.startswith("\\") else encoded
    raise _Unpatchable(f"Invalid {'parameter value' if parameter else 'connection expression'}: {text!r}")


def _port_changes(source, instance, edit):
    for token in (instance.decl.name, instance.openParen, instance.closeParen):
        source.bounds(token)
    connections = [item for item in instance.connections if isinstance(item, syntax.SyntaxNode)]
    if any(isinstance(item, (syntax.OrderedPortConnectionSyntax, syntax.EmptyPortConnectionSyntax))
           for item in connections):
        raise _Unpatchable("Instance uses positional port connections")
    matches = [item for item in connections if isinstance(item, syntax.NamedPortConnectionSyntax)
               and item.name.valueText == edit.port]
    if len(matches) != 1:
        raise _Unpatchable(f"Expected a unique named port {edit.port!r} in the source")
    binding = matches[0]
    description = f"{edit.kind} {edit.instance}.{edit.port}"
    replacement = b"" if edit.kind == "set_nc" else _value(edit.expr)
    if edit.kind == "set_tie_off" and not replacement:
        raise _Unpatchable("Tie-off expression is empty")
    start, end = source.bounds(binding)
    source.guard(start, end)
    if not binding.openParen:
        annotation = b" /* NC */" if edit.kind == "set_nc" else b""
        space = b" " if binding.name.rawText.startswith("\\") else b""
        return [_Change(end, end, space + b"(" + replacement + b")" + annotation, description)]

    changes = [source.expression_change(binding, replacement, description)]
    marker = _NC_MARKER.match(source.data, end)
    if edit.kind == "set_nc" and marker is None:
        changes.append(_Change(end, end, b" /* NC */", description))
    elif edit.kind != "set_nc" and binding.expr is None and marker is not None:
        changes.append(_Change(end, marker.end(), b"", description))
    return changes


def _parameter_changes(source, statement, edits):
    source.bounds(statement.type)
    if sum(isinstance(item, syntax.HierarchicalInstanceSyntax) for item in statement.instances) != 1:
        raise _Unpatchable("Parameter overrides are shared by multiple instances in one declaration")
    params = statement.parameters
    items = [item for item in params.parameters if isinstance(item, syntax.SyntaxNode)] if params else []
    if any(not isinstance(item, syntax.NamedParamAssignmentSyntax) for item in items):
        raise _Unpatchable("Instance uses positional parameter overrides")
    changes = []
    additions = []
    for edit in edits:
        replacement = _value(edit.param_value, parameter=True)
        matches = [item for item in items if item.name.valueText == edit.param_name]
        description = f"Update {edit.instance} parameter {edit.param_name}"
        if len(matches) > 1:
            raise _Unpatchable(f"Parameter {edit.param_name!r} is ambiguous")
        if matches:
            source.guard(*source.bounds(matches[0]))
            changes.append(source.expression_change(matches[0], replacement, description))
        elif replacement:
            if not is_valid_identifier(edit.param_name):
                raise _Unpatchable(f"Invalid parameter name {edit.param_name!r}")
            additions.append(b"." + edit.param_name.encode() + b"(" + replacement + b")")
    if not additions:
        return changes
    description = f"Add named parameter overrides to {edits[0].instance}"
    if params:
        return changes + source.append_list(params, items, additions, description)
    offset = source.bounds(statement.type)[1]
    return changes + [_Change(offset, offset, b" #(" + b", ".join(additions) + b")", description)]


def _declaration(edit, name, language):
    if not is_valid_identifier(name):
        raise _Unpatchable(f"Invalid declaration name {name!r}")
    if type(edit.wire_width) is not int or edit.wire_width < 1:
        raise _Unpatchable(f"Invalid width for {name!r}")
    wire_type = edit.wire_type.split()
    if not re.fullmatch(r"[A-Za-z_][\w$]*(?: (?:signed|unsigned))?", " ".join(wire_type), re.ASCII):
        raise _Unpatchable(f"Invalid wire type for {name!r}: {edit.wire_type!r}")
    direction = edit.direction.lower() if edit.kind == "add_top_port" else ""
    if edit.kind == "add_top_port" and direction not in {"input", "output", "inout"}:
        raise _Unpatchable(f"Invalid port direction for {name!r}: {edit.direction!r}")
    if wire_type[0] == "logic" and (language == "verilog" or direction == "inout"):
        wire_type[0] = "wire"
    return " ".join(filter(None, (direction, *wire_type, _range(edit.wire_width), name))).encode("utf-8")


def _port_name(item):
    if hasattr(item, "declarator"):
        return item.declarator.name.valueText
    if hasattr(item, "name"):
        return item.name.valueText
    expr = getattr(item, "expr", None)
    if isinstance(expr, syntax.IdentifierNameSyntax):
        return expr.identifier.valueText
    return ""


def _declaration_changes(source, module, statements, wire_edits, port_edits, language):
    header = module.header
    port_list = header.ports
    items = [item for item in getattr(port_list, "ports", ()) if isinstance(item, syntax.SyntaxNode)]
    names = {_port_name(item) for item in items}
    for member in module.members:
        if isinstance(member, syntax.HierarchyInstantiationSyntax):
            names.update(item.decl.name.valueText for item in member.instances
                         if isinstance(item, syntax.HierarchicalInstanceSyntax) and item.decl is not None)
        if isinstance(member, syntax.ParameterDeclarationStatementSyntax):
            member = member.parameter
        names.update(item.name.valueText for item in getattr(member, "declarators", ())
                     if isinstance(item, syntax.DeclaratorSyntax))
    for item in getattr(header.parameters, "declarations", ()):
        names.update(part.name.valueText for part in getattr(item, "declarators", ())
                     if isinstance(part, syntax.DeclaratorSyntax))

    declarations = []
    additions = []
    for edit in [*port_edits, *wire_edits]:
        name = (edit.port or edit.wire_name) if edit.kind == "add_top_port" else edit.wire_name
        declaration = _declaration(edit, name, language)
        if name in names:
            raise _Unpatchable(f"Declaration name {name!r} already exists in the module")
        names.add(name)
        if edit.kind == "add_wire":
            declarations.append(declaration + b";")
        elif isinstance(port_list, syntax.NonAnsiPortListSyntax):
            additions.append(name.encode("utf-8"))
            declarations.append(declaration + b";")
        else:
            additions.append(declaration)

    changes = []
    if additions:
        description = "Append top-level ports"
        if port_list is None:
            offset = source.bounds(header.semi)[0]
            changes.append(_Change(offset, offset, b" (" + b", ".join(additions) + b")", description))
        elif isinstance(port_list, (syntax.AnsiPortListSyntax, syntax.NonAnsiPortListSyntax)):
            changes.extend(source.append_list(port_list, items, additions, description))
        else:
            raise _Unpatchable("Module uses a wildcard header port list")
    if declarations:
        changes.append(source.body_insertion(module, statements, declarations))
    return changes


def _index_source(tree):
    modules = []
    statements = defaultdict(list)
    instances = defaultdict(list)

    def record_statement(statement):
        owner = statement.parent
        while owner is not None and owner.kind != syntax.SyntaxKind.ModuleDeclaration:
            owner = owner.parent
        if owner is None:
            return
        statements[owner].append(statement)
        for item in statement.instances:
            if isinstance(item, syntax.HierarchicalInstanceSyntax) and item.decl is not None:
                instances[item.decl.name.valueText].append((owner, statement, item))

    tree.root.visit(lookup_table={
        syntax.SyntaxKind.ModuleDeclaration: modules.append,
        syntax.SyntaxKind.HierarchyInstantiation: record_statement,
    })
    return modules, statements, instances


def _plan(original_rtl, edits, language, settings=None):
    language = _normalize_language(language)
    source = _Source(original_rtl, settings)
    modules, statements, instances = _index_source(source.tree)
    module = None
    if settings is not None:
        matches = [item for item in modules if item.header.name.valueText == settings.top_module_name]
        if len(matches) == 1:
            module = matches[0]
    changes, reasons = [], []
    owners = set()
    parameters = defaultdict(list)
    wires, ports = [], []
    seen = set()
    for edit in edits:
        if edit.kind == "add_wire":
            wires.append(edit)
            continue
        if edit.kind == "add_top_port":
            ports.append(edit)
            continue
        label = f"{edit.kind} {edit.instance}.{edit.param_name if edit.kind == 'update_param' else edit.port}"
        try:
            if edit.kind not in _PORT_EDITS and edit.kind != "update_param":
                raise _Unpatchable("Unknown patch edit")
            key = (edit.instance, edit.kind == "update_param", edit.param_name if edit.kind == "update_param" else edit.port)
            if key in seen:
                raise _Unpatchable("Multiple edits target the same binding")
            seen.add(key)
            matches = [match for match in instances[edit.instance] if module is None or match[0] == module]
            if not matches:
                raise _Unpatchable(f"Instance {edit.instance!r} was not found in active source")
            if len(matches) != 1:
                raise _Unpatchable(f"Instance {edit.instance!r} is ambiguous in the source")
            owner, statement, instance = matches[0]
            owners.add(owner)
            if edit.kind == "update_param":
                parameters[statement].append(edit)
            else:
                changes.extend(_port_changes(source, instance, edit))
        except _Unpatchable as error:
            reasons.append(f"{label}: {error}")
    for statement, group in parameters.items():
        try:
            changes.extend(_parameter_changes(source, statement, group))
        except _Unpatchable as error:
            reasons.append(f"Update parameters on {group[0].instance}: {error}")
    if wires or ports:
        try:
            if module is None:
                referenced = {item.type.valueText for members in statements.values() for item in members}
                candidates = list(owners) if owners else [m for m in modules if m.header.name.valueText not in referenced]
                if len(candidates) != 1:
                    raise _Unpatchable("Cannot identify a unique module for new declarations")
                module = candidates[0]
            changes.extend(_declaration_changes(source, module, statements[module], wires, ports, language))
        except _Unpatchable as error:
            reasons.append(f"Add declarations: {error}")

    count = len(source.comments)
    changes = sorted((change for change in changes if source.data[change.start:change.end] != change.text),
                     key=lambda change: (change.start, change.end))
    for first, second in zip(changes, changes[1:]):
        if first.end > second.start or first.start == second.start:
            reasons.append(f"Overlapping source edits: {first.description} and {second.description}")
    if reasons or not changes:
        return SurgicalPatchResult(not reasons, original_rtl, "", [], reasons, count)

    patched = source.data
    for change in reversed(changes):
        patched = patched[:change.start] + change.text + patched[change.end:]
    patched_text = patched.decode("utf-8")
    patched_tree = syntax.SyntaxTree.fromText(patched_text, slang.SourceManager(), options=source.options)
    if errors := _syntax_errors(patched_tree) - _syntax_errors(source.tree):
        reasons = [f"Patch introduced a syntax error: {code}" for code in errors]
        return SurgicalPatchResult(False, original_rtl, "", [], reasons, count)

    hunks = [PatchHunk(
        source.line(change.start), source.line(max(change.start, change.end - 1)),
        source.data[change.start:change.end].decode("utf-8"), change.text.decode("utf-8"), change.description,
    ) for change in changes]
    lines = unified_diff(original_rtl.splitlines(keepends=True), patched_text.splitlines(keepends=True),
                         f"a/wrapper.{language if language == 'sv' else 'v'}",
                         f"b/wrapper.{language if language == 'sv' else 'v'}")
    diff = "".join(line if line.endswith(("\n", "\r")) else line + "\n\\ No newline at end of file\n" for line in lines)
    removed_comments = sum(not change.text and _NC_MARKER.fullmatch(source.data[change.start:change.end]) is not None
                           for change in changes)
    return SurgicalPatchResult(True, patched_text, diff, hunks, [], count - removed_comments)


def plan_surgical_patch(original_rtl: str, edits: Sequence[PatchEdit], *, language: str = "sv") -> SurgicalPatchResult:
    """Plan edits against the original source. If any edit fails, return it unchanged."""
    return _plan(original_rtl, edits, language)


def _binding(project, layout, instance, port):
    ref = make_inst_ref(instance, port.port_name)
    if port.direction == PortDirection.INPUT:
        if ref in project.tie_offs:
            return "set_tie_off", project.tie_offs[ref]
        if ref in layout.concat_expressions:
            return "rebind_port", layout.concat_expressions[ref]
        if connection := layout.by_sink.get(ref):
            return "rebind_port", layout._expression(connection, port)
    elif port.direction == PortDirection.OUTPUT:
        if name := layout.by_driver.get(ref):
            return "rebind_port", name
        if has_intentional_float_waiver(project, instance, port.port_name):
            return "set_nc", ""
    elif name := layout.by_inout.get(ref):
        return "rebind_port", name
    return "rebind_port", ""


def _internal_signals(project, layout):
    signals = {}
    for net in project.nets.values():
        name = layout.net_names.get(net.net_id)
        if name is None and not net.driver and not net.sinks and not net.inout_members:
            name = net.net_name
        if name and name not in project.top_ports:
            kind = "wire" if layout.language == "verilog" or net.net_type == NetType.INOUT else "logic"
            signals[name] = (net.width, kind + (" signed" if net.signed else ""))
    # Concatenations can require a signal for an otherwise unconnected output.
    for ref, name in layout.by_driver.items():
        if name not in signals and name not in project.top_ports:
            port = project.get_endpoint(ref)
            kind = "wire" if layout.language == "verilog" else "logic"
            signals[name] = (port.width, kind + (" signed" if port.signed else ""))
    return signals


def _project_edits(old_project, new_project, old_layout, new_layout):
    edits = []
    for name, new in new_project.instances.items():
        old = old_project.instances.get(name)
        if old is None or old.module_name != new.module_name:
            continue
        for parameter in dict.fromkeys([*new.parameter_overrides, *old.parameter_overrides]):
            value = new.parameter_overrides.get(parameter, "")
            if value != old.parameter_overrides.get(parameter, ""):
                edits.append(PatchEdit("update_param", instance=name, param_name=parameter, param_value=value))

        old_ports = {port.port_name: port for port in old.resolved_ports}
        for port in new.resolved_ports:
            previous = old_ports.get(port.port_name, port)
            kind, expr = _binding(new_project, new_layout, name, port)
            if (kind, expr) != _binding(old_project, old_layout, name, previous):
                edits.append(PatchEdit(kind, instance=name, port=port.port_name, expr=expr))

    old_signals = _internal_signals(old_project, old_layout)
    for name, (width, kind) in _internal_signals(new_project, new_layout).items():
        if name not in old_signals:
            edits.append(PatchEdit("add_wire", wire_name=name, wire_width=width, wire_type=kind))

    for name, port in sorted(new_project.top_ports.items(), key=lambda entry: entry[1].order):
        if name not in old_project.top_ports:
            kind = "wire" if port.direction == PortDirection.INOUT else "logic"
            edits.append(PatchEdit("add_top_port", port=name, direction=port.direction.lower(),
                                   wire_width=port.width, wire_type=kind + (" signed" if port.signed else "")))
    return edits


def diff_projects_to_patch_edits(old_project: Project, new_project: Project) -> list[PatchEdit]:
    """Compare the source-facing bindings and declarations of two project snapshots."""
    language = _normalize_language(new_project.settings.wrapper_language)
    old_layout = _WrapperLayout(old_project, language)
    new_layout = _WrapperLayout(new_project, language)
    return _project_edits(old_project, new_project, old_layout, new_layout)


def apply_project_surgical_patch(original_rtl: str, old_project: Project, new_project: Project) -> SurgicalPatchResult:
    """Plan project changes against the wrapper using its configured preprocessor options."""
    settings = new_project.settings
    language = _normalize_language(settings.wrapper_language)
    old_layout = _WrapperLayout(old_project, language)
    new_layout = _WrapperLayout(new_project, language)
    reasons = []
    if old_project.instances.keys() != new_project.instances.keys() or any(
        old.module_name != new_project.instances[name].module_name for name, old in old_project.instances.items()
    ):
        reasons.append("Adding, removing, or replacing instance declarations requires a structural edit")
    if old_project.top_ports.keys() - new_project.top_ports.keys():
        reasons.append("Removing a top-level port requires a structural edit")
    if old_layout.assignments() != new_layout.assignments():
        reasons.append("Project changes require editing a top-level assign or tran statement")
    if reasons:
        count = len(_Source(original_rtl, settings).comments)
        return SurgicalPatchResult(False, original_rtl, "", [], reasons, count)
    edits = _project_edits(old_project, new_project, old_layout, new_layout)
    return _plan(original_rtl, edits, language, settings)
