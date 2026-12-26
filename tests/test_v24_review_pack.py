"""Comprehensive tests for SoC Composer v2.4 Design Review Pack exporter."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from rtl_studio.core.models import ModuleDefinition, PortInfo, ProjectSettings
from rtl_studio.core.project import Project
from rtl_studio.core.sv_interface import connect_interface
from rtl_studio.generator.review_pack import (
    SEMANTIC_COLORS,
    ReviewPackOptions,
    ReviewPackResult,
    build_review_pack,
    write_review_pack,
)
from rtl_studio.server.yaml_spec import load_stitch_yaml

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
FIXED_TS = "2026-12-26T12:00:00Z"


def _place(project: Project, module: str, name: str, *ports: tuple) -> None:
    project.modules[module] = ModuleDefinition(module, ports=[PortInfo(*p) for p in ports])
    project.add_instance(module, name)


def _assert_no_external_resources(html_doc: str) -> None:
    assert html_doc.lstrip().startswith("<!DOCTYPE html>")
    assert not re.search(r"<script\b[^>]*\bsrc\s*=", html_doc, re.IGNORECASE)
    assert not re.search(r"<link\b[^>]*\bhref\s*=", html_doc, re.IGNORECASE)
    assert "http://" not in html_doc
    assert "https://" not in html_doc
    assert "@media print" in html_doc
    assert "break-inside: avoid" in html_doc


def _assert_valid_solid_svg(svg: str) -> ET.Element:
    assert "stroke-dasharray" not in svg
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    return root


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_subsys_demo_review_pack_en_and_zh(lang: str) -> None:
    project = load_stitch_yaml(EXAMPLES / "subsys_demo" / "peri_subsys_top.stitch.yaml").project
    opts = ReviewPackOptions(
        lang=lang,
        author="SoC Arch Team",
        revision="v2.4",
        generated_at=FIXED_TS,
    )
    result = build_review_pack(project, opts)
    assert isinstance(result, ReviewPackResult)

    # KPI & sign-off verification
    s = result.summary
    assert s["top_module"] == "peri_subsys_top"
    assert s["language"] == "SystemVerilog"
    assert s["signoff_status"] == "PASS"
    assert s["instance_count"] == 6
    assert s["top_port_count"] == 19
    assert s["top_inputs"] == 9
    assert s["top_outputs"] == 9
    assert s["top_inouts"] == 1
    assert s["net_count"] == 51
    assert s["tie_off_count"] == 1
    assert s["intentional_nc_count"] == 1
    assert s["drc_errors"] == 0
    assert s["drc_warnings"] == 0
    assert s["drc_waived"] == 1
    assert s["cdc_crossings"] == 0
    assert s["unconnected_count"] == 0

    # All 7 sections in Markdown & HTML
    for sec_num in range(1, 8):
        assert f"## {sec_num}." in result.markdown
        assert f"<h2>{sec_num}." in result.html

    # Exact content checks: instances, parameter overrides, tie values, NC, DRC waiver
    for inst_name in ("u_clk_rst", "u_apb_xbar", "u_dma", "u_uart", "u_spi", "u_sram"):
        assert inst_name in result.markdown
        assert inst_name in result.html
    for port_name in project.top_ports:
        assert f"`{port_name}`" in result.markdown
        assert f"<code>{port_name}</code>" in result.html
    assert "CLKS_PER_BIT=8" in result.markdown
    assert "u_sram.test_en" in result.markdown
    assert "1'b0" in result.markdown
    assert "u_uart.rx_overrun" in result.markdown
    assert "Intentional NC" in result.markdown
    assert "FLOATING_OUTPUT" in result.markdown
    assert "./peri_subsys_top_architecture.svg" in result.markdown
    assert '<div class="diagram-frame"><svg' in result.html

    # Standalone HTML & Solid SVG invariants
    _assert_no_external_resources(result.html)
    _assert_valid_solid_svg(result.svg)
    assert "TIE:1&#x27;b0" in result.svg or "TIE:1'b0" in result.svg
    assert "⊘ NC" in result.svg
    for color in SEMANTIC_COLORS.values():
        assert color in result.svg

    # Chinese terminology invariant
    if lang == "zh":
        assert "Tie 值" in result.markdown
        assert "Tie 值" in result.html
        assert "Tie 值" in result.svg
        assert "绑值" not in result.markdown
        assert "绑值" not in result.html
        assert "绑值" not in result.svg


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_acceptance_example_review_pack_warnings_and_checklist(lang: str) -> None:
    project = load_stitch_yaml(EXAMPLES / "acceptance_example" / "soc_top.stitch.yaml").project
    result = build_review_pack(project, ReviewPackOptions(lang=lang, generated_at=FIXED_TS))

    s = result.summary
    assert s["top_module"] == "acceptance_top"
    assert s["language"] == "Verilog"
    assert s["signoff_status"] == "WARNING"
    assert s["instance_count"] == 7
    assert s["top_port_count"] == 23
    assert s["tie_off_count"] == 3
    assert s["intentional_nc_count"] == 0
    assert s["drc_errors"] == 0
    assert s["drc_warnings"] == 3
    assert s["unconnected_count"] == 3

    # Verify all 3 tie values appear
    for ep in ("u_fifo.wr_en", "u_fifo.rd_en", "u_fifo.din"):
        assert ep in result.markdown
        assert ep in result.html

    # Verify Section 7 checklist items for non-tied, non-NC floating outputs
    for ep in ("u_fifo.dout", "u_fifo.empty", "u_fifo.full"):
        assert f"- [ ] `{ep}`" in result.markdown
        assert f"<code>{ep}</code>" in result.html

    _assert_no_external_resources(result.html)
    _assert_valid_solid_svg(result.svg)
    if lang == "zh":
        assert "Tie 值" in result.markdown
        assert "Tie 值" in result.html
        assert "绑值" not in result.markdown
        assert "绑值" not in result.html
        assert "绑值" not in result.svg


def test_acceptance_example_rtlis_project_loader() -> None:
    project = Project.load(EXAMPLES / "acceptance_example" / "acceptance_example.rtlis")
    result = build_review_pack(project, ReviewPackOptions(generated_at=FIXED_TS))
    assert result.summary["instance_count"] == len(project.instances)
    assert result.summary["top_port_count"] == len(project.top_ports)
    _assert_no_external_resources(result.html)
    _assert_valid_solid_svg(result.svg)


def test_html_and_svg_escape_xss_payloads() -> None:
    xss = '<script>alert(1)</script> & "quote"'
    project = Project("xss_test", settings=ProjectSettings(top_module_name="safe_top"))
    _place(project, "mod_a", "u_a", ("clk", "INPUT", 1), ("din", "INPUT", 8), ("dout", "OUTPUT", 8))
    project.add_top_port("clk", "INPUT", width=1, description=xss)
    project.add_top_port("data_in", "INPUT", width=8, description="<b>bold</b>")
    project.add_top_port("data_out", "OUTPUT", width=8)
    project.connection_engine.connect("TOP:clk", "u_a.clk")
    project.connection_engine.connect("TOP:data_in", "u_a.din")
    project.connection_engine.connect("u_a.dout", "TOP:data_out")
    project.regions = [{"id": "reg_xss", "label": xss, "nodes": ["u_a"]}]

    result = build_review_pack(
        project,
        ReviewPackOptions(
            title=f"Review {xss}",
            author=xss,
            generated_at=FIXED_TS,
        ),
    )

    assert "<script>alert(1)</script>" not in result.html
    assert "<script>alert(1)</script>" not in result.svg
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in result.html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in result.svg
    assert "&lt;b&gt;bold&lt;/b&gt;" in result.html
    _assert_no_external_resources(result.html)
    _assert_valid_solid_svg(result.svg)


def test_signoff_status_transitions_pass_warning_blocked() -> None:
    # 1. Clean single-clock project -> PASS
    clean = Project("clean_soc", settings=ProjectSettings(top_module_name="clean_soc"))
    _place(clean, "dma", "u_dma", ("aclk", "INPUT", 1), ("data", "OUTPUT", 8))
    _place(clean, "uart", "u_uart", ("sys_clk", "INPUT", 1), ("rx", "INPUT", 8))
    clean.add_top_port("clk_fast", "INPUT")
    clean.connection_engine.connect("TOP:clk_fast", "u_dma.aclk")
    clean.connection_engine.connect("TOP:clk_fast", "u_uart.sys_clk")
    clean.connection_engine.connect("u_dma.data", "u_uart.rx")

    res_clean = build_review_pack(clean, ReviewPackOptions(generated_at=FIXED_TS))
    assert res_clean.summary["signoff_status"] == "PASS"
    assert res_clean.summary["drc_errors"] == 0
    assert res_clean.summary["drc_warnings"] == 0
    assert res_clean.summary["cdc_crossings"] == 0
    assert "signoff-PASS" in res_clean.html

    # 2. Dual-clock CDC crossing (0 DRC errors, 1 unwaived CDC warning) -> WARNING
    cdc_proj = Project("cdc_soc", settings=ProjectSettings(top_module_name="cdc_soc"))
    _place(cdc_proj, "dma", "u_dma", ("aclk", "INPUT", 1), ("data", "OUTPUT", 8))
    _place(cdc_proj, "uart", "u_uart", ("sys_clk", "INPUT", 1), ("rx", "INPUT", 8))
    cdc_proj.add_top_port("clk_fast", "INPUT")
    cdc_proj.add_top_port("clk_slow", "INPUT")
    cdc_proj.connection_engine.connect("TOP:clk_fast", "u_dma.aclk")
    cdc_proj.connection_engine.connect("TOP:clk_slow", "u_uart.sys_clk")
    cdc_proj.connection_engine.connect("u_dma.data", "u_uart.rx")

    res_cdc = build_review_pack(cdc_proj, ReviewPackOptions(generated_at=FIXED_TS))
    assert res_cdc.summary["signoff_status"] == "WARNING"
    assert res_cdc.summary["drc_errors"] == 0
    assert res_cdc.summary["cdc_crossings"] == 1
    assert res_cdc.summary["cdc_unwaived"] == 1
    assert "CDC_CROSSING" in res_cdc.markdown
    assert "clk_fast → clk_slow" in res_cdc.markdown
    assert "signoff-WARNING" in res_cdc.html

    # 3. Waiving the CDC crossing restores PASS
    cdc_proj.add_waiver("CDC_CROSSING", "u_uart", "rx", reason="Verified 2-FF sync inside UART")
    res_waived = build_review_pack(cdc_proj, ReviewPackOptions(generated_at=FIXED_TS))
    assert res_waived.summary["signoff_status"] == "PASS"
    assert res_waived.summary["cdc_crossings"] == 1
    assert res_waived.summary["cdc_unwaived"] == 0
    assert res_waived.summary["drc_waived"] == 1

    # 4. Unconnected instance input (DRC ERROR) -> BLOCKED
    blocked = Project("broken_soc", settings=ProjectSettings(top_module_name="broken_soc"))
    _place(blocked, "uart", "u_uart", ("sys_clk", "INPUT", 1), ("rx", "INPUT", 8))
    blocked.add_top_port("clk_sys", "INPUT")
    blocked.connection_engine.connect("TOP:clk_sys", "u_uart.sys_clk")

    res_blocked = build_review_pack(blocked, ReviewPackOptions(generated_at=FIXED_TS))
    assert res_blocked.summary["signoff_status"] == "BLOCKED"
    assert res_blocked.summary["drc_errors"] >= 1
    assert "UNCONNECTED_INPUT" in res_blocked.markdown
    assert "- [ ] `u_uart.rx`" in res_blocked.markdown
    assert "signoff-BLOCKED" in res_blocked.html


def test_include_drc_and_include_cdc_flags() -> None:
    proj = Project("cdc_toggle", settings=ProjectSettings(top_module_name="cdc_toggle"))
    _place(proj, "dma", "u_dma", ("aclk", "INPUT", 1), ("data", "OUTPUT", 1))
    _place(proj, "uart", "u_uart", ("sys_clk", "INPUT", 1), ("rx", "INPUT", 1), ("extra_in", "INPUT", 1))
    proj.add_top_port("clk_fast", "INPUT")
    proj.add_top_port("clk_slow", "INPUT")
    proj.connection_engine.connect("TOP:clk_fast", "u_dma.aclk")
    proj.connection_engine.connect("TOP:clk_slow", "u_uart.sys_clk")
    proj.connection_engine.connect("u_dma.data", "u_uart.rx")

    # DRC only (no CDC) -> BLOCKED due to UNCONNECTED_INPUT, 0 CDC crossings reported
    drc_only = build_review_pack(proj, ReviewPackOptions(include_drc=True, include_cdc=False, generated_at=FIXED_TS))
    assert drc_only.summary["drc_errors"] == 1
    assert drc_only.summary["cdc_crossings"] == 0
    assert "CDC_CROSSING" not in drc_only.markdown
    assert "UNCONNECTED_INPUT" in drc_only.markdown

    # CDC only (no DRC) -> WARNING due to CDC_CROSSING, 0 DRC errors
    cdc_only = build_review_pack(proj, ReviewPackOptions(include_drc=False, include_cdc=True, generated_at=FIXED_TS))
    assert cdc_only.summary["drc_errors"] == 0
    assert cdc_only.summary["cdc_crossings"] == 1
    assert cdc_only.summary["signoff_status"] == "WARNING"
    assert "CDC_CROSSING" in cdc_only.markdown
    assert "UNCONNECTED_INPUT" not in cdc_only.markdown

    # Neither -> PASS with audit disabled note
    neither = build_review_pack(proj, ReviewPackOptions(include_drc=False, include_cdc=False, generated_at=FIXED_TS))
    assert neither.summary["signoff_status"] == "PASS"
    assert neither.summary["drc_errors"] == 0
    assert neither.summary["cdc_crossings"] == 0


def test_sv_interfaces_regions_and_custom_canvas_svg() -> None:
    proj = Project("sv_soc", settings=ProjectSettings(top_module_name="sv_soc", wrapper_language="sv"))
    proj.modules["bus_master"] = ModuleDefinition("bus_master", ports=[
        PortInfo("apb", "inout", data_type="interface:apb_if.master", type_status="UNSUPPORTED_INTERFACE"),
    ])
    proj.modules["bus_slave"] = ModuleDefinition("bus_slave", ports=[
        PortInfo("apb", "inout", data_type="interface:apb_if.slave", type_status="UNSUPPORTED_INTERFACE"),
    ])
    proj.add_instance("bus_master", "u_master")
    proj.add_instance("bus_slave", "u_slave")
    connect_interface(proj, "u_master.apb", "u_slave.apb")
    proj.regions = [{"id": "peri", "label": "Peripheral Fabric", "nodes": ["u_master", "u_slave"]}]

    # Fallback SVG includes SV interface wire (#4f46e5) and region label, ZERO dashed lines
    res = build_review_pack(proj, ReviewPackOptions(generated_at=FIXED_TS))
    assert res.summary["sv_interface_count"] == 1
    assert "apb_if" in res.markdown
    assert "u_apb_if_0" in res.markdown
    assert "master ↔ slave" in res.markdown
    assert "Peripheral Fabric" in res.markdown
    assert "Peripheral Fabric" in res.html
    _assert_valid_solid_svg(res.svg)
    assert SEMANTIC_COLORS["sv_interface"] in res.svg
    assert "Peripheral Fabric" in res.svg

    # Custom canvas_svg override is preserved
    custom_svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><rect width="100" height="50" fill="#fff"/></svg>'
    res_custom = build_review_pack(proj, ReviewPackOptions(canvas_svg=custom_svg, generated_at=FIXED_TS))
    assert res_custom.svg == custom_svg
    assert '<div class="diagram-frame"><svg viewBox="0 0 100 50">' in res_custom.html
    _assert_no_external_resources(res_custom.html)


def test_write_review_pack_creates_files_and_is_deterministic(tmp_path: Path) -> None:
    project = load_stitch_yaml(EXAMPLES / "subsys_demo" / "peri_subsys_top.stitch.yaml").project
    opts = ReviewPackOptions(lang="zh", revision="v2.4.0", generated_at=FIXED_TS)

    paths = write_review_pack(project, tmp_path / "out", opts)
    assert set(paths.keys()) == {"markdown", "html", "svg"}
    assert paths["markdown"].name == "peri_subsys_top_review_pack.md"
    assert paths["html"].name == "peri_subsys_top_review_pack.html"
    assert paths["svg"].name == "peri_subsys_top_architecture.svg"

    expected = build_review_pack(project, opts)
    assert paths["markdown"].read_text(encoding="utf-8") == expected.markdown
    assert paths["html"].read_text(encoding="utf-8") == expected.html
    assert paths["svg"].read_text(encoding="utf-8") == expected.svg

    # Determinism check
    second = build_review_pack(project, opts)
    assert second == expected


def test_empty_project_review_pack() -> None:
    empty = Project("empty_proj", settings=ProjectSettings(top_module_name="empty_top"))
    res = build_review_pack(empty, ReviewPackOptions(generated_at=FIXED_TS))
    assert res.summary["signoff_status"] == "PASS"
    assert res.summary["instance_count"] == 0
    assert res.summary["top_port_count"] == 0
    _assert_no_external_resources(res.html)
    _assert_valid_solid_svg(res.svg)
