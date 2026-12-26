import json
import re
import shutil
import subprocess

import pytest

from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.connection_engine import ConnectionValidationError
from rtl_studio.core.models import InterfaceBinding, ModuleDefinition, PortInfo, ProjectSettings
from rtl_studio.core.project import Project
from rtl_studio.core.sv_interface import (
    connect_interface, disconnect_interface, parse_interface_port, validate_interface_connection,
)
from rtl_studio.generator.verilator import run_verilator_lint
from rtl_studio.generator.wrapper_gen import DrcBlockedError, GenerationOptions, WrapperGenerator
from rtl_studio.parser.slang_parser import parse_files


def interface_instance(project, name, data_type):
    project.modules[name] = ModuleDefinition(name, ports=[
        PortInfo("bus", "inout", data_type=data_type, type_status="UNSUPPORTED_INTERFACE"),
    ])
    project.add_instance(name, name)
    return f"{name}.bus"


@pytest.mark.parametrize(("interface", "source_role", "destination_role"), [
    ("apb_if", "master", "slave"),
    ("sensor_if", "producer", "consumer"),
    ("axi_if", "initiator", "target"),
    ("stream_if", "tx", "rx"),
    ("apb_if", "", "slave"),
])
def test_compatible_interface_ports(interface, source_role, destination_role):
    project = Project()
    source_type = f"interface:{interface}.{source_role}" if source_role else f"interface:{interface}"
    source = interface_instance(project, "source", source_type)
    destination = interface_instance(project, "destination", f"interface:{interface}.{destination_role}")
    assert parse_interface_port(project.get_endpoint(source)) == (interface, source_role)
    assert validate_interface_connection(project, source, destination).ok
    binding = project.connection_engine.connect_interface(source, destination)
    assert binding == InterfaceBinding(
        binding.binding_id, interface, f"u_{interface}_0", source, destination, source_role, destination_role,
    )
    assert not project.nets
    assert not project.connections
    if not source_role:
        wrapper = WrapperGenerator.generate(project, GenerationOptions(language="sv", emit_header=False))
        assert ".bus (u_apb_if_0)" in wrapper
        assert ".bus (u_apb_if_0.slave)" in wrapper


@pytest.mark.parametrize(("source_type", "destination_type", "error_code"), [
    ("apb_if.master", "axi_if.slave", "INTERFACE_TYPE_MISMATCH"),
    ("apb_if.master", "apb_if.master", "MODPORT_CONFLICT"),
    ("apb_if.slave", "apb_if.slave", "MODPORT_CONFLICT"),
    ("sensor_if.producer", "sensor_if.producer", "MODPORT_CONFLICT"),
    ("sensor_if.consumer", "sensor_if.consumer", "MODPORT_CONFLICT"),
])
def test_incompatible_interface_ports(source_type, destination_type, error_code):
    project = Project()
    source = interface_instance(project, "source", f"interface:{source_type}")
    destination = interface_instance(project, "destination", f"interface:{destination_type}")
    assert validate_interface_connection(project, source, destination).error_code == error_code
    with pytest.raises(ConnectionValidationError) as caught:
        project.connection_engine.connect_interface(source, destination)
    assert caught.value.result.error_code == error_code
    assert not project.interface_bindings


def test_interface_replacement_and_disconnect_are_atomic():
    project = Project()
    a = interface_instance(project, "a", "interface:apb_if.master")
    b = interface_instance(project, "b", "interface:apb_if.slave")
    c = interface_instance(project, "c", "interface:apb_if.master")
    d = interface_instance(project, "d", "interface:apb_if.slave")
    x = interface_instance(project, "x", "interface:axi_if.slave")
    logic = project.add_top_port("logic_port", "inout")
    assert parse_interface_port(logic) is None
    assert validate_interface_connection(project, a, "TOP:logic_port").error_code == "NOT_INTERFACE_PORT"
    assert validate_interface_connection(project, a, "missing.bus").error_code == "UNKNOWN_ENDPOINT"
    assert not validate_interface_connection(project, a, a).ok

    first = connect_interface(project, a, b)
    second = connect_interface(project, c, d)
    assert second.instance_name == "u_apb_if_1"
    before = project.to_dict()
    assert validate_interface_connection(project, d, a).error_code == "ALREADY_CONNECTED"
    with pytest.raises(ConnectionValidationError, match="Mismatch"):
        connect_interface(project, a, x, replace_existing=True)
    for name in ("bad-name", "module", "b", "logic_port"):
        with pytest.raises(ValueError, match="Invalid or unavailable interface instance name"):
            connect_interface(project, a, d, instance_name=name, replace_existing=True)
    assert project.to_dict() == before

    replacement = connect_interface(project, a, d, instance_name=first.instance_name, replace_existing=True)
    assert project.interface_bindings == {replacement.binding_id: replacement}
    assert project.undo() == "Connect interface"
    assert project.to_dict() == before
    assert project.redo() == "Connect interface"
    assert project.connection_engine.disconnect_interface(replacement.binding_id) == replacement
    assert disconnect_interface(project, replacement.binding_id) is None
    assert not project.interface_bindings
    assert project.undo() == "Disconnect interface"
    assert project.interface_bindings == {replacement.binding_id: replacement}


def test_interface_binding_project_round_trip_and_instance_edits(tmp_path):
    project = Project()
    source = interface_instance(project, "source", "interface:sensor_if.producer")
    destination = interface_instance(project, "destination", "interface:sensor_if.consumer")
    old_data = project.to_dict()
    old_data.pop("interface_bindings")
    assert not Project.from_dict(old_data).interface_bindings

    with project.transaction("Configure sensor interface"):
        binding = connect_interface(project, source, destination, instance_name="sensor_link")
        binding.params["WIDTH"] = "8"
    assert InterfaceBinding.from_dict(binding.to_dict()) == binding
    data = project.to_dict()
    assert Project.from_dict(json.loads(json.dumps(data))).to_dict() == data
    assert Project.load(project.save(tmp_path / "sensors.json")).interface_bindings == project.interface_bindings

    project.rename_instance("source", "new_source")
    assert project.interface_bindings[binding.binding_id].source == "new_source.bus"
    assert project.undo() == "Rename instance"
    assert project.to_dict() == data
    assert project.redo() == "Rename instance"
    renamed = project.to_dict()
    project.remove_instance("destination")
    assert not project.interface_bindings
    assert project.undo() == "Remove instance"
    assert project.to_dict() == renamed
    assert project.redo() == "Remove instance"
    assert not project.interface_bindings


@pytest.fixture
def interface_rtl(tmp_path):
    path = tmp_path / "interface_rtl.sv"
    path.write_text(
        """
interface apb_if;
    logic [7:0] request, response;
    modport master (output request, input response);
    modport slave (input request, output response);
endinterface

interface sensor_if #(parameter int WIDTH = 4);
    logic [WIDTH-1:0] value;
    modport producer (output value);
    modport consumer (input value);
endinterface

module apb_master (
    input logic [7:0] stim,
    output logic [7:0] response,
    output logic [7:0] sensor_data,
    apb_if.master m_apb
);
    assign m_apb.request = stim;
    assign response = m_apb.response;
    assign sensor_data = stim ^ m_apb.response;
endmodule

module apb_slave (apb_if.slave s_apb);
    assign s_apb.response = s_apb.request + 8'd1;
endmodule

module sensor_source (input logic [7:0] data, sensor_if.producer m_sensor);
    assign m_sensor.value = data[$bits(m_sensor.value)-1:0];
endmodule

module sensor_sink (sensor_if.consumer s_sensor, output logic [7:0] result);
    assign result = 8'(s_sensor.value);
endmodule
""",
        encoding="utf-8",
    )
    return path


@pytest.fixture
def parsed_project(interface_rtl):
    project = Project(settings=ProjectSettings(
        top_module_name="interface_wrapper", wrapper_language="sv", rtl_files=[str(interface_rtl)],
        generator_options={"emit_header": False},
    ))
    project.modules = parse_files([interface_rtl]).modules
    return project


def test_systemverilog_wrapper_lint_and_simulation(parsed_project, interface_rtl, tmp_path):
    project = parsed_project
    for module in ("apb_master", "apb_slave", "sensor_source", "sensor_sink"):
        project.add_instance(module, f"u_{module}")
    project.add_top_port("stim", "input", width=8)
    project.add_top_port("response", "output", width=8)
    project.add_top_port("result", "output", width=8)
    engine = project.connection_engine
    engine.connect("TOP:stim", "u_apb_master.stim")
    engine.connect("u_apb_master.response", "TOP:response")
    engine.connect("u_sensor_sink.result", "TOP:result")
    engine.connect_interface("u_apb_master.m_apb", "u_apb_slave.s_apb")
    sensor = engine.connect_interface("u_sensor_source.m_sensor", "u_sensor_sink.s_sensor")
    sensor.params["WIDTH"] = "8"

    with pytest.raises(DrcBlockedError) as caught:
        WrapperGenerator.generate(project)
    assert {finding.endpoint for finding in caught.value.report.findings} == {"u_apb_master.sensor_data", "u_sensor_source.data"}
    engine.connect("u_apb_master.sensor_data", "u_sensor_source.data")
    wrapper = WrapperGenerator.generate(project, drc_report=DrcChecker.run(project))
    assert wrapper.index("logic [7:0] sensor_data;") < wrapper.index("apb_if u_apb_if_0 ();")
    assert "sensor_if #(\n        .WIDTH (8)\n    ) u_sensor_if_0 ();" in wrapper
    for port, expression in {
        "m_apb": "u_apb_if_0.master", "s_apb": "u_apb_if_0.slave",
        "m_sensor": "u_sensor_if_0.producer", "s_sensor": "u_sensor_if_0.consumer",
    }.items():
        assert re.search(rf"\.{port}\s+\({re.escape(expression)}\)", wrapper)
    with pytest.raises(ValueError, match=r"^SystemVerilog interface bindings require SystemVerilog \(\.sv\) wrapper language$"):
        WrapperGenerator.generate(project, GenerationOptions(language="verilog", force=True))

    lint = run_verilator_lint(project, wrapper, language="sv")
    assert lint.passed, lint.stderr or lint.message
    wrapper_path = tmp_path / "interface_wrapper.sv"
    wrapper_path.write_text(wrapper, encoding="utf-8")
    testbench = tmp_path / "tb.sv"
    testbench.write_text(
        """
module tb;
    logic [7:0] stim, response, result;
    interface_wrapper dut (.*);
    initial begin
        stim = 8'h7f;
        #1;
        if (response !== 8'h80 || result !== 8'hff)
            $fatal(1, "APB response %h, sensor value %h", response, result);
        stim = 8'h3c;
        #1;
        if (response !== 8'h3d || result !== 8'h01)
            $fatal(1, "APB response %h, sensor value %h", response, result);
        $display("INTERFACE TEST PASSED");
        $finish;
    end
endmodule
""",
        encoding="utf-8",
    )
    build = subprocess.run(
        [lint.command[0], "--binary", "--timing", "--top-module", "tb", "-Werror-WIDTH",
         interface_rtl, wrapper_path, testbench],
        cwd=tmp_path, capture_output=True, text=True, timeout=120,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    simulation = subprocess.run(
        [tmp_path / "obj_dir" / "Vtb"], cwd=tmp_path, capture_output=True, text=True, timeout=15,
    )
    assert simulation.returncode == 0, simulation.stdout + simulation.stderr
    assert "INTERFACE TEST PASSED" in simulation.stdout


def test_top_interface_is_forwarded_and_tracks_port_edits(parsed_project, interface_rtl, tmp_path):
    project = parsed_project
    project.add_instance("sensor_sink", "u_sink")
    project.add_top_port("external_sensor", "inout", data_type="interface:sensor_if.producer")
    project.add_top_port("result", "output", width=8)
    project.connection_engine.connect("u_sink.result", "TOP:result")
    binding = connect_interface(project, "TOP:external_sensor", "u_sink.s_sensor")
    project.edit_top_port("external_sensor", "renamed")
    assert binding.source == "TOP:renamed"
    assert binding.instance_name == "renamed"
    wrapper = WrapperGenerator.generate(project, GenerationOptions(language="sv", ansi_style=False, emit_header=False))
    assert "sensor_if renamed;" in wrapper
    assert ".s_sensor (renamed.consumer)" in wrapper
    assert "sensor_if renamed ();" not in wrapper

    path = tmp_path / "top_interface.sv"
    path.write_text(
        wrapper + "\nmodule tb; sensor_if external_sensor (); logic [7:0] result;"
        " interface_wrapper dut (external_sensor, result); endmodule\n",
        encoding="utf-8",
    )
    verilator = shutil.which("verilator")
    assert verilator is not None
    lint = subprocess.run(
        [verilator, "--lint-only", "--top-module", "tb", interface_rtl, path],
        cwd=tmp_path, capture_output=True, text=True, timeout=30,
    )
    assert lint.returncode == 0, lint.stderr
    project.remove_top_port("renamed")
    assert not project.interface_bindings
    assert project.undo() == "Remove top port"
    assert project.interface_bindings[binding.binding_id].source == "TOP:renamed"
