"""Validate and edit bindings between SystemVerilog interface ports."""

from __future__ import annotations

import re
from itertools import count
from typing import TYPE_CHECKING
from uuid import uuid4

from .models import InterfaceBinding, PortInfo, parse_endpoint_ref
from .naming import is_scope_name_available, sanitize_identifier

if TYPE_CHECKING:
    from .connection_engine import ValidationResult
    from .project import Project

_IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_$]*"
_INTERFACE_TYPE = re.compile(rf"interface:({_IDENTIFIER})(?:\.({_IDENTIFIER}))?")
_EXCLUSIVE_ROLES = {"master", "slave", "initiator", "target", "producer", "consumer", "tx", "rx"}


def parse_interface_port(port: PortInfo) -> tuple[str, str] | None:
    """Extract the concrete interface type and optional modport from parser metadata."""
    match = _INTERFACE_TYPE.fullmatch(port.data_type)
    return (match[1], match[2] or "") if match else None


def _bindings_at(project: Project, *refs: str) -> list[InterfaceBinding]:
    return [
        binding for binding in project.interface_bindings.values()
        if binding.source in refs or binding.destination in refs
    ]


def validate_interface_connection(
    project: Project, source: str, destination: str, *, replace_existing: bool = False,
) -> ValidationResult:
    from .connection_engine import ValidationResult

    endpoints = []
    for ref in (source, destination):
        port = project.get_endpoint(ref)
        if port is None:
            return ValidationResult(False, "UNKNOWN_ENDPOINT", "Unknown Endpoint", f"{ref!r} does not exist")
        metadata = parse_interface_port(port)
        if metadata is None:
            return ValidationResult(
                False, "NOT_INTERFACE_PORT", "Invalid Interface Port", f"{ref} has no concrete interface type",
            )
        endpoints.append(metadata)

    if source == destination or (source.startswith("TOP:") and destination.startswith("TOP:")):
        return ValidationResult(
            False, "INVALID_INTERFACE_ENDPOINTS", "Invalid Interface Connection",
            "Connect two distinct ports, including at least one instance port",
        )
    (source_type, source_modport), (destination_type, destination_modport) = endpoints
    if source_type != destination_type:
        return ValidationResult(
            False, "INTERFACE_TYPE_MISMATCH", "Interface Type Mismatch",
            f"{source} uses {source_type} but {destination} uses {destination_type}",
        )
    role = source_modport.casefold()
    if role in _EXCLUSIVE_ROLES and role == destination_modport.casefold():
        return ValidationResult(
            False, "MODPORT_CONFLICT", "Modport Conflict",
            f"{source} and {destination} both use the {role} modport role",
        )
    if not replace_existing and (bindings := _bindings_at(project, source, destination)):
        binding = bindings[0]
        endpoint = source if source in (binding.source, binding.destination) else destination
        return ValidationResult(
            False, "ALREADY_CONNECTED", "Interface Already Bound",
            f"{endpoint} already has an interface binding",
        )
    return ValidationResult(True)


def connect_interface(
    project: Project, source: str, destination: str, *, instance_name: str = "", replace_existing: bool = False,
) -> InterfaceBinding:
    from .connection_engine import ConnectionValidationError

    verdict = validate_interface_connection(project, source, destination, replace_existing=replace_existing)
    if not verdict.ok:
        raise ConnectionValidationError(verdict)

    interface_type, source_modport = parse_interface_port(project.get_endpoint(source))
    _, destination_modport = parse_interface_port(project.get_endpoint(destination))
    replaced = {binding.binding_id for binding in _bindings_at(project, source, destination)}
    top_ref = next((ref for ref in (source, destination) if ref.startswith("TOP:")), None)
    if top_ref is not None:
        port_name = parse_endpoint_ref(top_ref)[2]
        if instance_name and instance_name != port_name:
            raise ValueError(f"Top-level interface binding must use port name {port_name!r}")
        instance_name = port_name
    else:
        reserved_names = {
            binding.instance_name for binding in project.interface_bindings.values() if binding.binding_id not in replaced
        }
        reserved_names.update(parameter.name for parameter in project.top_parameters)

        def available(name):
            return name not in reserved_names and is_scope_name_available(project, name)

        if instance_name:
            if not available(instance_name):
                raise ValueError(f"Invalid or unavailable interface instance name: {instance_name!r}")
        else:
            base = sanitize_identifier(f"u_{interface_type}")
            instance_name = next(name for name in (f"{base}_{index}" for index in count()) if available(name))

    binding = InterfaceBinding(
        uuid4().hex, interface_type, instance_name, source, destination, source_modport, destination_modport,
    )
    with project.transaction("Connect interface"):
        for binding_id in replaced:
            del project.interface_bindings[binding_id]
        project.interface_bindings[binding.binding_id] = binding
    return binding


def disconnect_interface(project: Project, binding_id: str) -> InterfaceBinding | None:
    with project.transaction("Disconnect interface"):
        return project.interface_bindings.pop(binding_id, None)
