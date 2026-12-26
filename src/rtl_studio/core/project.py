"""Project aggregate, editing history and project-file persistence."""

import json
import os
from collections import deque
from contextlib import contextmanager
from copy import deepcopy
from itertools import count
from pathlib import Path

from .bus_templates import BusProtocolTemplate, NamingConvention
from .models import (
    ConcatBinding,
    Connection,
    ConnectionStatus,
    InstanceDefinition,
    InstanceStatus,
    InterfaceBinding,
    IpPackage,
    ModuleDefinition,
    Net,
    ParameterInfo,
    PortDirection,
    ProjectSettings,
    TopPort,
    Waiver,
    make_inst_ref,
    make_top_ref,
    parse_endpoint_ref,
)
from .naming import is_scope_name_available, suggest_instance_name

INTENTIONAL_NC_REASON = "Intentional NC"


class Project:
    FORMAT = "RTL Integration Studio Project"
    LEGACY_FORMAT = "LeeDarin RTL Integration Studio Project"
    _EDITABLE = (
        "instances", "top_ports", "nets", "connections", "waivers", "tie_offs", "concats", "instance_packages",
        "floating_outputs", "top_parameters", "interface_bindings", "bus_templates", "naming_convention",
    )
    _COLLECTIONS = {
        "modules": (ModuleDefinition, "module_name"),
        "ip_packages": (IpPackage, "ip_name"),
        "instances": (InstanceDefinition, "instance_name"),
        "top_ports": (TopPort, "port_name"),
        "nets": (Net, "net_id"),
        "connections": (Connection, "conn_id"),
        "interface_bindings": (InterfaceBinding, "binding_id"),
        "waivers": (Waiver, "waiver_id"),
        "concats": (ConcatBinding, "target"),
    }

    def __init__(self, project_name="Untitled", *, path=None, settings=None):
        from .connection_engine import ConnectionEngine

        self.path = Path(path).resolve() if path is not None else None
        self.project_name = project_name
        self.settings = settings if settings is not None else ProjectSettings()
        self.modules: dict[str, ModuleDefinition] = {}
        self.ip_packages: dict[str, IpPackage] = {}
        self.source_fingerprints: dict[str, tuple[float, str]] = {}
        self.instances: dict[str, InstanceDefinition] = {}
        self.top_ports: dict[str, TopPort] = {}
        self.top_parameters: list[ParameterInfo] = []
        self.nets: dict[str, Net] = {}
        self.connections: dict[str, Connection] = {}
        self.interface_bindings: dict[str, InterfaceBinding] = {}
        self.waivers: dict[str, Waiver] = {}
        self.floating_outputs: set[str] = set()
        self._explicit_floating_outputs = False
        self.tie_offs: dict[str, str] = {}
        self.concats: dict[str, ConcatBinding] = {}
        self.instance_packages: dict[str, str] = {}
        self.bus_templates: list[BusProtocolTemplate] = []
        self.naming_convention: NamingConvention | None = None
        self.logs = deque(maxlen=2000)
        self.dirty = False
        self._undo_stack = deque(maxlen=200)
        self._redo_stack = deque(maxlen=200)
        self._source_revision = 0
        self._transaction_depth = 0
        self._snapshot = None
        self._rollback = False
        self.connection_engine = ConnectionEngine(self)

    def _capture(self):
        return deepcopy(tuple(getattr(self, name) for name in self._EDITABLE))

    def _restore(self, snapshot):
        for name, value in zip(self._EDITABLE, snapshot, strict=True):
            setattr(self, name, value)

    @contextmanager
    def transaction(self, label: str):
        outermost = self._transaction_depth == 0
        if outermost:
            self._snapshot = self._capture()
            self._rollback = False
        self._transaction_depth += 1
        try:
            yield
        except BaseException:
            self._rollback = True
            self._restore(deepcopy(self._snapshot))
            raise
        finally:
            self._transaction_depth -= 1
            if outermost:
                snapshot, self._snapshot = self._snapshot, None
                if self._rollback:
                    self._restore(snapshot)
                elif any(
                    self._editable_changed(getattr(self, name), before)
                    for name, before in zip(self._EDITABLE, snapshot, strict=True)
                ):
                    self._undo_stack.append((label, snapshot, self._source_revision))
                    self._redo_stack.clear()
                    self.dirty = True

    @staticmethod
    def _editable_changed(current, before):
        if isinstance(before, dict):
            return list(current.items()) != list(before.items())
        return current != before

    def _restore_history(self, from_stack, to_stack):
        if self._transaction_depth:
            raise RuntimeError("Cannot change edit history during a transaction")
        if not from_stack:
            return None
        label, state, source_revision = from_stack[-1]
        current = self._capture()
        if source_revision == self._source_revision:
            self._restore(state)
        else:
            # History stores editable state. Resolve its ports against today's
            # source catalog when the snapshot predates a source sync.
            self._restore(deepcopy(state))
            try:
                for instance in self.instances.values():
                    self._elaborate(instance, force=True)
                self.refresh_connection_states()
            except BaseException:
                self._restore(current)
                raise
        from_stack.pop()
        to_stack.append((label, current, self._source_revision))
        self.dirty = True
        return label

    @property
    def undo_label(self) -> str | None:
        return self._undo_stack[-1][0] if self._undo_stack else None

    @property
    def redo_label(self) -> str | None:
        return self._redo_stack[-1][0] if self._redo_stack else None

    def undo(self):
        return self._restore_history(self._undo_stack, self._redo_stack)

    def redo(self):
        return self._restore_history(self._redo_stack, self._undo_stack)

    def ordered_rtl_files(self) -> list[str]:
        from rtl_studio.parser.dependency import collect_rtl_files, order_files, project_rtl_files

        if self.settings.rtl_files or self.settings.file_order:
            return project_rtl_files(self.settings)
        return order_files(collect_rtl_files(
            module.source_file for module in self.modules.values() if module.source_file
        ))

    def import_ip(self, source, *, ip_name="", top_module="", auto_instantiate=False, instance_name="") -> IpPackage:
        """Import an IP's source catalog and optionally place its boundary module."""
        from .ip_package import read_ip_package

        if ip_name and ip_name in self.ip_packages:
            raise ValueError(f"IP package already exists: {ip_name!r}")
        package, parsed = read_ip_package(source, ip_name=ip_name, top_module=top_module)
        base_name = package.ip_name
        suffix = 2
        while package.ip_name in self.ip_packages:
            package.ip_name = f"{base_name}_{suffix}"
            suffix += 1

        for name, module in parsed.modules.items():
            if name in self.modules and self.modules[name] != module:
                raise ValueError(f"Module {name!r} from IP {package.ip_name!r} conflicts with the project catalog")

        settings = self.settings
        previous_files = settings.rtl_files
        if not (previous_files or settings.file_order):
            previous_files = self.ordered_rtl_files()

        def absolute(value):
            return Path(value).resolve()

        self._check_define_conflicts(settings.defines, package.defines, package.ip_name)
        settings_updates = {
            "rtl_files": self._merge_ip_settings(previous_files, package.rtl_files, absolute),
            "include_paths": self._merge_ip_settings(settings.include_paths, package.include_paths, absolute),
            "defines": self._merge_ip_settings(settings.defines, package.defines, lambda value: value.removeprefix("-D")),
            "filelists": self._merge_ip_settings(
                settings.filelists, [package.filelist_path] if package.filelist_path else [], absolute,
            ),
        }

        modules_before = self.modules
        self.modules = {**self.modules, **parsed.modules}
        self.ip_packages[package.ip_name] = package
        try:
            if auto_instantiate and package.top_module in parsed.modules:
                self.add_instance(package.top_module, instance_name, package_id=package.ip_name)
        except BaseException:
            self.modules = modules_before
            del self.ip_packages[package.ip_name]
            raise
        for name, values in settings_updates.items():
            setattr(settings, name, values)
        self.source_fingerprints.update(parsed.file_fingerprints)
        self.dirty = True
        return package

    @staticmethod
    def _check_define_conflicts(existing, incoming, package_name):
        values = {}
        for define in [*existing, *incoming]:
            name, separator, value = define.removeprefix("-D").partition("=")
            value = value if separator else "1"
            if name in values and values[name] != value:
                raise ValueError(f"Conflicting values for macro {name!r} in IP {package_name!r}")
            values[name] = value

    @staticmethod
    def _merge_ip_settings(existing, incoming, key):
        seen = {key(value) for value in existing}
        merged = list(existing)
        for value in incoming:
            normalized = key(value)
            if normalized not in seen:
                seen.add(normalized)
                merged.append(value)
        return merged

    def remove_ip(self, ip_name: str, *, remove_instances: bool = False) -> IpPackage:
        """Unregister package metadata and optionally remove unshared instances."""
        package = self.ip_packages[ip_name]
        if remove_instances:
            shared = {
                name for key, other in self.ip_packages.items() if key != ip_name
                for name in other.module_names
            }
            owned = set(package.module_names) - shared
            with self.transaction("Remove IP instances"):
                for instance in list(self.instances.values()):
                    if instance.module_name in owned:
                        self.remove_instance(instance.instance_name)
        del self.ip_packages[ip_name]
        self.dirty = True
        return package

    def set_ip_top_module(self, ip_name: str, top_module: str) -> IpPackage:
        """Select the boundary for future use of this package."""
        package = self.ip_packages[ip_name]
        if top_module not in package.module_names:
            raise ValueError(f"Module {top_module!r} is not in IP package {ip_name!r}")
        if package.top_module != top_module:
            package.top_module = top_module
            package.internal_modules = [name for name in package.module_names if name != top_module]
            self.dirty = True
        return package

    def _elaborate(self, instance, *, force=False):
        from rtl_studio.parser.slang_parser import elaborate_instance

        module = self.modules.get(instance.module_name)
        if module is None:
            instance.status = InstanceStatus.ERROR
            instance.status_message = f"Module {instance.module_name!r} is missing"
            instance.resolved_ports = []
            return
        package = self.ip_packages.get(self.instance_packages.get(instance.instance_name))
        if package is None:
            packages = [ip for ip in self.ip_packages.values() if instance.module_name in ip.module_names]
            if len(packages) > 1 and instance.parameter_overrides:
                instance.status = InstanceStatus.ERROR
                instance.status_message = f"Choose an IP package for module {instance.module_name!r}"
                instance.resolved_ports = deepcopy(module.ports)
                return
            package = packages[0] if len(packages) == 1 else None
        files = package.rtl_files if package is not None else self.ordered_rtl_files()
        if files and (force or instance.parameter_overrides):
            instance.status, instance.status_message, instance.resolved_ports = elaborate_instance(
                instance.module_name,
                instance.parameter_overrides,
                files,
                package.include_paths if package is not None else self.settings.include_paths,
                package.defines if package is not None else self.settings.defines,
            )
        elif instance.parameter_overrides:
            instance.status = InstanceStatus.ERROR
            instance.status_message = "RTL sources are required to apply parameter overrides"
            instance.resolved_ports = deepcopy(module.ports)
        else:
            instance.status = InstanceStatus.OK
            instance.status_message = ""
            instance.resolved_ports = deepcopy(module.ports)

    def _validate_parameter_names(self, instance):
        module = self.modules.get(instance.module_name)
        unknown = (module.unknown_parameter_overrides(instance.parameter_overrides)
                   if module is not None else sorted(instance.parameter_overrides))
        if unknown:
            raise ValueError(f"Unknown or non-overridable parameter(s) for {instance.module_name}: {', '.join(unknown)}")

    def add_instance(self, module_name, instance_name=None, parameter_overrides=None, *, package_id=None):
        if isinstance(module_name, InstanceDefinition):
            instance = deepcopy(module_name)
        else:
            if module_name not in self.modules:
                raise ValueError(f"Unknown module: {module_name!r}")
            instance = InstanceDefinition(
                instance_name or self._available_generated_name(suggest_instance_name(self, module_name)),
                module_name,
                dict(parameter_overrides or {}),
            )
        self._validate_parameter_names(instance)
        with self.transaction("Add instance"):
            self._require_name(instance.instance_name)
            if package_id is not None:
                package = self.ip_packages.get(package_id)
                if package is None or instance.module_name not in package.module_names:
                    raise ValueError(f"Module {instance.module_name!r} does not belong to IP {package_id!r}")
                self.instance_packages[instance.instance_name] = package_id
            if not instance.resolved_ports:
                self._elaborate(instance)
            if instance.parameter_overrides and instance.status != InstanceStatus.OK:
                raise ValueError(instance.status_message)
            self.instances[instance.instance_name] = instance
        return instance

    def update_instance_parameters(self, instance_name, parameter_overrides):
        with self.transaction("Update instance parameters"):
            instance = self.instances[instance_name]
            instance.parameter_overrides = dict(parameter_overrides)
            self._validate_parameter_names(instance)
            self._elaborate(instance)
            if instance.status != InstanceStatus.OK:
                raise ValueError(instance.status_message)
            self.refresh_connection_states()
        return instance

    def update_instance_params(self, instance_name: str, params: dict[str, str]) -> InstanceDefinition:
        return self.update_instance_parameters(instance_name, params)

    def _scope_name_available(self, name, **exceptions):
        return is_scope_name_available(self, name, **exceptions) and all(
            binding.instance_name != name for binding in self.interface_bindings.values()
        )

    def _available_generated_name(self, name):
        if all(binding.instance_name != name for binding in self.interface_bindings.values()):
            return name
        for number in count(2):
            candidate = f"{name}_{number}"
            if self._scope_name_available(candidate):
                return candidate

    def _require_name(self, name, **exceptions):
        if not self._scope_name_available(name, **exceptions):
            raise ValueError(f"Invalid or unavailable name: {name!r}")

    def _rewrite_refs(self, ref_mapping):
        for conn in self.connections.values():
            conn.source = ref_mapping(conn.source)
            conn.destination = ref_mapping(conn.destination)
        for binding in self.interface_bindings.values():
            binding.source = ref_mapping(binding.source)
            binding.destination = ref_mapping(binding.destination)
            top_ref = next((ref for ref in (binding.source, binding.destination) if ref.startswith("TOP:")), None)
            if top_ref is not None:
                binding.instance_name = parse_endpoint_ref(top_ref)[2]
        for net in self.nets.values():
            if net.driver is not None:
                net.driver = ref_mapping(net.driver)
            net.sinks = [ref_mapping(ref) for ref in net.sinks]
            net.inout_members = [ref_mapping(ref) for ref in net.inout_members]
        self.tie_offs = {ref_mapping(ref): expr for ref, expr in self.tie_offs.items()}
        self.floating_outputs = {ref_mapping(ref) for ref in self.floating_outputs}
        for binding in self.concats.values():
            binding.target = ref_mapping(binding.target)
            binding.sources = [ref_mapping(ref) for ref in binding.sources]
        self.concats = {binding.target: binding for binding in self.concats.values()}

    def rename_instance(self, old_name: str, new_name: str) -> InstanceDefinition:
        with self.transaction("Rename instance"):
            instance = self.instances[old_name]
            self._require_name(new_name, ignore_instance=old_name)
            instance.instance_name = new_name
            self.instances = {
                new_name if name == old_name else name: item for name, item in self.instances.items()
            }
            if old_name in self.instance_packages:
                self.instance_packages = {
                    new_name if name == old_name else name: package for name, package in self.instance_packages.items()
                }
            prefix = f"{old_name}."
            self._rewrite_refs(lambda ref: f"{new_name}.{ref[len(prefix):]}" if ref.startswith(prefix) else ref)
            waivers = {}
            for waiver in self.waivers.values():
                if waiver.instance == old_name:
                    waiver = Waiver(waiver.rule_id, new_name, waiver.port, waiver.reason)
                waivers[waiver.waiver_id] = waiver
            self.waivers = waivers
        return instance

    def remove_instance(self, instance_name):
        with self.transaction("Remove instance"):
            instance = self.instances[instance_name]
            prefix = f"{instance_name}."
            refs = set(self.tie_offs)
            for conn in self.connections.values():
                refs.update((conn.source, conn.destination))
            for binding in self.interface_bindings.values():
                refs.update((binding.source, binding.destination))
            for net in self.nets.values():
                refs.update(net.inout_members)
            for binding in self.concats.values():
                refs.update((binding.target, *binding.sources))
            for ref in sorted(refs):
                if ref.startswith(prefix):
                    self.connection_engine.disconnect_endpoint(ref)
            self.waivers = {
                key: waiver for key, waiver in self.waivers.items() if waiver.instance != instance_name
            }
            self.floating_outputs = {ref for ref in self.floating_outputs if not ref.startswith(prefix)}
            del self.instances[instance_name]
            self.instance_packages.pop(instance_name, None)
        return instance

    def _sort_top_ports(self):
        self.top_ports = dict(sorted(self.top_ports.items(), key=lambda item: item[1].order))

    def _reorder_top_ports(self, ports):
        self.top_ports = {}
        for index, port in enumerate(ports):
            port.order = index
            self.top_ports[port.port_name] = port

    def add_top_port(self, port_name, direction=None, **attributes):
        if isinstance(port_name, TopPort):
            port = deepcopy(port_name)
        else:
            attributes.setdefault("order", max((port.order for port in self.top_ports.values()), default=-1) + 1)
            port = TopPort(port_name, direction, **attributes)
        with self.transaction("Add top port"):
            self._require_name(port.port_name)
            self.top_ports[port.port_name] = port
            self._sort_top_ports()
        return port

    def edit_top_port(self, port_name, new_name=None, **attributes):
        with self.transaction("Edit top port"):
            old = self.top_ports[port_name]
            new = TopPort.from_dict({
                **old.to_dict(), **attributes, "port_name": port_name if new_name is None else new_name,
            })
            old_ref = make_top_ref(port_name)
            new_ref = make_top_ref(new.port_name)
            if port_name != new.port_name:
                self._require_name(new.port_name)
                del self.top_ports[port_name]
                self._rewrite_refs(lambda ref: new_ref if ref == old_ref else ref)
            self.top_ports[new.port_name] = new
            self._sort_top_ports()
            self.refresh_connection_states()
        return new

    def remove_top_port(self, port_name):
        with self.transaction("Remove top port"):
            port = self.top_ports.pop(port_name)
            self.connection_engine.disconnect_endpoint(make_top_ref(port_name))
            self._reorder_top_ports(list(self.top_ports.values()))
        return port

    def move_top_port(self, port_name, new_order):
        with self.transaction("Move top port"):
            port = self.top_ports[port_name]
            ports = list(self.top_ports.values())
            if not 0 <= new_order < len(ports):
                raise ValueError("Top port order is outside the port list")
            ports.remove(port)
            ports.insert(new_order, port)
            self._reorder_top_ports(ports)
        return port

    def add_waiver(self, waiver, instance="*", port="*", reason=None):
        if isinstance(waiver, Waiver):
            if not isinstance(waiver.reason, str) or not waiver.reason.strip():
                raise ValueError("Waiver reason cannot be empty")
            waiver = deepcopy(waiver)
        else:
            if reason is not None and (not isinstance(reason, str) or not reason.strip()):
                raise ValueError("Waiver reason cannot be empty")
            waiver = Waiver(waiver, instance, port, reason or "")
        with self.transaction("Add waiver"):
            self.waivers[waiver.waiver_id] = waiver
        return waiver

    def remove_waiver(self, waiver_id):
        with self.transaction("Remove waiver"):
            return self.waivers.pop(waiver_id, None)

    @staticmethod
    def _is_nc_waiver(waiver):
        return (waiver.rule_id == "FLOATING_OUTPUT" and waiver.reason == INTENTIONAL_NC_REASON
                and "*" not in (waiver.instance, waiver.port))

    def intentional_float_endpoints(self) -> set[str]:
        return self.floating_outputs | {
            make_inst_ref(waiver.instance, waiver.port)
            for waiver in self.waivers.values() if self._is_nc_waiver(waiver)
        }

    def is_intentionally_floating(self, ref):
        if ref in self.floating_outputs:
            return True
        try:
            top, owner, port = parse_endpoint_ref(ref)
        except (AttributeError, ValueError):
            return False
        waiver = self.waivers.get(f"FLOATING_OUTPUT|{owner}|{port}")
        return not top and waiver is not None and self._is_nc_waiver(waiver)

    def _mark_floating_output(self, ref):
        port = self.get_endpoint(ref)
        if port is None or ref.startswith("TOP:") or port.direction != PortDirection.OUTPUT:
            raise ValueError(f"Intentional NC requires an instance output: {ref}")
        self.connection_engine.disconnect_endpoint(ref)
        self._explicit_floating_outputs = True
        self.floating_outputs.add(ref)

    def set_floating_output(self, ref: str, floating: bool = True):
        """Set an intentional NC marker and remove every binding using that output."""
        with self.transaction("Set intentional float"):
            self._explicit_floating_outputs = True
            if floating:
                self._mark_floating_output(ref)
            else:
                self.floating_outputs.discard(ref)
                _, owner, port = parse_endpoint_ref(ref)
                key = f"FLOATING_OUTPUT|{owner}|{port}"
                waiver = self.waivers.get(key)
                if waiver is not None and self._is_nc_waiver(waiver):
                    del self.waivers[key]

    def find_waiver(self, rule_id, instance, port):
        if rule_id == "FLOATING_OUTPUT" and self.is_intentionally_floating(make_inst_ref(instance, port)):
            return Waiver(rule_id, instance, port, INTENTIONAL_NC_REASON)
        for owner, target in ((instance, port), (instance, "*"), ("*", "*")):
            waiver = self.waivers.get(f"{rule_id}|{owner}|{target}")
            if waiver is not None and isinstance(waiver.reason, str) and waiver.reason.strip():
                return waiver
        return None

    def get_endpoint(self, ref):
        try:
            is_top, owner, port_name = parse_endpoint_ref(ref)
        except (AttributeError, ValueError):
            return None
        if is_top:
            return self.top_ports.get(port_name)
        instance = self.instances.get(owner)
        if instance is not None:
            return next((port for port in instance.resolved_ports if port.port_name == port_name), None)
        return None

    def find_net_by_driver(self, ref):
        return next((net for net in self.nets.values() if net.driver == ref), None)

    def refresh_connection_states(self):
        for conn in self.connections.values():
            verdict = self.connection_engine.validate(
                conn.source,
                conn.destination,
                conn.width_mapping,
                conn.mapping_msb,
                conn.mapping_lsb,
                conn.mapping_custom,
                ignore_connection_id=conn.conn_id,
                check_existing=False,
                invert=conn.invert,
            )
            message = verdict.message
            if verdict.ok:
                expected = self.connection_engine.connection_type(conn.source, conn.destination)
                if expected != conn.connection_type:
                    message = "Endpoint direction changed the connection type"
                else:
                    for ref in (conn.source, conn.destination):
                        is_top, owner, _ = parse_endpoint_ref(ref)
                        if not is_top:
                            instance = self.instances[owner]
                            if instance.parameter_overrides and instance.status == InstanceStatus.ERROR:
                                message = f"{owner}: {instance.status_message}"
                                break
            conn.status = ConnectionStatus.STALE if message else ConnectionStatus.OK
            conn.status_message = message
        for net in self.nets.values():
            endpoint_ref = net.driver or next(iter(net.inout_members), None)
            endpoint = self.get_endpoint(endpoint_ref)
            if endpoint is not None and endpoint.type_ok:
                net.width = endpoint.width
                net.data_type = endpoint.data_type
                net.signed = endpoint.signed

    @staticmethod
    def _normalize_paths(data, base, *, for_save):
        def convert(value):
            if not value:
                return value
            path = Path(value)
            absolute = (base / path).resolve()
            if for_save and absolute.is_relative_to(base):
                return absolute.relative_to(base).as_posix()
            return str(absolute)

        settings = data["settings"]
        for key in ("rtl_files", "include_paths", "file_order", "filelists"):
            if key in settings:
                settings[key] = [convert(path) for path in settings[key]]
        if "output_dir" in settings:
            settings["output_dir"] = convert(settings["output_dir"])
        if "source_fingerprints" in data:
            data["source_fingerprints"] = {convert(path): value for path, value in data["source_fingerprints"].items()}
        for module in data["modules"]:
            if "source_file" in module:
                module["source_file"] = convert(module["source_file"])
        for package in data["ip_packages"]:
            if "filelist_path" in package:
                package["filelist_path"] = convert(package["filelist_path"])
            for key in ("rtl_files", "include_paths"):
                if key in package:
                    package[key] = [convert(path) for path in package[key]]

    def to_dict(self) -> dict:
        data = {
            "format": self.FORMAT,
            "version": 1,
            "project_name": self.project_name,
            "settings": self.settings.to_dict(),
            "source_fingerprints": dict(self.source_fingerprints),
            **{
                name: [item.to_dict() for item in getattr(self, name).values()]
                for name in self._COLLECTIONS if name != "concats"
            },
            "tie_offs": dict(self.tie_offs),
            "floating_outputs": sorted(self.floating_outputs),
            "top_parameters": [parameter.to_dict() for parameter in self.top_parameters],
            "concats": {target: binding.to_dict() for target, binding in self.concats.items()},
            "instance_packages": dict(self.instance_packages),
        }
        if self.bus_templates:
            data["bus_templates"] = [tpl.to_dict() for tpl in self.bus_templates]
        if self.naming_convention is not None:
            data["naming_convention"] = self.naming_convention.to_dict()
        return data

    def save(self, path=None):
        target = Path(path).resolve() if path is not None else self.path
        if target is None:
            raise ValueError("A project path is required")
        for instance in self.instances.values():
            self._validate_parameter_names(instance)
        data = self.to_dict()
        self._normalize_paths(data, target.parent, for_save=True)
        temporary = target.with_name(f"{target.name}.tmp")
        with temporary.open("x", encoding="utf-8") as stream:
            try:
                json.dump(data, stream, indent=2, ensure_ascii=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(temporary, target)
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
        self.path = target
        self.dirty = False
        return target

    @classmethod
    def load(cls, path):
        target = Path(path).resolve()
        return cls.from_dict(json.loads(target.read_text(encoding="utf-8")), path=target)

    @classmethod
    def from_dict(cls, data: dict, *, path=None):
        if data.get("format") not in (cls.FORMAT, cls.LEGACY_FORMAT):
            raise ValueError("Unrecognized RTL Integration Studio project format")
        data = deepcopy(data)
        target = Path(path).resolve() if path is not None else None
        for name, (_, key) in cls._COLLECTIONS.items():
            items = data.get(name, [])
            data[name] = [{key: item_id, **item} for item_id, item in items.items()] if isinstance(items, dict) else items
        data.setdefault("settings", {})
        if target is not None:
            cls._normalize_paths(data, target.parent, for_save=False)
        project = cls(
            data.get("project_name", target.stem if target is not None else "Untitled"),
            path=target,
            settings=ProjectSettings.from_dict(data["settings"]),
        )
        for name, (model, key) in cls._COLLECTIONS.items():
            items = (model.from_dict(item) for item in data[name])
            setattr(project, name, {getattr(item, key): item for item in items})
        project.tie_offs = dict(data.get("tie_offs", {}))
        project._explicit_floating_outputs = "floating_outputs" in data
        project.floating_outputs = set(data.get("floating_outputs", []))
        project.top_parameters = [ParameterInfo.from_dict(item) for item in data.get("top_parameters", [])]
        project.instance_packages = dict(data.get("instance_packages", {}))
        project.bus_templates = [
            BusProtocolTemplate.from_dict(item) for item in data.get("bus_templates", [])
        ]
        raw_naming = data.get("naming_convention")
        if raw_naming is None:
            raw_naming = data.get("naming")
        project.naming_convention = (
            NamingConvention.from_dict(raw_naming) if isinstance(raw_naming, dict) else None
        )
        project.source_fingerprints = {
            path: tuple(value) for path, value in data.get("source_fingerprints", {}).items()
        }
        project._sort_top_ports()
        return project
