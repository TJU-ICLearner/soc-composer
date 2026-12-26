"""Generate structural Verilog-2001 and SystemVerilog wrappers."""

import os
import re
from dataclasses import dataclass
from datetime import datetime
from itertools import count
from pathlib import Path

from rtl_studio import __version__
from rtl_studio.checker.drc import DrcChecker, DrcReport
from rtl_studio.core.bus_templates import NamingConvention, render_header, resolve_naming_convention
from rtl_studio.core.models import NetType, PortDirection, WidthMapping, make_inst_ref, make_top_ref, parse_endpoint_ref
from rtl_studio.core.naming import is_valid_identifier, sanitize_identifier
from rtl_studio.core.sv_interface import parse_interface_port
from rtl_studio.core.width_mapping import render_mapping_expression, validate_literal


@dataclass
class GenerationOptions:
    top_module_name: str = ""
    language: str = "verilog"
    ansi_style: bool = True
    emit_header: bool = True
    include_drc_status: bool = True
    force: bool = False
    project_label: str = ""
    naming: NamingConvention | None = None

    @classmethod
    def from_project(cls, project):
        settings = project.settings
        return cls(
            top_module_name=settings.top_module_name,
            language=settings.wrapper_language,
            ansi_style=settings.ansi_style,
            emit_header=settings.generator_options.get("emit_header", True),
            include_drc_status=settings.generator_options.get("include_drc_status", True),
            naming=resolve_naming_convention(project),
        )


class DrcBlockedError(ValueError):
    def __init__(self, report: DrcReport):
        self.report = report
        super().__init__(f"DRC blocked wrapper generation ({report.error_count} error(s))")


def _normalize_language(language):
    if language == "systemverilog":
        return "sv"
    if language not in ("verilog", "sv"):
        raise ValueError(f"Unsupported wrapper language: {language!r}")
    return language


def normalize_output_path(path, language) -> Path:
    extension = ".v" if _normalize_language(language) == "verilog" else ".sv"
    return Path(path).with_suffix(extension)


def _top_name(project, requested=None):
    top = requested or project.settings.top_module_name
    if not is_valid_identifier(top) and top.upper() != "TOP":
        raise ValueError(f"Invalid top module name: {top!r}")
    return top


def _range(width):
    if width is None or width <= 1:
        return ""
    # Internal nets and width mappings use normalized zero-based bit positions.
    return f"[{width - 1}:0]"


def _packed_bounds(port):
    match = re.fullmatch(r"\[\s*([+-]?\d+)\s*:\s*([+-]?\d+)\s*\]", port.range)
    if match is not None:
        left, right = map(int, match.groups())
        if abs(left - right) + 1 == port.width:
            return left, right
    return (port.width - 1, 0) if port.width and port.width > 0 else (0, 0)


def _port_range(port):
    if port.range and re.fullmatch(r"\[\s*[+-]?\d+\s*:\s*[+-]?\d+\s*\]", port.range):
        left, right = _packed_bounds(port)
        if abs(left - right) + 1 == port.width and not (port.width == 1 and left == 0 and right == 0):
            return f"[{left}:{right}]"
    return _range(port.width)


def _net_order(net):
    suffix = re.search(r"[0-9]+$", net.net_id)
    return (suffix is None, int(suffix[0]) if suffix else 0, net.net_id)


def _clean_comment(value):
    return " ".join(str(value).splitlines())


def _header(project, options, report, top, language):
    if not options.emit_header and report.passed:
        return []
    language_label = "Verilog-2001" if language == "verilog" else "SystemVerilog"
    label = _clean_comment(options.project_label or project.project_name)
    result = [
        "// RTL Integration Studio",
        f"// Top module  : {top}",
        f"// Language    : {language_label}",
        f"// Project     : {label}",
        f"// Generated   : {datetime.now().isoformat(timespec='seconds')}",
    ]
    if report.error_count:
        result.extend([
            f"// DRC STATUS : NOT PASSED - {report.error_count} error(s) remain - FORCE GENERATED WRAPPER",
            "// WARNING: DRC NOT PASSED - THIS WRAPPER WAS FORCE GENERATED WITH UNRESOLVED DRC ERRORS",
        ])
    elif options.include_drc_status:
        result.append(f"// DRC STATUS : PASSED (0 error(s), {report.warning_count} warning(s))")
    return result + [""]


def _team_header(naming: NamingConvention | None, top: str, language: str) -> list[str]:
    if naming is None or not naming.header_template or not naming.header_template.strip():
        return []
    language_label = "Verilog-2001" if language == "verilog" else "SystemVerilog"
    rendered = render_header(
        naming,
        {
            "top_name": top,
            "hdl_lang": language_label,
            "tool_version": __version__,
            "author": naming.author,
            "company": naming.company,
            "date": datetime.now().strftime("%Y-%m-%d"),
        },
    )
    return [*rendered.splitlines(), ""] if rendered else []


def _port_lines(ports, language, interface_ports, *, port_align=True):
    rows = []
    for port in ports:
        metadata = parse_interface_port(port) if language == "sv" else None
        if metadata is not None:
            interface_type, modport = metadata
            if modport and make_top_ref(port.port_name) not in interface_ports:
                interface_type += f".{modport}"
            rows.append(("", interface_type, "", "", port.port_name))
            continue
        rows.append((
            port.direction.lower(),
            "wire" if language == "verilog" or port.direction == PortDirection.INOUT else "logic",
            "signed" if port.signed else "",
            _port_range(port),
            port.port_name,
        ))
    if not port_align:
        return [
            " ".join(value for value in row if value)
            if row[0] else f"{row[1]} {row[-1]}"
            for row in rows
        ]
    widths = [max(map(len, column)) for column in zip(*rows)] if rows else []
    return [
        " ".join(value.ljust(width) for value, width in zip(row[:-1], widths) if width) + " " + row[-1]
        if row[0] else f"{row[1]} {row[-1]}"
        for row in rows
    ]


def has_intentional_float_waiver(project, instance, port):
    if project.is_intentionally_floating(make_inst_ref(instance, port)):
        return True
    if getattr(project, "_explicit_floating_outputs", False):
        return False
    waiver = project.waivers.get(f"FLOATING_OUTPUT|{instance}|{port}")
    return waiver is not None and isinstance(waiver.reason, str) and bool(waiver.reason.strip())


def _named_lines(items, *, floating=(), indent="    ", port_align=True):
    double_indent = indent * 2
    max_width = max((len(name) for name, _ in items), default=0) if port_align else 0
    return ",\n".join(
        f"{double_indent}.{name} () /* NC */" if name in floating
        else (f"{double_indent}.{name:<{max_width}} ({expr})" if port_align else f"{double_indent}.{name} ({expr})")
        for name, expr in items
    )


_LEGACY_INTERFACE_FINDINGS = {
    "UNRESOLVED_TYPE", "UNCONNECTED_INOUT", "UNCONNECTED_INPUT", "FLOATING_OUTPUT", "TOP_PORT_UNUSED",
}


def _interface_wiring(project, *, indent="    ", port_align=True):
    declarations = []
    expressions = {}
    for binding in project.interface_bindings.values():
        endpoints = ((binding.source, binding.source_modport), (binding.destination, binding.destination_modport))
        for ref, modport in endpoints:
            port = project.get_endpoint(ref)
            if port is None or parse_interface_port(port) != (binding.interface_type, modport):
                raise ValueError(f"Interface binding {binding.instance_name!r} no longer matches endpoint {ref!r}")
            if ref in expressions:
                raise ValueError(f"Interface port {ref!r} has multiple bindings")
            name = binding.instance_name
            expressions[ref] = f"{name}.{modport}" if modport else name

        if any(ref.startswith("TOP:") for ref, _ in endpoints):
            # A boundary connection uses the caller's interface instance.
            if binding.params:
                raise ValueError(f"Cannot override parameters on top-level interface {binding.instance_name!r}")
            continue
        declaration = f"{indent}{binding.interface_type} "
        if binding.params:
            declaration += f"#(\n{_named_lines(binding.params.items(), indent=indent, port_align=port_align)}\n{indent}) "
        declarations.append(f"{declaration}{binding.instance_name} ();")
    return declarations, expressions


class WrapperGenerator:
    @staticmethod
    def generate(
        project, options=None, drc_report=None, *, allow_blocked_preview=False,
        naming: NamingConvention | None = None,
    ) -> str:
        options = options if options is not None else GenerationOptions.from_project(project)
        effective_naming = (
            naming if naming is not None
            else (options.naming if options.naming is not None else resolve_naming_convention(project))
        )
        indent = " " * max(1, int(effective_naming.indent_spaces)) if effective_naming is not None else "    "
        port_align = bool(effective_naming.port_align) if effective_naming is not None else True
        signal_prefix = (effective_naming.signal_prefix or "") if effective_naming is not None else ""

        language = _normalize_language(options.language)
        if project.interface_bindings and language == "verilog":
            raise ValueError("SystemVerilog interface bindings require SystemVerilog (.sv) wrapper language")
        interface_declarations, interface_ports = _interface_wiring(project, indent=indent, port_align=port_align)
        report = (drc_report if drc_report is not None and language == _normalize_language(project.settings.wrapper_language)
                  else DrcChecker.run(project, language=language))
        if interface_ports:
            report = DrcReport([
                finding for finding in report.findings
                if not (finding.endpoint in interface_ports
                        and not finding.net_id and finding.rule_id in _LEGACY_INTERFACE_FINDINGS)
            ])
        if not report.passed and not (options.force or allow_blocked_preview):
            raise DrcBlockedError(report)
        top = _top_name(project, options.top_module_name)
        layout = _WrapperLayout(
            project, language, indent=indent, port_align=port_align, signal_prefix=signal_prefix,
        )
        lines = [*_team_header(effective_naming, top, language), *_header(project, options, report, top, language)]
        top_ports = sorted(project.top_ports.values(), key=lambda port: port.order)
        declarations = _port_lines(top_ports, language, interface_ports, port_align=port_align)
        parameters = []
        for parameter in project.top_parameters:
            if not parameter.overridable:
                continue
            value = f" = {parameter.default_value}" if parameter.has_default else ""
            parameters.append(f"{indent}parameter {parameter.declaration or parameter.name}{value}")
        header = f"module {top}"
        if parameters:
            header += " #(\n" + ",\n".join(parameters) + "\n)"
        if not top_ports:
            lines.append(f"{header} ();")
        elif options.ansi_style:
            lines.extend([f"{header} (", ",\n".join(f"{indent}{line}" for line in declarations), ");"])
        else:
            lines.extend([
                f"{header} (",
                ",\n".join(f"{indent}{port.port_name}" for port in top_ports),
                ");",
                *(f"{indent}{line};" for line in declarations),
            ])
        for section in (layout.declarations, interface_declarations, layout.assignments(), layout.instances(interface_ports)):
            if section:
                lines.extend(["", *section])
        return "\n".join([*lines, "", "endmodule", ""])

    @classmethod
    def preview(cls, project, options=None, drc_report=None, *, naming: NamingConvention | None = None) -> str:
        return cls.generate(project, options, drc_report, allow_blocked_preview=True, naming=naming)

    @classmethod
    def save(cls, project, path, options=None, drc_report=None, *, naming: NamingConvention | None = None) -> Path:
        options = options if options is not None else GenerationOptions.from_project(project)
        code = cls.generate(project, options, drc_report, naming=naming)
        target = normalize_output_path(path, options.language)
        imported = {
            *(Path(file).resolve() for file in project.ordered_rtl_files()),
            *(Path(file).resolve() for file in project.source_fingerprints),
            *(Path(module.source_file).resolve() for module in project.modules.values() if module.source_file),
        }
        if target.resolve() in imported:
            raise ValueError(f"Wrapper output would overwrite imported RTL: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f"{target.name}.tmp")
        with temporary.open("x", encoding="utf-8") as stream:
            try:
                stream.write(code)
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(temporary, target)
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
        return target


class _WrapperLayout:
    def __init__(self, project, language, *, indent="    ", port_align=True, signal_prefix=""):
        self.project = project
        self.language = language
        self.indent = indent
        self.port_align = port_align
        self.signal_prefix = signal_prefix
        self.net_names = {}
        self.net_ranges = {}
        self.declarations = []
        self.by_driver = {}
        self.by_sink = {}
        self.by_inout = {}
        self.top_aliases = []
        self.concat_expressions = {}
        used = set(project.top_ports) | set(project.instances)
        used.update(binding.instance_name for binding in project.interface_bindings.values())
        by_net = {}
        for conn in project.connections.values():
            by_net.setdefault(conn.net_id, []).append(conn)
            if project.get_endpoint(conn.source) is not None:
                self.by_sink.setdefault(conn.destination, conn)
        for net in sorted(project.nets.values(), key=_net_order):
            connections = by_net.get(net.net_id, [])
            if net.driver and project.is_intentionally_floating(net.driver):
                continue
            if net.net_type == NetType.NORMAL and not net.sinks and not connections:
                continue
            name = self._existing_port(net, connections)
            if name:
                self.net_ranges[net.net_id] = _packed_bounds(project.top_ports[name])
            if not name:
                kind = "wire" if language == "verilog" or net.net_type == NetType.INOUT else "logic"
                name = self._declare_signal(net.net_name, net.width, net.signed, kind, used)
            self.net_names[net.net_id] = name
            if net.net_type == NetType.INOUT:
                for ref in net.inout_members:
                    self.by_inout.setdefault(ref, name)
            elif net.driver:
                self.by_driver.setdefault(net.driver, name)

        for target, binding in sorted(project.concats.items()):
            if target != binding.target or not project.connection_engine.validate_concat(target, binding.sources).ok:
                continue
            names = []
            for ref in binding.sources:
                if ref not in self.by_driver:
                    top, _, port_name = parse_endpoint_ref(ref)
                    if top:
                        self.by_driver[ref] = port_name
                    else:
                        port = project.get_endpoint(ref)
                        kind = "wire" if language == "verilog" else "logic"
                        self.by_driver[ref] = self._declare_signal(port_name, port.width, port.signed, kind, used)
                names.append(self.by_driver[ref])
            self.concat_expressions[target] = "{" + ", ".join(names) + "}"

    def _declare_signal(self, suggested_name, width, signed, kind, used):
        raw = suggested_name
        if self.signal_prefix and not raw.startswith(self.signal_prefix):
            raw = f"{self.signal_prefix}{raw}"
        base = sanitize_identifier(raw)
        name = base
        for number in count(2):
            if name not in used:
                break
            name = f"{base}_{number}"
        used.add(name)
        parts = [kind, "signed" if signed else "", _range(width), name]
        self.declarations.append(self.indent + " ".join(part for part in parts if part) + ";")
        return name

    def _existing_port(self, net, connections):
        if net.net_type == NetType.INOUT:
            top_members = [
                name for name, port in self.project.top_ports.items()
                if port.direction == PortDirection.INOUT and make_top_ref(name) in net.inout_members
            ]
            if not top_members:
                return ""
            primary = net.net_name if net.net_name in top_members else top_members[0]
            for name in top_members:
                if name != primary:
                    self.top_aliases.append((name, primary))
            return primary
        driver = self.project.get_endpoint(net.driver)
        if driver is None:
            return ""
        if net.driver.startswith("TOP:"):
            return driver.port_name if driver.direction == PortDirection.INPUT else ""
        if driver.direction != PortDirection.OUTPUT:
            return ""
        for conn in connections:
            if conn.source != net.driver or conn.destination != make_top_ref(net.net_name):
                continue
            target = self.project.get_endpoint(conn.destination)
            if (
                target is not None and target.direction == PortDirection.OUTPUT
                and conn.width_mapping == WidthMapping.FULL and not conn.invert
                and target.width == driver.width == net.width and target.signed == driver.signed == net.signed
            ):
                return target.port_name
        return ""

    def _expression(self, conn, target):
        source = self.project.get_endpoint(conn.source)
        name = self.net_names.get(conn.net_id)
        if name is None or source is None or not source.type_ok or not target.type_ok:
            return ""
        try:
            expression = render_mapping_expression(
                name, conn.width_mapping, source.width, target.width,
                conn.mapping_msb, conn.mapping_lsb, conn.mapping_custom,
                source_range=self.net_ranges.get(conn.net_id),
            )
        except ValueError:
            return ""
        return f"~{expression}" if conn.invert else expression

    def assignments(self):
        lines = []
        for name, port in sorted(self.project.top_ports.items()):
            if port.direction != PortDirection.OUTPUT:
                continue
            ref = make_top_ref(name)
            expression = self.concat_expressions.get(ref, "")
            conn = self.by_sink.get(ref)
            if not expression and conn is not None:
                expression = self._expression(conn, port)
            if expression and expression != name:
                lines.append(f"{self.indent}assign {name} = {expression};")
        for name, primary in sorted(self.top_aliases):
            port, peer = self.project.top_ports[name], self.project.top_ports[primary]
            for offset in range(min(port.width, peer.width)):
                def bit(signal):
                    left, right = _packed_bounds(signal)
                    index = right + offset if left >= right else right - offset
                    return f"{signal.port_name}[{index}]" if _port_range(signal) else signal.port_name

                lines.append(f"{self.indent}tran ({bit(port)}, {bit(peer)});")
        return lines

    def instances(self, interface_ports=None):
        interface_ports = interface_ports or {}
        blocks = []
        for instance in self.project.instances.values():
            ports = []
            floating = set()
            for port in sorted(instance.resolved_ports, key=lambda port: port.declaration_order):
                ref = make_inst_ref(instance.instance_name, port.port_name)
                if ref in interface_ports:
                    expression = interface_ports[ref]
                elif port.direction == PortDirection.INPUT:
                    conn = self.by_sink.get(ref)
                    if ref in self.project.tie_offs:
                        value = self.project.tie_offs[ref]
                        expression = value if validate_literal(value, port.width, self.language)[0] else ""
                    else:
                        expression = self.concat_expressions.get(ref, "")
                    if not expression and conn is not None:
                        expression = self._expression(conn, port)
                elif port.direction == PortDirection.OUTPUT:
                    expression = self.by_driver.get(ref, "")
                    if not expression and has_intentional_float_waiver(
                        self.project, instance.instance_name, port.port_name,
                    ):
                        floating.add(port.port_name)
                else:
                    expression = self.by_inout.get(ref, "")
                ports.append((port.port_name, expression))

            module = self.project.modules.get(instance.module_name)
            params = instance.parameter_overrides
            param_names = [
                param.name for param in module.parameters if param.overridable and param.name in params
            ] if module else []
            declaration = f"{self.indent}{instance.module_name} "
            if param_names:
                declaration += (
                    f"#(\n{_named_lines([(name, params[name]) for name in param_names], indent=self.indent, port_align=self.port_align)}"
                    f"\n{self.indent}) "
                )
            declaration += f"{instance.instance_name} "
            declaration += (
                f"(\n{_named_lines(ports, floating=floating, indent=self.indent, port_align=self.port_align)}\n{self.indent});"
                if ports else "();"
            )
            blocks.append(declaration)
        return ["\n\n".join(blocks)] if blocks else []
