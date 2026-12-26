"""Regression tests for the playable v2.3 + v2.4 all-features showcase demo."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from rtl_studio.checker.cdc import analyze_clock_domains
from rtl_studio.checker.drc import DrcChecker
from rtl_studio.generator.review_pack import ReviewPackOptions, build_review_pack
from rtl_studio.generator.verilator import run_verilator_lint, verilator_version
from rtl_studio.generator.wrapper_gen import GenerationOptions, WrapperGenerator
from rtl_studio.parser.ipxact import parse_ipxact_file
from rtl_studio.parser.sync_diff import compute_ip_sync_diff
from rtl_studio.server.protocol import build_canvas_state
from rtl_studio.server.rpc_server import _dispatch
from rtl_studio.server.yaml_spec import dump_stitch_yaml, load_stitch_yaml, render_wrapper

DEMO_DIR = Path(__file__).resolve().parents[1] / "examples" / "v24_showcase_demo"
SPEC_PATH = DEMO_DIR / "soc_showcase_top.soc.yaml"
WRAPPER_PATH = DEMO_DIR / "soc_showcase_top.sv"
IPXACT_PATH = DEMO_DIR / "ipxact" / "ext_timer_1685_2014.xml"


def test_v24_showcase_demo_canvas_state_regions_interfaces_cdc_and_conventions() -> None:
    loaded = load_stitch_yaml(SPEC_PATH)
    assert loaded.lossless is True
    assert loaded.parse_warnings == []

    project = loaded.project
    drc = DrcChecker.run(project)
    assert drc.error_count == 0
    assert drc.warning_count == 1  # Live unwaived CDC crossing warning

    state = build_canvas_state(loaded, drc)

    # 2 collapsible subsystem regions
    assert state["regions"] == [
        {"id": "reg_core_dma", "label": "Core / DMA Subsystem", "nodeIds": ["u_cpu", "u_dma"]},
        {"id": "reg_slow_peri", "label": "Slow Peripheral Subsystem", "nodeIds": ["u_uart", "u_spi"]},
    ]

    # 4 IP instances with expected regions and dual clock domains
    ip_nodes = {node["id"]: node for node in state["nodes"] if node["kind"] == "ip"}
    assert set(ip_nodes) == {"u_cpu", "u_dma", "u_uart", "u_spi"}
    assert ip_nodes["u_cpu"]["regionId"] == "reg_core_dma"
    assert ip_nodes["u_dma"]["regionId"] == "reg_core_dma"
    assert ip_nodes["u_uart"]["regionId"] == "reg_slow_peri"
    assert ip_nodes["u_spi"]["regionId"] == "reg_slow_peri"
    assert ip_nodes["u_cpu"]["clockDomains"] == ["clk_fast"]
    assert ip_nodes["u_dma"]["clockDomains"] == ["clk_fast"]
    assert ip_nodes["u_uart"]["clockDomains"] == ["clk_slow"]
    assert ip_nodes["u_spi"]["clockDomains"] == ["clk_slow"]
    assert all(not node["hasError"] for node in ip_nodes.values())

    # 2 first-class SV interface bindings (apb_if, axis_if)
    sv_if_edges = [edge for edge in state["edges"] if edge.get("signalKind") == "sv_interface"]
    assert len(sv_if_edges) == 2
    assert {(edge["interfaceType"], edge["sourceEndpoint"], edge["targetEndpoint"]) for edge in sv_if_edges} == {
        ("apb_if", "u_cpu.m_apb", "u_dma.s_apb"),
        ("axis_if", "u_dma.m_axis", "u_uart.s_axis"),
    }

    # >= 1 live CDC crossing (clk_fast -> clk_slow) on u_cpu.data_fast -> u_uart.rx_cmd
    cdc = analyze_clock_domains(project)
    assert len(cdc.crossings) >= 1
    assert any(
        c.source_endpoint == "u_cpu.data_fast"
        and c.target_endpoint == "u_uart.rx_cmd"
        and c.source_domain == "clk_fast"
        and c.target_domain == "clk_slow"
        for c in cdc.crossings
    )
    cdc_edges = [edge for edge in state["edges"] if edge.get("cdcCrossing")]
    assert len(cdc_edges) >= 1
    assert cdc_edges[0]["cdcCrossing"]["sourceDomain"] == "clk_fast"
    assert cdc_edges[0]["cdcCrossing"]["targetDomain"] == "clk_slow"

    # 1 tie-off (u_cpu.test_mode = 1'b0) and 1 intentional NC (u_uart.rx_ovf)
    assert project.tie_offs == {"u_cpu.test_mode": "1'b0"}
    pins = {pin["endpoint"]: pin for node in state["nodes"] for grp in node["busGroups"] for pin in grp["pins"]}
    assert pins["u_cpu.test_mode"]["tieOff"] == "1'b0"
    assert pins["u_uart.rx_ovf"]["isFloating"] is True

    # Custom private bus_templates (RING_CMD) and team naming conventions preserved
    conventions = state["teamConventions"]
    assert len(conventions["busTemplates"]) == 1
    assert conventions["busTemplates"][0]["name"] == "RING_CMD"
    assert conventions["busTemplates"][0]["display_name"] == "Ring Command Bus"
    assert conventions["naming"] is not None
    assert conventions["naming"]["company"] == "Acme SoC Labs"
    assert conventions["naming"]["author"] == "SoC Integration Team"
    assert conventions["naming"]["signal_prefix"] == "w_"


def test_v24_showcase_demo_wrapper_sync_and_verilator_5050_wall(tmp_path: Path) -> None:
    loaded = load_stitch_yaml(SPEC_PATH)
    drc = DrcChecker.run(loaded.project)

    # Checked-in soc_showcase_top.sv must be 100% synchronized with WrapperGenerator / render_wrapper
    rendered = render_wrapper(loaded.project, report=drc, preview=False)
    generated = WrapperGenerator.generate(
        loaded.project, GenerationOptions.from_project(loaded.project), drc,
    )
    generated_norm = re.sub(r"^// Generated   : .*\n", "", generated, flags=re.MULTILINE)
    assert rendered == generated_norm
    assert WRAPPER_PATH.read_text(encoding="utf-8") == rendered

    # YAML round-trip must preserve the exact generated wrapper
    rt_dir = tmp_path / "roundtrip"
    shutil.copytree(DEMO_DIR, rt_dir)
    rt_spec = rt_dir / "roundtrip.soc.yaml"
    rt_spec.write_text(dump_stitch_yaml(loaded.project, base_dir=DEMO_DIR), encoding="utf-8")
    rt_loaded = load_stitch_yaml(rt_spec)
    assert render_wrapper(rt_loaded.project, preview=False) == rendered

    # Real Verilator 5.050 --lint-only -Wall must pass with exit code 0 and 0 warnings
    version = verilator_version()
    assert re.search(r"\b5\.050\b", version), f"Expected Verilator 5.050, found {version!r}"

    lint = run_verilator_lint(loaded.project, rendered, language="sv", extra_args=("-Wall",))
    assert lint.available is True
    assert lint.passed is True
    assert lint.exit_code == 0
    assert lint.stderr == "", lint.stderr

    verilator_bin = shutil.which("verilator")
    assert verilator_bin is not None
    rtl_files = [str(Path(path)) for path in loaded.project.ordered_rtl_files()]
    direct = subprocess.run(
        [verilator_bin, "--lint-only", "-Wall", "--top-module", "soc_showcase_top", *rtl_files, str(WRAPPER_PATH)],
        capture_output=True, text=True, timeout=60,
    )
    assert direct.returncode == 0, direct.stderr + direct.stdout
    assert direct.stderr == "", direct.stderr


def test_v24_showcase_demo_ipxact_1685_2014_parse_and_rpc_import(tmp_path: Path) -> None:
    component = parse_ipxact_file(IPXACT_PATH)
    assert component.schema_version == "1685-2014"
    assert component.vlnv.as_id() == "acme.soc:peri:ext_timer:1.0"
    assert component.model_name == "ext_timer"
    assert component.parameters == {"CNT_WIDTH": "32"}
    assert component.warnings == []

    ports_by_name = {port.port_name: port for port in component.ports}
    assert {"clk", "rst_n", "timer_irq", "timer_cnt", "s_apb_paddr", "s_apb_psel", "s_apb_prdata"} <= set(ports_by_name)
    assert ports_by_name["timer_cnt"].width == 32

    assert len(component.bus_interfaces) == 1
    apb_bus = component.bus_interfaces[0]
    assert apb_bus.name == "s_apb"
    assert apb_bus.mode == "slave"
    assert apb_bus.bus_type.name == "APB"
    assert apb_bus.port_maps["PADDR"] == "s_apb_paddr"
    assert apb_bus.port_maps["PRDATA"] == "s_apb_prdata"
    assert len(apb_bus.port_maps) == 8

    # Verify Explorer right-click import path (project.importIpxact) on an isolated copy
    copy_dir = tmp_path / "demo_ipxact"
    shutil.copytree(DEMO_DIR, copy_dir)
    resp = _dispatch({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "project.importIpxact",
        "params": {
            "filePath": str(copy_dir / "soc_showcase_top.soc.yaml"),
            "xmlPath": str(copy_dir / "ipxact" / "ext_timer_1685_2014.xml"),
            "place": True,
        },
    })
    assert resp is not None and "error" not in resp, resp
    assert resp["result"]["vlnv"] == "acme.soc:peri:ext_timer:1.0"
    assert resp["result"]["portCount"] == len(component.ports)


def test_v24_showcase_demo_sync_diff_uart_v1_to_v2_in_tmp_copy(tmp_path: Path) -> None:
    copy_dir = tmp_path / "demo_sync"
    shutil.copytree(DEMO_DIR, copy_dir)

    # Confirm v1 backup matches active uart_peri.sv verbatim
    assert (copy_dir / "rtl" / "uart_peri.sv").read_text(encoding="utf-8") == (
        copy_dir / "rtl" / "uart_peri_v1_backup.sv"
    ).read_text(encoding="utf-8")

    loaded = load_stitch_yaml(copy_dir / "soc_showcase_top.soc.yaml")
    shutil.copyfile(copy_dir / "rtl" / "uart_peri_v2_upgrade.sv", copy_dir / "rtl" / "uart_peri.sv")

    report = compute_ip_sync_diff(loaded.project)
    assert report.has_changes is True
    assert "uart_peri" in report.module_diffs
    assert "u_uart" in report.instance_diffs

    diff = report.instance_diffs["u_uart"]
    assert {port["portName"] for port in diff.added_ports} == {"rx_ready", "tx_valid"}
    assert [port["portName"] for port in diff.removed_ports] == ["tx_en"]
    assert diff.width_changed_ports == [
        {"portName": "rx_cmd", "oldWidth": 8, "newWidth": 16, "oldRange": "[7:0]", "newRange": "[15:0]"},
    ]
    assert any(
        item["oldPort"] == "tx_en" and item["newPort"] == "tx_valid"
        for item in diff.suggested_renames
    )
    assert any(
        item["source"] == "u_uart.tx_en" and item["reason"] == "removed_port"
        for item in diff.affected_connections
    )
    assert any(
        item["destination"] == "u_uart.rx_cmd" and item["reason"] == "width_changed"
        for item in diff.affected_connections
    )


def test_v24_showcase_demo_review_pack_zh_solid_wires_and_tie_label() -> None:
    loaded = load_stitch_yaml(SPEC_PATH)
    result = build_review_pack(
        loaded.project,
        ReviewPackOptions(lang="zh", revision="v2.4.0", generated_at="2026-12-26T12:00:00Z"),
    )

    summary = result.summary
    assert summary["top_module"] == "soc_showcase_top"
    assert summary["instance_count"] == 4
    assert summary["sv_interface_count"] == 2
    assert summary["tie_off_count"] == 1
    assert summary["intentional_nc_count"] == 1
    assert summary["drc_errors"] == 0
    assert summary["cdc_crossings"] == 1
    assert summary["signoff_status"] == "WARNING"

    assert "Tie 值" in result.markdown
    assert "Tie 值" in result.html
    assert "Tie 值" in result.svg
    assert "绑值" not in result.markdown
    assert "绑值" not in result.html
    assert "绑值" not in result.svg
    assert "⊘ NC" in result.svg
    assert "stroke-dasharray" not in result.svg
    assert "Core / DMA Subsystem" in result.markdown
    assert "Slow Peripheral Subsystem" in result.markdown
    assert "apb_if" in result.markdown
    assert "axis_if" in result.markdown
