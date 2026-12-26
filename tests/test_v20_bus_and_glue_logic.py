import json

import pytest

from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.bus_connect import BusWidthMismatch, apply_bus_connection, plan_bus_connection
from rtl_studio.core.connection_engine import ConnectionValidationError
from rtl_studio.core.models import ConcatBinding, ConnectionStatus, ModuleDefinition, PortInfo, WidthMapping
from rtl_studio.core.project import Project
from rtl_studio.generator.verilator import run_verilator_lint
from rtl_studio.generator.wrapper_gen import GenerationOptions, WrapperGenerator
from rtl_studio.parser.slang_parser import parse_files


def _add_instance(project, name, ports):
    project.modules[name] = ModuleDefinition(name, ports=[PortInfo(*port) for port in ports])
    return project.add_instance(name, name)


def _load_rtl(tmp_path, source, instances):
    path = tmp_path / "components.v"
    path.write_text(source, encoding="utf-8")
    project = Project()
    project.modules.update(parse_files([path]).modules)
    for module, instance in instances:
        project.add_instance(module, instance)
    return project


def _lint(project, code, language):
    args = ("--language", "1364-2001") if language == "verilog" else ()
    result = run_verilator_lint(project, code, language=language, extra_args=args)
    assert result.available and result.exit_code == 0, (result.version, result.stderr or result.message)


@pytest.mark.parametrize(("peripheral", "addr_width"), [("u_timer", 8), ("u_dma", 16)])
def test_apb_bus_plan_orients_both_directions_and_reports_address_width(peripheral, addr_width):
    project = Project()
    signals = [
        ("paddr", "output", 8), ("psel", "output", 1), ("penable", "output", 1),
        ("pwrite", "output", 1), ("pwdata", "output", 32), ("prdata", "input", 32),
        ("pready", "input", 1), ("pslverr", "input", 1),
    ]
    master = _add_instance(project, "u_apb_xbar", [
        (f"M2_{name}", direction, width) for name, direction, width in signals
    ] + [("M2_pprot", "output", 3)])
    slave = _add_instance(project, peripheral, [
        (f"apb_s_{name}", "output" if direction == "input" else "input", addr_width if name == "paddr" else width)
        for name, direction, width in signals
    ])
    source = [f"{master.instance_name}.{port.port_name}" for port in master.resolved_ports]
    target = [f"{slave.instance_name}.{port.port_name}" for port in slave.resolved_ports]
    snapshot = project.to_dict()

    plan = plan_bus_connection(project, source, target)
    assert plan == plan_bus_connection(project, source[::-1], target[::-1])
    assert project.to_dict() == snapshot
    assert {(match.source, match.target) for match in plan.matched} == {
        (left, right) if direction == "output" else (right, left)
        for left, right, (name, direction, _) in zip(source, target, signals)
        if name != "paddr" or addr_width == 8
    }
    assert plan.unmatched == ["u_apb_xbar.M2_pprot"]
    if addr_width == 16:
        assert plan.width_mismatches == [BusWidthMismatch(
            "u_apb_xbar.M2_paddr", "u_dma.apb_s_paddr", 8, 16,
            [WidthMapping.EXTEND_ZERO, WidthMapping.EXTEND_SIGN, WidthMapping.EXTEND_CUSTOM],
        )]
    else:
        assert plan.width_mismatches == []
    connections = apply_bus_connection(project, plan)
    assert list(project.connections.values()) == connections
    assert project.undo() == "Connect bus bundles"
    assert project.to_dict() == snapshot


def test_bus_plan_matches_top_and_axi_channels_and_rolls_back_a_stale_batch():
    project = Project()
    project.add_top_port("m_axi4_aw_addr", "input", width=16)
    project.add_top_port("m_axi4_b_ready", "input")
    project.add_top_port("m_axi4_b_valid", "output")
    sink = _add_instance(project, "u_target", [
        ("s0_axi_awaddr", "input", 16), ("s0_axi_bready", "input", 1), ("s0_axi_bvalid", "output", 1),
    ])
    source = [f"TOP:{name}" for name in project.top_ports]
    target = [f"u_target.{port.port_name}" for port in sink.resolved_ports]
    plan = plan_bus_connection(project, source, target)
    assert len(plan.matched) == 3
    assert (plan.matched[-1].source, plan.matched[-1].target) == (target[-1], source[-1])
    assert plan.unmatched == []

    alternate = project.add_top_port("alternate", "input")
    original = project.connection_engine.connect(f"TOP:{alternate.port_name}", target[1])
    before = project.to_dict()
    with pytest.raises(ConnectionValidationError, match="Multiple Drivers"):
        apply_bus_connection(project, plan)
    assert project.to_dict() == before
    replacing = plan_bus_connection(project, source, target, replace_existing=True)
    assert replacing == plan
    assert len(apply_bus_connection(project, replacing, replace_existing=True)) == 3
    assert original.conn_id not in project.connections


@pytest.mark.parametrize(("driver", "receiver"), [
    ("sram_wdata", "mem_wdata"), ("fifo_wren", "wr_en"), ("sys_clk", "pclk"), ("sys_rst_n", "presetn"),
])
def test_bus_plan_matches_common_signal_stems(driver, receiver):
    project = Project()
    _add_instance(project, "u_source", [(driver, "output", 1)])
    _add_instance(project, "u_target", [(receiver, "input", 1)])
    plan = plan_bus_connection(project, [f"u_source.{driver}"], [f"u_target.{receiver}"])
    assert len(plan.matched) == 1
    assert not plan.width_mismatches and not plan.unmatched


@pytest.mark.parametrize("language", ["verilog", "sv"])
def test_invert_drives_instance_and_top_ports_and_lints(tmp_path, language):
    project = _load_rtl(tmp_path, """
        module reset_source(output rst_n);
            assign rst_n = 1'b1;
        endmodule
        module peripheral(input rst);
        endmodule
    """, [("reset_source", "u_reset"), ("peripheral", "u_peripheral")])
    project.add_top_port("top_reset", "output")
    engine = project.connection_engine
    engine.connect("u_reset.rst_n", "TOP:top_reset", invert=True)
    engine.connect("u_reset.rst_n", "u_peripheral.rst", invert=True)

    loaded = Project.from_dict(project.to_dict())
    assert all(conn.invert for conn in loaded.connections.values())
    code = WrapperGenerator.generate(loaded, GenerationOptions(language=language))
    assert ".rst (~top_reset_2)" in code
    assert "assign top_reset = ~top_reset_2;" in code
    assert ".rst_n (top_reset_2)" in code
    _lint(loaded, code, language)


def test_inout_inversion_is_rejected_and_legacy_connections_default_to_normal():
    project = Project()
    _add_instance(project, "u_pad", [("pad", "inout", 1)])
    project.add_top_port("line", "inout")
    engine = project.connection_engine
    with pytest.raises(ConnectionValidationError, match="cannot be inverted"):
        engine.connect("TOP:line", "u_pad.pad", invert=True)
    assert project.connections == project.nets == {}
    connection = engine.connect("TOP:line", "u_pad.pad")
    data = project.to_dict()
    del data["connections"][0]["invert"]
    del data["concats"]
    legacy = Project.from_dict(data)
    assert legacy.concats == {}
    assert legacy.connections[connection.conn_id].invert is False


@pytest.mark.parametrize("language", ["verilog", "sv"])
def test_concatenation_combines_sources_in_order_and_lints(tmp_path, language):
    project = _load_rtl(tmp_path, """
        module dma(output dma_irq);
            assign dma_irq = 1'b1;
        endmodule
        module uart(output uart_irq);
            assign uart_irq = 1'b0;
        endmodule
        module controller(input [1:0] irq);
        endmodule
    """, [("dma", "u_dma"), ("uart", "u_uart"), ("controller", "u_ctrl")])
    project.add_top_port("irq_vector", "output", width=2)
    project.add_top_port("raw_irq", "output")
    engine = project.connection_engine
    engine.connect("u_dma.dma_irq", "TOP:raw_irq")
    sources = ["u_dma.dma_irq", "u_uart.uart_irq"]
    top_binding = engine.set_concat("TOP:irq_vector", sources, comment="DMA is the most significant bit")
    engine.set_concat("u_ctrl.irq", sources)
    assert project.undo() == "Set concatenation"
    assert list(project.concats) == ["TOP:irq_vector"]
    assert project.redo() == "Set concatenation"
    saved = project.save(tmp_path / "concat.rtlis")
    assert json.loads(saved.read_text())["concats"]["TOP:irq_vector"] == top_binding.to_dict()
    loaded = Project.load(saved)
    assert loaded.concats == project.concats
    assert not DrcChecker.run(loaded).findings

    code = WrapperGenerator.generate(loaded, GenerationOptions(language=language))
    assert "assign irq_vector = {raw_irq, uart_irq};" in code
    assert ".irq ({raw_irq, uart_irq})" in code
    assert code.count("uart_irq;") == 1
    _lint(loaded, code, language)


def test_concat_validation_conflicts_and_top_endpoint_edits():
    project = Project()
    project.add_top_port("first", "input")
    project.add_top_port("second", "input")
    project.add_top_port("pair", "output", width=2)
    _add_instance(project, "u_sink", [("data", "input", 2)])
    engine = project.connection_engine
    with pytest.raises(ConnectionValidationError, match="requires 2"):
        engine.set_concat("TOP:pair", ["TOP:first"])
    with pytest.raises(ConnectionValidationError, match="cannot be a concatenation source"):
        engine.set_concat("u_sink.data", ["TOP:pair"])
    engine.set_concat("TOP:pair", ["TOP:first", "TOP:second"])
    engine.set_concat("u_sink.data", ["TOP:first", "TOP:second"])
    with pytest.raises(ValueError, match="already has a driver"):
        engine.set_tie_off("u_sink.data", "2'b0")
    with pytest.raises(ConnectionValidationError, match="already has a concatenation"):
        engine.connect("TOP:first", "u_sink.data", WidthMapping.EXTEND_ZERO)
    engine.connect("TOP:first", "u_sink.data", WidthMapping.EXTEND_ZERO, replace_existing=True)
    assert "u_sink.data" not in project.concats

    project.edit_top_port("first", "msb", width=2)
    assert project.concats["TOP:pair"].sources == ["TOP:msb", "TOP:second"]
    assert any(finding.rule_id == "WIDTH_MISMATCH" and finding.endpoint == "TOP:pair"
               for finding in DrcChecker.run(project).findings)
    project.remove_top_port("second")
    assert project.concats == {}


def test_instance_net_rename_and_parameter_update_preserve_graph_references(tmp_path):
    project = _load_rtl(tmp_path, """
        module source #(parameter WIDTH = 2)(input gate_in, output [WIDTH-1:0] data, output irq);
            assign data = {WIDTH{gate_in}};
            assign irq = gate_in;
        endmodule
        module sink(input [1:0] data_in, input [1:0] flags);
        endmodule
    """, [("source", "u_before"), ("sink", "u_sink")])
    project.instance_packages["u_before"] = "ip_source"
    project.add_top_port("other_irq", "input")
    project.add_top_port("occupied", "output")
    engine = project.connection_engine
    connection = engine.connect("u_before.data", "u_sink.data_in")
    engine.set_tie_off("u_before.gate_in", "1'b1")
    engine.set_concat("u_sink.flags", ["u_before.irq", "TOP:other_irq"])
    project.add_waiver("TOP_PORT_UNUSED", "u_before", "irq", "Externally observed")

    project.rename_instance("u_before", "u_source")
    project.rename_instance("u_sink", "u_receiver")
    assert project.instance_packages == {"u_source": "ip_source"}
    assert project.tie_offs == {"u_source.gate_in": "1'b1"}
    assert project.waivers["TOP_PORT_UNUSED|u_source|irq"].reason == "Externally observed"
    assert (connection.source, connection.destination) == ("u_source.data", "u_receiver.data_in")
    assert project.concats == {
        "u_receiver.flags": ConcatBinding("u_receiver.flags", ["u_source.irq", "TOP:other_irq"]),
    }
    net = engine.rename_net("data", "data_wire")
    assert (net.driver, net.sinks) == ("u_source.data", ["u_receiver.data_in"])
    assert project.nets[connection.net_id].net_name == "data_wire"
    for invalid_name in ("occupied", "module", "u_receiver"):
        with pytest.raises(ValueError, match="Invalid or unavailable net name"):
            engine.rename_net(connection.net_id, invalid_name)

    instance = project.update_instance_params("u_source", {"WIDTH": "4"})
    assert instance.parameter_overrides == {"WIDTH": "4"}
    assert project.get_endpoint("u_source.data").width == project.nets[connection.net_id].width == 4
    assert project.connections[connection.conn_id].status == ConnectionStatus.STALE
    assert project.undo() == "Update instance parameters"
    assert project.connections[connection.conn_id].status == ConnectionStatus.OK
    assert Project.from_dict(project.to_dict()).instance_packages == project.instance_packages
    project.remove_instance("u_source")
    assert not project.concats and not project.connections and not project.instance_packages
