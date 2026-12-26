"""Tests for Stage C-7: custom bus protocol templates and team naming/header conventions."""

from __future__ import annotations

import re
import shutil
import subprocess

from rtl_studio.core.bus_connect import apply_bus_connection, plan_bus_connection
from rtl_studio.core.bus_templates import (
    BusMemberTemplate,
    BusProtocolTemplate,
    NamingConvention,
    TeamConventions,
    format_net_name,
    match_port_to_template,
    render_header,
)
from rtl_studio.core.models import ModuleDefinition, PortInfo, ProjectSettings
from rtl_studio.core.project import Project
from rtl_studio.core.smart_wiring import apply_wiring_plan, detect_bus_groups, plan_bus_bundle_match
from rtl_studio.core.stitch_plan import StitchPlanError, apply_stitch, plan_stitch
from rtl_studio.generator.verilator import run_verilator_lint
from rtl_studio.generator.wrapper_gen import GenerationOptions, WrapperGenerator
from rtl_studio.parser.slang_parser import parse_files
import pytest


def _dma_cmd_template() -> BusProtocolTemplate:
    return BusProtocolTemplate(
        name="DMA_CMD",
        display_name="DMA Command Channel",
        signal_class="bus_ctrl",
        color_hex="#14B8A6",
        master_prefixes=["m_dma_cmd_", "m_dma_"],
        slave_prefixes=["s_dma_cmd_", "s_dma_"],
        members=[
            BusMemberTemplate("cmd_valid", ["valid", "vld"], "out", required=True, width_hint=1),
            BusMemberTemplate("cmd_ready", ["ready", "rdy"], "in", required=True, width_hint=1),
            BusMemberTemplate("cmd_addr", ["addr"], "out", required=True, width_hint=32),
            BusMemberTemplate("cmd_len", ["len"], "out", required=False, width_hint=16),
            BusMemberTemplate("cmd_resp", ["resp"], "in", required=False, width_hint=2),
        ],
        min_match_members=2,
    )


def _npu_ring_template() -> BusProtocolTemplate:
    return BusProtocolTemplate(
        name="NPU_RING",
        display_name="NPU Ring Interconnect",
        signal_class="bus_data",
        color_hex="#6366F1",
        master_prefixes=["tx_ring_", "m_ring_"],
        slave_prefixes=["rx_ring_", "s_ring_"],
        members=[
            BusMemberTemplate("flit_valid", ["vld"], "out", required=True, width_hint=1),
            BusMemberTemplate("flit_credit", ["crd"], "in", required=True, width_hint=1),
            BusMemberTemplate("flit_payload", ["pld"], "out", required=True, width_hint=64),
            BusMemberTemplate("flit_sideband", ["sb"], "inout", required=False, width_hint=4),
        ],
        min_match_members=2,
    )


def _add_inst(project: Project, mod_name: str, inst_name: str, *ports: tuple[str, str, int]) -> None:
    if mod_name not in project.modules:
        project.modules[mod_name] = ModuleDefinition(
            mod_name,
            ports=[PortInfo(name, direction, width, declaration_order=i) for i, (name, direction, width) in enumerate(ports)],
        )
    project.add_instance(mod_name, inst_name)


def test_dataclasses_round_trip_and_validation():
    dma = _dma_cmd_template()
    naming = NamingConvention(
        net_template="{bus}_{role}",
        header_template="Copyright (c) 2026 {company}\nAuthor: {author}\nTop: {top_name} ({hdl_lang}) {tool_version} {date}",
        author="SoC Team",
        company="Acme Semi",
        indent_spaces=2,
        port_align=True,
        signal_prefix="w_",
    )
    conventions = TeamConventions(bus_templates=[dma, _npu_ring_template()], naming=naming)
    assert conventions.validate() == []

    serialized = conventions.to_dict()
    restored = TeamConventions.from_dict(serialized)
    assert restored == conventions
    assert restored.validate() == []
    assert BusMemberTemplate.from_dict(dma.members[0].to_dict()) == dma.members[0]
    assert BusProtocolTemplate.from_dict(dma.to_dict()) == dma
    assert NamingConvention.from_dict(naming.to_dict()) == naming


def test_validation_rejects_bad_templates_and_naming():
    bad_tpl = BusProtocolTemplate(
        name="",
        color_hex="not-a-hex",
        min_match_members=0,
        members=[
            BusMemberTemplate(role="cmd_valid", aliases=["vld"], direction_from_master="out", width_hint=-1),
            BusMemberTemplate(role="CMD_VALID", aliases=[""], direction_from_master="sideways", width_hint=True),
            BusMemberTemplate(role="other", aliases=["vld"], direction_from_master="in"),
        ],
    )
    errors = bad_tpl.validate()
    assert any("name" in err for err in errors)
    assert any("color_hex" in err for err in errors)
    assert any("min_match_members" in err for err in errors)
    assert any("duplicate member role" in err for err in errors)
    assert any("direction_from_master" in err for err in errors)
    assert any("width_hint" in err for err in errors)
    assert any("shared by roles" in err for err in errors)

    empty_members = BusProtocolTemplate(name="EMPTY", members=[], min_match_members=2)
    assert any("at least one member" in err for err in empty_members.validate())

    dup_team = TeamConventions(
        bus_templates=[_dma_cmd_template(), BusProtocolTemplate(name="dma_cmd", members=[BusMemberTemplate("a", [], "out")], min_match_members=1)],
        naming=NamingConvention(
            net_template="{src_inst}_{bad_field}",
            header_template="Broken {unknown_tag} {unclosed",
            indent_spaces=0,
            signal_prefix="9bad",
        ),
    )
    team_errors = dup_team.validate()
    assert any("duplicate bus template name" in err for err in team_errors)
    assert any("unknown placeholder '{bad_field}'" in err for err in team_errors)
    assert any("header_template" in err for err in team_errors)
    assert any("indent_spaces" in err for err in team_errors)
    assert any("signal_prefix" in err for err in team_errors)


def test_match_port_to_template_sides_aliases_and_neutral():
    templates = [_dma_cmd_template(), _npu_ring_template()]

    res_m = match_port_to_template("m_dma_cmd_valid_o", templates)
    assert res_m is not None
    assert (res_m[0].name, res_m[1], res_m[2], res_m[3]) == ("DMA_CMD", "m_dma", "cmd_valid", "master")

    res_s = match_port_to_template("s_dma_cmd_rdy_i", templates)
    assert res_s is not None
    assert (res_s[0].name, res_s[1], res_s[2], res_s[3]) == ("DMA_CMD", "s_dma_cmd", "cmd_ready", "slave")

    res_neutral = match_port_to_template("ch0_cmd_addr", templates)
    assert res_neutral is not None
    assert (res_neutral[0].name, res_neutral[1], res_neutral[2], res_neutral[3]) == ("DMA_CMD", "ch0", "cmd_addr", "neutral")

    res_ring = match_port_to_template("tx_ring0_flit_payload", templates)
    assert res_ring is not None
    assert (res_ring[0].name, res_ring[1], res_ring[2], res_ring[3]) == ("NPU_RING", "tx_ring0", "flit_payload", "master")

    assert match_port_to_template("unrelated_gpio_pin", templates) is None


def test_render_header_and_format_net_name_safety():
    naming = NamingConvention(
        net_template="{bus}_{role}",
        header_template="Copyright {company}\n// Author: {author}\n\n/* unsafe\nmodule evil();",
        author="Jane Doe",
        company="Silicon Labs",
        signal_prefix="w_",
    )
    header = render_header(naming, {"top_name": "soc_top", "hdl_lang": "SystemVerilog", "tool_version": "2.4.0", "date": "2026-12-26"})
    lines = header.splitlines()
    assert len(lines) == 5
    assert all(line.startswith("//") for line in lines)
    assert lines[0] == "// Copyright Silicon Labs"
    assert lines[1] == "// Author: Jane Doe"
    assert lines[2] == "//"
    assert lines[4] == "// module evil();"

    assert format_net_name(naming, bus="dma-cmd", role="cmd_valid") == "w_dma_cmd_cmd_valid"
    # Does not double-prefix if already prefixed
    assert format_net_name(naming, bus="w_dma", role="valid") == "w_dma_valid"
    # Sanitizes Verilog keywords and leading digits cleanly
    no_prefix = NamingConvention(net_template="{src_port}")
    assert format_net_name(no_prefix, src_port="module") == "n_module"
    assert format_net_name(no_prefix, src_port="123-bus!") == "n_123_bus"


def test_custom_dma_cmd_recognition_priority_and_matching():
    project = Project("custom_bus_demo")
    dma = _dma_cmd_template()
    _add_inst(
        project, "dma_ctrl", "u_dma",
        ("m_dma_cmd_valid", "output", 1),
        ("m_dma_cmd_ready", "input", 1),
        ("m_dma_cmd_addr", "output", 32),
        ("m_dma_cmd_len", "output", 16),
        ("m_dma_cmd_resp", "input", 2),
        # Also include a built-in APB bus to confirm built-in protocols still work alongside custom templates
        ("cfg_paddr", "output", 12),
        ("cfg_pwrite", "output", 1),
        ("cfg_psel", "output", 1),
    )
    _add_inst(
        project, "mem_subsys", "u_mem",
        ("s_dma_cmd_valid", "input", 1),
        ("s_dma_cmd_ready", "output", 1),
        ("s_dma_cmd_addr", "input", 32),
        ("s_dma_cmd_len", "input", 16),
        ("s_dma_cmd_resp", "output", 2),
        ("dev_paddr", "input", 12),
        ("dev_pwrite", "input", 1),
        ("dev_psel", "input", 1),
    )

    # Without custom templates, DMA_CMD is not recognized as DMA_CMD
    default_groups = detect_bus_groups(project)
    assert all(g["protocol"] != "DMA_CMD" for g in default_groups)

    # With custom templates, DMA_CMD claims all 5 signals (higher priority than generic valid-ready / sram)
    groups = detect_bus_groups(project, custom_templates=[dma])
    dma_groups = [g for g in groups if g["protocol"] == "DMA_CMD"]
    apb_groups = [g for g in groups if g["protocol"] == "apb"]
    assert len(dma_groups) == 2
    assert len(apb_groups) == 2
    assert {g["role"] for g in dma_groups} == {"master", "slave"}
    for g in dma_groups:
        assert len(g["ports"]) == 5
        assert g["custom"] is True
        assert g["displayName"] == "DMA Command Channel"
        assert g["signalClass"] == "bus_ctrl"
        assert g["colorHex"] == "#14B8A6"
        assert g["missing"] == []

    # Manual bus_connect matching
    src_ports = [f"u_dma.m_dma_{s}" for s in ("cmd_valid", "cmd_ready", "cmd_addr", "cmd_len", "cmd_resp")]
    dst_ports = [f"u_mem.s_dma_{s}" for s in ("cmd_valid", "cmd_ready", "cmd_addr", "cmd_len", "cmd_resp")]
    bus_plan = plan_bus_connection(project, src_ports, dst_ports, custom_templates=[dma])
    expected_pairs = {
        ("u_dma.m_dma_cmd_valid", "u_mem.s_dma_cmd_valid"),
        ("u_mem.s_dma_cmd_ready", "u_dma.m_dma_cmd_ready"),
        ("u_dma.m_dma_cmd_addr", "u_mem.s_dma_cmd_addr"),
        ("u_dma.m_dma_cmd_len", "u_mem.s_dma_cmd_len"),
        ("u_mem.s_dma_cmd_resp", "u_dma.m_dma_cmd_resp"),
    }
    assert {(m.source, m.target) for m in bus_plan.matched} == expected_pairs
    assert bus_plan.skipped_count == 0

    # Smart wiring bundle match
    bundle_plan = plan_bus_bundle_match(project, source_owner="u_dma", target_owner="u_mem", custom_templates=[dma])
    assert {(p.source, p.destination) for p in bundle_plan.proposals if p.valid} >= expected_pairs

    # Stitch plan by explicit groups
    ids = [g["interfaceId"] for g in dma_groups]
    stitch = plan_stitch(project, {"mode": "bus", "groups": ids}, custom_templates=[dma])
    assert stitch["planned"] == 5
    assert {(r["source"], r["target"]) for r in stitch["rows"] if r["checked"]} == expected_pairs

    # Auto-pickup via project.bus_templates & project.naming_convention (Wave 2 integration contract)
    naming = NamingConvention(net_template="{bus}_{role}", signal_prefix="w_")
    project.bus_templates = [dma]
    project.naming_convention = naming

    auto_groups = detect_bus_groups(project)
    assert len([g for g in auto_groups if g["protocol"] == "DMA_CMD"]) == 2

    auto_stitch = plan_stitch(project, {"mode": "bus", "groups": ids})
    assert auto_stitch["planned"] == 5
    assert all(row["netName"].startswith("w_DMA_CMD_cmd_") for row in auto_stitch["rows"])

    res = apply_stitch(project, auto_stitch, [{"id": row["id"]} for row in auto_stitch["rows"] if row["checked"]])
    assert res == {"applied": 5}
    net_names = {net.net_name for net in project.nets.values()}
    assert net_names == {
        "w_DMA_CMD_cmd_valid",
        "w_DMA_CMD_cmd_ready",
        "w_DMA_CMD_cmd_addr",
        "w_DMA_CMD_cmd_len",
        "w_DMA_CMD_cmd_resp",
    }
    assert project.undo() == "Apply stitch plan"
    assert not project.connections and not project.nets


def test_direction_checks_reject_master_to_master_and_slave_to_slave():
    project = Project("role_conflicts")
    ring = _npu_ring_template()
    # Two masters and two slaves (including inout member to test pure role conflict as well as direction conflict)
    for inst in ("u_m1", "u_m2"):
        _add_inst(
            project, f"ring_master_{inst}", inst,
            ("tx_ring_flit_valid", "output", 1),
            ("tx_ring_flit_credit", "input", 1),
            ("tx_ring_flit_payload", "output", 64),
            ("tx_ring_flit_sideband", "inout", 4),
        )
    for inst in ("u_s1", "u_s2"):
        _add_inst(
            project, f"ring_slave_{inst}", inst,
            ("rx_ring_flit_valid", "input", 1),
            ("rx_ring_flit_credit", "output", 1),
            ("rx_ring_flit_payload", "input", 64),
            ("rx_ring_flit_sideband", "inout", 4),
        )
    # Misconfigured instance with reversed direction relative to template
    _add_inst(
        project, "ring_bad", "u_bad",
        ("tx_ring_flit_valid", "output", 1),
        ("tx_ring_flit_credit", "output", 1),  # wrong: credit should be input on master
        ("tx_ring_flit_payload", "output", 64),
    )

    groups = {g["owner"]: g for g in detect_bus_groups(project, custom_templates=[ring])}
    assert groups["u_m1"]["role"] == "master"
    assert groups["u_m2"]["role"] == "master"
    assert groups["u_s1"]["role"] == "slave"
    assert groups["u_s2"]["role"] == "slave"
    assert groups["u_bad"]["role"] == "unknown"

    # Master -> Master rejected cleanly
    m2m = plan_bus_connection(project, groups["u_m1"]["ports"], groups["u_m2"]["ports"], custom_templates=[ring])
    assert not m2m.matched
    assert len(m2m.conflicts) == 4
    assert all("role conflict (master to master)" in c.reason.lower() for c in m2m.conflicts)

    # Slave -> Slave rejected cleanly
    s2s = plan_bus_connection(project, groups["u_s1"]["ports"], groups["u_s2"]["ports"], custom_templates=[ring])
    assert not s2s.matched
    assert len(s2s.conflicts) == 4
    assert all("role conflict (slave to slave)" in c.reason.lower() for c in s2s.conflicts)

    # Stitch plan blocks Slave -> Slave and refuses apply_stitch
    s2s_stitch = plan_stitch(
        project,
        {"mode": "bus", "groups": [groups["u_s1"]["interfaceId"], groups["u_s2"]["interfaceId"]]},
        custom_templates=[ring],
    )
    assert s2s_stitch["planned"] == 0
    assert len(s2s_stitch["issues"]) == 4
    with pytest.raises(StitchPlanError, match="Conflicting stitch selection"):
        apply_stitch(project, s2s_stitch, [{"id": s2s_stitch["rows"][0]["id"]}], custom_templates=[ring])

    # Master -> Slave connects cleanly (all 4 members including inout)
    m2s = plan_bus_connection(project, groups["u_m1"]["ports"], groups["u_s1"]["ports"], custom_templates=[ring])
    assert len(m2s.matched) == 4
    assert not m2s.conflicts
    assert m2s.skipped_count == 0


def test_wrapper_default_byte_identical_and_custom_naming_with_verilator(tmp_path):
    rtl_m = tmp_path / "dma_master.sv"
    rtl_m.write_text(
        "module dma_master (\n"
        "  input  logic        clk,\n"
        "  input  logic        rst_n,\n"
        "  output logic        m_dma_cmd_valid,\n"
        "  input  logic        m_dma_cmd_ready,\n"
        "  output logic [31:0] m_dma_cmd_addr,\n"
        "  output logic [15:0] m_dma_cmd_len,\n"
        "  input  logic [1:0]  m_dma_cmd_resp\n"
        ");\n"
        "  always_ff @(posedge clk or negedge rst_n) begin\n"
        "    if (!rst_n) begin\n"
        "      m_dma_cmd_valid <= 1'b0;\n"
        "      m_dma_cmd_addr  <= 32'd0;\n"
        "      m_dma_cmd_len   <= 16'd0;\n"
        "    end else begin\n"
        "      m_dma_cmd_valid <= m_dma_cmd_ready;\n"
        "      m_dma_cmd_addr  <= {30'd0, m_dma_cmd_resp};\n"
        "      m_dma_cmd_len   <= 16'd4;\n"
        "    end\n"
        "  end\n"
        "endmodule\n"
    )
    rtl_s = tmp_path / "dma_slave.sv"
    rtl_s.write_text(
        "module dma_slave (\n"
        "  input  logic        clk,\n"
        "  input  logic        rst_n,\n"
        "  input  logic        s_dma_cmd_valid,\n"
        "  output logic        s_dma_cmd_ready,\n"
        "  input  logic [31:0] s_dma_cmd_addr,\n"
        "  input  logic [15:0] s_dma_cmd_len,\n"
        "  output logic [1:0]  s_dma_cmd_resp,\n"
        "  output logic        done_o\n"
        ");\n"
        "  always_ff @(posedge clk or negedge rst_n) begin\n"
        "    if (!rst_n) begin\n"
        "      s_dma_cmd_ready <= 1'b0;\n"
        "      s_dma_cmd_resp  <= 2'd0;\n"
        "      done_o          <= 1'b0;\n"
        "    end else begin\n"
        "      s_dma_cmd_ready <= s_dma_cmd_valid;\n"
        "      s_dma_cmd_resp  <= s_dma_cmd_addr[1:0] ^ s_dma_cmd_len[1:0];\n"
        "      done_o          <= (^s_dma_cmd_addr) ^ (^s_dma_cmd_len) ^ s_dma_cmd_valid;\n"
        "    end\n"
        "  end\n"
        "endmodule\n"
    )

    dma = _dma_cmd_template()
    naming = NamingConvention(
        net_template="{bus}_{role}",
        header_template=(
            "============================================================\n"
            "Copyright (c) 2026 {company}\n"
            "Author      : {author}\n"
            "Top Module  : {top_name}\n"
            "Language    : {hdl_lang}\n"
            "Tool Version: {tool_version}\n"
            "Date        : {date}\n"
            "============================================================"
        ),
        author="IC Architecture Team",
        company="SoC Dynamics",
        indent_spaces=2,
        port_align=True,
        signal_prefix="w_",
    )

    settings = ProjectSettings(
        top_module_name="dma_subsys_top",
        wrapper_language="sv",
        rtl_files=[str(rtl_m), str(rtl_s)],
    )
    project = Project("DMA Subsystem", settings=settings)
    project.modules = parse_files([rtl_m, rtl_s]).modules
    project.add_instance("dma_master", "u_dma_m")
    project.add_instance("dma_slave", "u_dma_s")

    # Wire clk/rst and done_o to top ports
    project.add_top_port("clk", "input", width=1)
    project.add_top_port("rst_n", "input", width=1)
    project.add_top_port("done_o", "output", width=1)
    project.connection_engine.connect("TOP:clk", "u_dma_m.clk")
    project.connection_engine.connect("TOP:clk", "u_dma_s.clk")
    project.connection_engine.connect("TOP:rst_n", "u_dma_m.rst_n")
    project.connection_engine.connect("TOP:rst_n", "u_dma_s.rst_n")
    project.connection_engine.connect("u_dma_s.done_o", "TOP:done_o")

    # Connect DMA_CMD bus using custom template + custom naming convention
    groups = {g["owner"]: g for g in detect_bus_groups(project, custom_templates=[dma])}
    bus_plan = plan_bus_connection(project, groups["u_dma_m"]["ports"], groups["u_dma_s"]["ports"], custom_templates=[dma])
    assert len(bus_plan.matched) == 5
    apply_bus_connection(project, bus_plan, naming=naming, custom_templates=[dma])

    # Default generation without naming keeps 4-space indentation and no team header
    default_code = WrapperGenerator.generate(project, GenerationOptions(top_module_name="dma_subsys_top", language="sv", emit_header=False))
    assert default_code.startswith("module dma_subsys_top (\n    input")
    assert "    logic w_DMA_CMD_cmd_valid;" in default_code

    # Generation with naming via project.naming_convention auto-reads header, 2-space indent, and signal_prefix
    project.naming_convention = naming
    custom_code = WrapperGenerator.generate(project)
    assert custom_code.startswith("// ============================================================")
    assert "// Copyright (c) 2026 SoC Dynamics" in custom_code
    assert "// Author      : IC Architecture Team" in custom_code
    assert "// Top Module  : dma_subsys_top" in custom_code
    assert "// Language    : SystemVerilog" in custom_code
    assert "\n  logic w_DMA_CMD_cmd_valid;" in custom_code
    assert "\n  logic [31:0] w_DMA_CMD_cmd_addr;" in custom_code
    # Ensure no double prefixing occurred
    assert "w_w_" not in custom_code
    # Ensure 2-space indentation for module ports and instances
    assert "\n  dma_master u_dma_m (" in custom_code
    assert "\n    .m_dma_cmd_valid" in custom_code

    # Verify port_align=False works cleanly
    unaligned_naming = NamingConvention(indent_spaces=2, port_align=False, signal_prefix="sig_")
    unaligned_code = WrapperGenerator.generate(project, GenerationOptions(language="sv", emit_header=False), naming=unaligned_naming)
    assert "\n  input logic clk," in unaligned_code
    assert "\n    .clk (clk)," in unaligned_code

    # Verify with real Verilator 5.050 --lint-only -Wall!
    lint = run_verilator_lint(project, custom_code, language="sv", extra_args=("-Wall",))
    assert lint.available, lint.message
    assert re.search(r"\b5\.050\b", lint.version), lint.version
    assert lint.passed and lint.exit_code == 0, lint.stderr

    # Also invoke verilator directly on saved file to double-check --lint-only -Wall exit code 0
    saved = WrapperGenerator.save(project, tmp_path / "dma_subsys_top.sv")
    verilator_bin = shutil.which("verilator")
    assert verilator_bin is not None
    direct = subprocess.run(
        [verilator_bin, "--lint-only", "-Wall", "--top-module", "dma_subsys_top", str(rtl_m), str(rtl_s), str(saved)],
        capture_output=True, text=True, timeout=30,
    )
    assert direct.returncode == 0, direct.stderr + direct.stdout


def test_team_conventions_auto_pickup_and_duplicate_net_deduplication():
    project = Project("dual_dma")
    dma = _dma_cmd_template()
    naming = NamingConvention(
        net_template="{bus}_{role}",
        header_template="Team: {company}",
        company="Wave2 Team",
        indent_spaces=2,
        signal_prefix="w_",
    )
    project.team_conventions = TeamConventions(bus_templates=[dma], naming=naming)

    for suffix in ("0", "1"):
        _add_inst(
            project, f"dma_m{suffix}", f"u_m{suffix}",
            ("m_dma_cmd_valid", "output", 1),
            ("m_dma_cmd_ready", "input", 1),
            ("m_dma_cmd_addr", "output", 32),
        )
        _add_inst(
            project, f"dma_s{suffix}", f"u_s{suffix}",
            ("s_dma_cmd_valid", "input", 1),
            ("s_dma_cmd_ready", "output", 1),
            ("s_dma_cmd_addr", "input", 32),
        )

    plan0 = plan_bus_bundle_match(project, source_owner="u_m0", target_owner="u_s0")
    connected0, errors0 = apply_wiring_plan(project, plan0)
    assert connected0 == 3 and not errors0

    plan1 = plan_bus_bundle_match(project, source_owner="u_m1", target_owner="u_s1")
    connected1, errors1 = apply_wiring_plan(project, plan1)
    assert connected1 == 3 and not errors1

    names = {net.net_name for net in project.nets.values()}
    assert names == {
        "w_DMA_CMD_cmd_valid",
        "w_DMA_CMD_cmd_ready",
        "w_DMA_CMD_cmd_addr",
        "w_DMA_CMD_cmd_valid_2",
        "w_DMA_CMD_cmd_ready_2",
        "w_DMA_CMD_cmd_addr_2",
    }

    code = WrapperGenerator.generate(project)
    assert code.startswith("// Team: Wave2 Team")
    assert "\n  wire w_DMA_CMD_cmd_valid;" in code
    assert "\n  wire w_DMA_CMD_cmd_valid_2;" in code
