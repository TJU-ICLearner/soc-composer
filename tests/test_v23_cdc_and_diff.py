from pathlib import Path

import pytest

from rtl_studio.checker.cdc import CdcCrossing, analyze_clock_domains
from rtl_studio.checker.drc import DrcChecker, DrcSeverity
from rtl_studio.core.models import ConnectionStatus, ModuleDefinition, PortInfo
from rtl_studio.core.project import Project
from rtl_studio.parser.slang_parser import parse_files
from rtl_studio.parser.sync_diff import apply_ip_sync_migrations, compute_ip_sync_diff
from rtl_studio.server.yaml_spec import load_stitch_yaml


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _place(project, module, name, *ports):
    project.modules[module] = ModuleDefinition(module, ports=[PortInfo(*port) for port in ports])
    project.add_instance(module, name)


def _subsystem(*, dual_clock):
    project = Project()
    _place(project, "dma", "u_dma", ("aclk", "INPUT", 1), ("data", "OUTPUT", 1), ("reset_out", "OUTPUT", 1))
    _place(project, "uart", "u_uart", ("sys_clk", "INPUT", 1), ("rx", "INPUT", 1), ("reset_n", "INPUT", 1))
    project.add_top_port("clk_fast", "INPUT")
    project.add_top_port("clk_slow", "INPUT")
    connect = project.connection_engine.connect
    connect("TOP:clk_fast", "u_dma.aclk")
    connect("TOP:clk_slow" if dual_clock else "TOP:clk_fast", "u_uart.sys_clk")
    connect("u_dma.reset_out", "u_uart.reset_n")
    return project


def _cdc_findings(project):
    return [finding for finding in DrcChecker.run(project).findings if finding.rule_id == "CDC_CROSSING"]


def test_cdc_single_clock_subsystem():
    project = _subsystem(dual_clock=False)
    project.connection_engine.connect("u_dma.data", "u_uart.rx")
    report = analyze_clock_domains(project)
    assert report.instance_domains == {"u_dma": ["clk_fast"], "u_uart": ["clk_fast"]}
    assert report.crossings == []
    assert _cdc_findings(project) == []


@pytest.mark.parametrize("example", [
    "acceptance_example/soc_top.stitch.yaml",
    "subsys_demo/peri_subsys_top.stitch.yaml",
    "multi_ip_import_demo/multi_ip_top.soc.yaml",
])
def test_cdc_reference_designs(example):
    project = load_stitch_yaml(EXAMPLES / example).project
    assert not analyze_clock_domains(project).crossings
    assert _cdc_findings(project) == []


def test_cdc_reports_connection_and_honors_scoped_waiver():
    project = _subsystem(dual_clock=True)
    connection = project.connection_engine.connect("u_dma.data", "u_uart.rx")
    net = project.nets[connection.net_id]
    assert analyze_clock_domains(project).crossings == [CdcCrossing(
        "u_dma.data", "u_uart.rx", "clk_fast", "clk_slow", net.net_id, net.net_name, connection.conn_id,
    )]
    assert not analyze_clock_domains(project, explicit_domains={"u_uart": "clk_fast"}).crossings

    finding, = _cdc_findings(project)
    assert (finding.severity, finding.instance, finding.port, finding.endpoint, finding.net) == (
        DrcSeverity.WARNING, "u_uart", "rx", "u_uart.rx", net.net_name,
    )
    assert finding.description == "Clock domain crossing (clk_fast -> clk_slow): Insert 2-FF synchronizer or Async FIFO"
    project.add_waiver("CDC_CROSSING", "u_uart", "rx", reason="Verified asynchronous handshake")
    waived, = _cdc_findings(project)
    assert waived.severity == DrcSeverity.WAIVED
    assert waived.original_severity == DrcSeverity.WARNING


@pytest.mark.parametrize(("module", "two_clocks"), [
    ("vendor_async_fifo", True),
    ("two_clock_buffer", True),
    ("sync2ff", False),
])
def test_cdc_skips_synchronization_and_dual_clock_cells(module, two_clocks):
    project = _subsystem(dual_clock=True)
    clocks = [("rd_clk", "INPUT", 1), ("wr_clk", "INPUT", 1)] if two_clocks else [("rd_clk", "INPUT", 1)]
    _place(project, module, "u_buffer", *clocks, ("din", "INPUT", 1), ("dout", "OUTPUT", 1))
    connect = project.connection_engine.connect
    connect("TOP:clk_slow", "u_buffer.rd_clk")
    if two_clocks:
        connect("TOP:clk_fast", "u_buffer.wr_clk")
    connect("u_dma.data", "u_buffer.din")
    connect("u_buffer.dout", "u_uart.rx")

    report = analyze_clock_domains(project)
    assert report.instance_domains["u_buffer"] == (["clk_fast", "clk_slow"] if two_clocks else ["clk_slow"])
    assert not report.crossings
    assert _cdc_findings(project) == []
    if two_clocks:
        assert not analyze_clock_domains(project, explicit_domains={"u_buffer": "clk_slow"}).crossings


def test_cdc_traces_clock_generator_outputs_and_concat_sources():
    project = Project()
    _place(project, "clk_gen", "u_clocks", ("sys_clk", "OUTPUT", 1), ("peri_clk", "OUTPUT", 1))
    _place(project, "dma", "u_dma", ("hclk", "INPUT", 1), ("data", "OUTPUT", 1), ("valid", "OUTPUT", 1))
    _place(project, "uart", "u_uart", ("pclk", "INPUT", 1), ("rx", "INPUT", 3))
    project.add_top_port("pad", "INPUT")
    project.connection_engine.connect("u_clocks.sys_clk", "u_dma.hclk")
    project.connection_engine.connect("u_clocks.peri_clk", "u_uart.pclk")
    project.connection_engine.set_concat("u_uart.rx", ["u_dma.data", "u_dma.valid", "TOP:pad"])

    report = analyze_clock_domains(project)
    assert report.instance_domains == {"u_clocks": [], "u_dma": ["clk_sys"], "u_uart": ["clk_peri"]}
    assert report.crossings == [CdcCrossing(
        "u_dma.data", "u_uart.rx", "clk_sys", "clk_peri", "", "", "concat:u_uart.rx",
    ), CdcCrossing(
        "u_dma.valid", "u_uart.rx", "clk_sys", "clk_peri", "", "", "concat:u_uart.rx",
    )]
    assert len(_cdc_findings(project)) == 2


def test_cdc_keeps_equal_clock_port_names_from_different_generators_separate():
    project = _subsystem(dual_clock=False)
    _place(project, "pll", "u_pll", ("clk_fast", "OUTPUT", 1))
    project.connection_engine.connect("u_pll.clk_fast", "u_uart.sys_clk", replace_existing=True)
    project.connection_engine.connect("u_dma.data", "u_uart.rx")
    crossing, = analyze_clock_domains(project).crossings
    assert (crossing.source_domain, crossing.target_domain) == ("TOP:clk_fast", "u_pll.clk_fast")


IP_BEFORE = """
module uart_ip(input logic [7:0] data, input logic retired, input logic mode,
               output logic tx_en, output logic tx_bit);
endmodule
"""
IP_AFTER = """
module uart_ip(input logic [15:0] data, input logic rx_ready, output logic mode,
               output logic tx_valid, output logic tx_bit);
endmodule
"""


@pytest.mark.parametrize("use_override", [False, True])
def test_ip_upgrade_preview_and_migration(tmp_path, use_override):
    source = tmp_path / "uart_ip.sv"
    source.write_text(IP_BEFORE, encoding="utf-8")
    project = Project()
    project.import_ip(source, auto_instantiate=True, instance_name="u_uart")
    for name, direction, width in (
        ("payload", "INPUT", 8), ("retired_en", "INPUT", 1), ("mode_sel", "INPUT", 1),
        ("tx", "OUTPUT", 1), ("tx_pair", "OUTPUT", 2),
    ):
        project.add_top_port(name, direction, width=width)
    connect = project.connection_engine.connect
    data = connect("TOP:payload", "u_uart.data")
    removed = connect("TOP:retired_en", "u_uart.retired")
    mode = connect("TOP:mode_sel", "u_uart.mode")
    renamed = connect("u_uart.tx_en", "TOP:tx")
    project.connection_engine.set_concat("TOP:tx_pair", ["u_uart.tx_en", "u_uart.tx_bit"])
    project.add_waiver("EXAMPLE", "u_uart", "tx_en", reason="Port-specific review")

    before = project.to_dict()
    if not use_override:
        source.write_text(IP_AFTER, encoding="utf-8")
    report = compute_ip_sync_diff(project, file_overrides={str(source): IP_AFTER} if use_override else None)
    assert report.has_changes
    assert project.to_dict() == before
    assert source.read_text(encoding="utf-8") == (IP_BEFORE if use_override else IP_AFTER)
    assert set(report.module_diffs) == {"uart_ip"}
    assert set(report.instance_diffs) == {"u_uart"}
    expected_affected = [
        {"connId": removed.conn_id, "source": "TOP:retired_en", "destination": "u_uart.retired", "reason": "removed_port"},
        {"connId": renamed.conn_id, "source": "u_uart.tx_en", "destination": "TOP:tx", "reason": "removed_port"},
        {"connId": "concat:TOP:tx_pair", "source": "u_uart.tx_en", "destination": "TOP:tx_pair", "reason": "removed_port"},
        {"connId": data.conn_id, "source": "TOP:payload", "destination": "u_uart.data", "reason": "width_changed"},
        {"connId": mode.conn_id, "source": "TOP:mode_sel", "destination": "u_uart.mode", "reason": "direction_changed"},
    ]
    for diff in (report.module_diffs["uart_ip"], report.instance_diffs["u_uart"]):
        assert diff.added_ports == [
            {"portName": "rx_ready", "direction": "INPUT", "width": 1, "range": ""},
            {"portName": "tx_valid", "direction": "OUTPUT", "width": 1, "range": ""},
        ]
        assert diff.removed_ports == [
            {"portName": "retired", "direction": "INPUT", "width": 1, "range": ""},
            {"portName": "tx_en", "direction": "OUTPUT", "width": 1, "range": ""},
        ]
        assert diff.width_changed_ports == [
            {"portName": "data", "oldWidth": 8, "newWidth": 16, "oldRange": "[7:0]", "newRange": "[15:0]"},
        ]
        assert diff.direction_changed_ports == [{"portName": "mode", "oldDirection": "INPUT", "newDirection": "OUTPUT"}]
        assert diff.affected_connections == expected_affected
        assert diff.suggested_renames == [{"oldPort": "tx_en", "newPort": "tx_valid", "confidence": 0.7}]

    with pytest.raises(ValueError, match="Invalid IP port rename"):
        apply_ip_sync_migrations(project, report, accept_renames=[("u_uart.retired", "u_uart.tx_valid")])
    assert project.to_dict() == before

    summary = apply_ip_sync_migrations(project, report, accept_renames=[("u_uart.tx_en", "u_uart.tx_valid")])
    assert summary == {
        "updated_modules": 1, "updated_instances": 1, "renamed_connections": 1,
        "removed_concats": 0, "stale_connections": 3,
    }
    assert [port.port_name for port in project.modules["uart_ip"].ports] == [
        "data", "rx_ready", "mode", "tx_valid", "tx_bit",
    ]
    assert project.modules["uart_ip"].source_file == str(source.resolve())
    assert set(project.source_fingerprints) == {str(source.resolve())}
    assert project.get_endpoint("u_uart.data").width == 16
    assert renamed.source == "u_uart.tx_valid"
    assert renamed.status == ConnectionStatus.OK
    assert project.nets[renamed.net_id].driver == "u_uart.tx_valid"
    assert project.concats["TOP:tx_pair"].sources == ["u_uart.tx_valid", "u_uart.tx_bit"]
    assert project.find_waiver("EXAMPLE", "u_uart", "tx_valid").reason == "Port-specific review"
    assert {data.status, removed.status, mode.status} == {ConnectionStatus.STALE}
    assert "does not exist" in removed.status_message
    assert not any(apply_ip_sync_migrations(project, report, accept_renames=[("tx_en", "tx_valid")]).values())
    assert not compute_ip_sync_diff(
        project, file_overrides={str(source): IP_AFTER} if use_override else None,
    ).has_changes


def test_ip_sync_elaborates_overrides_and_cleans_removed_concat(tmp_path):
    source = tmp_path / "ip.sv"
    source.write_text(
        "module dev #(parameter W = 8)(output logic [W-1:0] data, output logic flag); endmodule",
        encoding="utf-8",
    )
    project = Project()
    project.modules.update(parse_files([source]).modules)
    project.add_instance("dev", "u_dev", {"W": "12"})
    project.add_top_port("out", "OUTPUT", width=13)
    project.connection_engine.set_concat("TOP:out", ["u_dev.data", "u_dev.flag"])

    report = compute_ip_sync_diff(project, file_overrides={
        str(source): "module dev #(parameter W = 8)(output logic [2*W-1:0] data); endmodule",
    })
    assert report.module_diffs["dev"].width_changed_ports[0]["newWidth"] == 16
    assert report.instance_diffs["u_dev"].width_changed_ports == [
        {"portName": "data", "oldWidth": 12, "newWidth": 24, "oldRange": "[11:0]", "newRange": "[23:0]"},
    ]
    assert apply_ip_sync_migrations(project, report)["removed_concats"] == 1
    assert project.get_endpoint("u_dev.data").width == 24
    assert project.concats == {}


def test_ip_sync_overrides_nested_headers_in_the_package_context(tmp_path):
    source = tmp_path / "dev.sv"
    includes = tmp_path / "include"
    includes.mkdir()
    (includes / "config.svh").write_text('`include "width.svh"\n', encoding="utf-8")
    widths = includes / "width.svh"
    widths.write_text("`define WIDTH 8\n", encoding="utf-8")
    source.write_text(
        '`include "include/config.svh"\nmodule dev(input logic [`WIDTH-1:0] data); endmodule\n',
        encoding="utf-8",
    )
    project = Project()
    project.import_ip(source, auto_instantiate=True)

    assert not compute_ip_sync_diff(project, file_overrides={str(widths): widths.read_text(encoding="utf-8")}).has_changes
    diff = compute_ip_sync_diff(project, file_overrides={str(widths): "`define WIDTH 16\n"})
    assert diff.instance_diffs["u_dev"].width_changed_ports == [
        {"portName": "data", "oldWidth": 8, "newWidth": 16, "oldRange": "[7:0]", "newRange": "[15:0]"},
    ]
    apply_ip_sync_migrations(project, diff)
    assert project.get_endpoint("u_dev.data").width == 16
    assert widths.read_text(encoding="utf-8") == "`define WIDTH 8\n"
