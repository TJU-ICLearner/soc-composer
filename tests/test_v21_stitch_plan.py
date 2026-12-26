import json
import re
import shutil
import subprocess
from time import perf_counter

import pytest

from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.bus_connect import plan_bus_connection
from rtl_studio.core.connection_engine import validate_literal
from rtl_studio.core.models import ModuleDefinition, ParameterInfo, PortInfo, ProjectSettings, Waiver
from rtl_studio.core.project import Project
from rtl_studio.core.smart_wiring import detect_bus_groups, plan_bus_bundle_match, plan_exact_name_match
from rtl_studio.core.stitch_plan import StitchPlanError, apply_stitch, plan_stitch
from rtl_studio.generator.verilator import run_verilator_lint
from rtl_studio.generator.wrapper_gen import DrcBlockedError, GenerationOptions, WrapperGenerator
from rtl_studio.parser.slang_parser import parse_files


def instance(project, name, *ports):
    project.modules[name] = ModuleDefinition(name, ports=[PortInfo(*port) for port in ports])
    return project.add_instance(name, f"u_{name}")


def select(rows):
    return [{"id": row["id"]} for row in rows if row["checked"]]


def test_competing_drivers_across_exact_and_bus_rules_require_review():
    project = Project()
    instance(project, "exact", ("paddr", "output", 8))
    instance(project, "cpu", ("cpu_paddr", "output", 8), ("cpu_pwrite", "output", 1))
    instance(project, "dev", ("paddr", "input", 8), ("pwrite", "input", 1))
    before = project.to_dict()
    plan = plan_stitch(project, {"mode": "auto", "owners": []})
    assert project.to_dict() == before
    assert set(plan) == {"planId", "fingerprint", "rows", "unmatched", "planned", "skipped", "issues"}
    conflicting = [row for row in plan["rows"] if row["target"] == "u_dev.paddr"]
    assert {row["rule"] for row in conflicting} == {"Exact name match", "Bus / interface bundle"}
    assert all(row["status"] == "review" and not row["checked"] for row in conflicting)
    assert all("Ambiguous multiple drivers" in row["reason"] for row in conflicting)
    assert plan["planned"] == 1
    selected = select(plan["rows"])
    with pytest.raises(StitchPlanError, match="Conflicting stitch selection"):
        apply_stitch(project, plan, selected + [{"id": row["id"]} for row in conflicting])
    assert project.to_dict() == before
    assert apply_stitch(project, json.loads(json.dumps(plan)), selected) == {"applied": 1}
    assert project.undo() == "Apply stitch plan"
    assert project.to_dict() == before
    assert project.redo() == "Apply stitch plan"
    assert {conn.destination for conn in project.connections.values()} == {"u_dev.pwrite"}


def test_bare_instance_pair_cannot_bypass_ambiguous_exact_matches():
    project = Project()
    instance(project, "first", ("data", "output", 8))
    instance(project, "second", ("data", "output", 8))
    instance(project, "dev", ("data", "input", 8))
    assert plan_exact_name_match(project).valid_count == 0
    assert plan_bus_bundle_match(project, source_owner="u_first", target_owner="u_dev").valid_count == 0
    assert all(row["status"] == "review" for row in plan_stitch(project, {"mode": "auto"})["rows"])


def test_reset_polarity_and_multiple_clock_generators_are_visible():
    project = Project()
    project.add_top_port("rst_n", "input")
    instance(project, "gen_a", ("clk_out", "output", 1))
    instance(project, "gen_b", ("clk_out", "output", 1))
    instance(project, "dev", ("reset", "input", 1), ("clk", "input", 1))
    plan = plan_stitch(project, {"mode": "auto"})
    assert not select(plan["rows"])
    reset, = [row for row in plan["rows"] if row["target"] == "u_dev.reset"]
    assert reset["status"] == "review" and "Reset polarity conflict" in reset["reason"]
    clocks = [row for row in plan["rows"] if row["target"] == "u_dev.clk"]
    assert len(clocks) == 2 and all(row["status"] == "review" for row in clocks)
    with pytest.raises(StitchPlanError, match="polarity"):
        apply_stitch(project, plan, [{"id": reset["id"]}])
    assert not project.connections


def test_domain_conflict_requires_an_explicit_domain_assignment():
    project = Project()
    project.add_top_port("bus_clk", "input")
    instance(project, "dev", ("core_clk", "input", 1))
    stale = plan_stitch(project, {"mode": "clk-rst"})
    row, = stale["rows"]
    assert row["status"] == "review" and "Clock domain conflict" in row["reason"]
    plan = plan_stitch(project, {"mode": "clk-rst", "domains": {"TOP:bus_clk": "main", "u_dev": "main"}})
    assert len(select(plan["rows"])) == 1
    assert plan["planId"] != stale["planId"]
    assert apply_stitch(project, plan, select(plan["rows"])) == {"applied": 1}


def test_timing_classifier_guards_clk_enable_and_blocks_manual_opposite_polarity():
    project = Project()
    project.add_top_port("rst_ni", "input")
    instance(project, "src", ("clk_en", "output", 1), ("rst_n", "output", 1))
    instance(project, "dst", ("clk", "input", 1), ("reset", "input", 1))
    plan = plan_stitch(project, {"mode": "clk-rst"})
    assert all(row["source"] != "u_src.clk_en" for row in plan["rows"])
    reset_rows = [row for row in plan["rows"] if row["target"] == "u_dst.reset"]
    assert reset_rows and all(row["status"] == "review" and not row["checked"] for row in reset_rows)
    manual = plan_bus_connection(project, ["u_src.rst_n"], ["u_dst.reset"])
    assert not manual.matched and len(manual.conflicts) == 1 and "polarity" in manual.conflicts[0].reason.lower()


@pytest.mark.parametrize(("protocol", "members"), [
    ("apb", [("paddr", True), ("pwrite", True)]),
    ("axi4", [("aw_addr", True), ("aw_len", True), ("aw_ready", False), ("b_valid", False)]),
    ("axi-lite", [("aw_addr", True), ("aw_ready", False), ("w_data", True), ("b_valid", False)]),
    ("ahb", [("haddr", True), ("htrans", True), ("hready", False), ("hresp", False)]),
    ("wishbone", [("adr", True), ("cyc", True), ("stb", True), ("ack", False)]),
    ("sram", [("req", True), ("addr", True), ("wdata", True), ("rdata", False)]),
    ("fifo", [("wren", True), ("din", True), ("dout", False), ("full", False)]),
    ("valid-ready", [("valid", True), ("payload", True), ("ready", False)]),
])
def test_protocol_members_agree_between_manual_and_smart_connect(protocol, members):
    project = Project()
    variant = "axi_lite_" if protocol == "axi-lite" else ""
    left, right = f"cpu_{variant}", f"dev_{variant}"
    source = [f"u_cpu.{left}{stem}_{'o' if drives else 'i'}" for stem, drives in members]
    target = [f"u_dev.{right}{stem}_{'i' if drives else 'o'}" for stem, drives in members]
    instance(project, "cpu", *((ref.split(".")[1], "output" if drives else "input", 1)
                               for ref, (_, drives) in zip(source, members, strict=True)))
    instance(project, "dev", *((ref.split(".")[1], "input" if drives else "output", 1)
                               for ref, (_, drives) in zip(target, members, strict=True)))
    groups = detect_bus_groups(project)
    assert {group["protocol"] for group in groups} == {protocol}
    assert len(groups) == 2 and {group["role"] for group in groups} == {"master", "slave"}
    for group in groups:
        assert all(member["interfaceId"] == group["interfaceId"] for member in group["members"])
    expected = {(a, b) if drives else (b, a) for a, b, (_, drives) in zip(source, target, members, strict=True)}
    manual = plan_bus_connection(project, source, target)
    assert {(item.source, item.target) for item in manual.matched} == expected
    assert manual.skipped_count == 0
    for scope in ({"mode": "auto", "owners": ["u_cpu", "u_dev"]},
                  {"mode": "bus", "groups": [group["interfaceId"] for group in groups]}):
        plan = plan_stitch(project, scope)
        assert {(row["source"], row["target"]) for row in plan["rows"] if row["checked"]} == expected


@pytest.mark.parametrize("binding", ["tie", "connect", "concat", "nc"])
def test_occupancy_is_checked_before_reporting_a_width_mismatch(binding):
    project = Project()
    instance(project, "cpu", ("cpu_paddr", "output", 8), ("cpu_pwrite", "output", 1))
    instance(project, "dev", ("dev_paddr", "input", 4), ("dev_pwrite", "input", 1), ("dev_pen", "input", 1))
    project.add_top_port("other", "input", width=4)
    engine = project.connection_engine
    if binding == "tie":
        engine.set_tie_off("u_dev.dev_paddr", "4'h0")
    elif binding == "connect":
        engine.connect("TOP:other", "u_dev.dev_paddr")
    elif binding == "concat":
        engine.set_concat("u_dev.dev_paddr", ["TOP:other"])
    else:
        project.set_floating_output("u_cpu.cpu_paddr")
    left = ["u_cpu.cpu_paddr", "u_cpu.cpu_pwrite"]
    right = ["u_dev.dev_paddr", "u_dev.dev_pwrite", "u_dev.dev_pen"]
    manual = plan_bus_connection(project, left, right)
    assert not manual.width_mismatches
    assert len(manual.matched) == len(manual.conflicts) == len(manual.extra) == 1
    assert not manual.missing and manual.skipped_count == 2
    row = next(row for row in plan_stitch(project, {"mode": "bus"})["rows"] if row["target"] == right[0])
    assert row["status"] == "blocked" and row["allowedMappings"] == []


def test_empty_invalid_and_stale_selection_leave_the_project_untouched(tmp_path):
    rtl = tmp_path / "dependency.svh"
    rtl.write_text("// original\n")
    project = Project(settings=ProjectSettings(rtl_files=[str(rtl)]))
    instance(project, "producer", ("data", "output", 8), ("enable", "output", 1))
    instance(project, "consumer", ("data", "input", 4), ("enable", "input", 1))
    plan = plan_stitch(project, {"mode": "exact"})
    before, undo = project.to_dict(), project.undo_label
    assert apply_stitch(project, plan, []) == {"applied": 0}
    width, = [row for row in plan["rows"] if row["status"] == "width"]
    ready = select(plan["rows"])
    assert len(ready) == 1
    with pytest.raises(StitchPlanError, match="Part select width"):
        apply_stitch(project, plan, [*ready, {"id": width["id"], "widthMapping": "PART_SELECT", "msb": 6, "lsb": 0}])
    assert project.to_dict() == before and project.undo_label == undo
    rtl.write_text("// changed\n")
    with pytest.raises(StitchPlanError, match="stale") as error:
        apply_stitch(project, plan, ready)
    assert error.value.code == -32010 and project.to_dict() == before
    plan = plan_stitch(project, {"mode": "exact"})
    assert apply_stitch(project, plan, [*ready, {"id": width["id"], "widthMapping": "TRUNCATE"}]) == {"applied": 2}


def test_intentional_nc_cleans_concats_and_keeps_generic_waivers(tmp_path):
    project = Project()
    instance(project, "producer", ("data", "output", 1), ("flag", "output", 1))
    instance(project, "sink", ("data", "input", 1))
    project.add_top_port("vector", "output", width=2)
    engine = project.connection_engine
    engine.connect("u_producer.data", "u_sink.data")
    engine.set_concat("TOP:vector", ["u_producer.data", "u_producer.flag"])
    project.add_waiver("FLOATING_OUTPUT", "u_producer", "data", "Expected unused in this configuration")
    project.add_waiver("FLOATING_OUTPUT", "u_producer", "flag", "Expected unused in this configuration")
    project.set_floating_output("u_producer.data")
    assert not project.concats and not project.connections
    plan = plan_stitch(project, {"mode": "auto"})
    assert len(plan["rows"]) == 1 and plan["rows"][0]["status"] == "blocked"
    code = WrapperGenerator.preview(project)
    assert ".data () /* NC */" in code and ".flag () /* NC */" not in code
    loaded = Project.load(project.save(tmp_path / "nc.rtlis"))
    assert loaded.floating_outputs == {"u_producer.data"}
    loaded.set_floating_output("u_producer.data", False)
    assert loaded.waivers["FLOATING_OUTPUT|u_producer|data"].reason == "Expected unused in this configuration"
    assert select(plan_stitch(loaded, {"mode": "exact"})["rows"])
    data = loaded.to_dict()
    del data["floating_outputs"]
    data["waivers"] = [Waiver("FLOATING_OUTPUT", "u_producer", "data", "Intentional NC").to_dict()]
    assert Project.from_dict(data).is_intentionally_floating("u_producer.data")


@pytest.mark.parametrize(("literal", "width", "language"), [
    ("1'b2", 1, "sv"), ("4'o9", 4, "sv"), ("8'hg", 8, "sv"), ("4'dx0", 4, "sv"),
    ("0'b0", 1, "sv"), ("-1'b1", 0, "sv"), ("4'-b0", None, "verilog"),
    ("4'b10000", 8, "sv"), ("8'h10", 4, "sv"), ("16", 4, "sv"), ("'0", 4, "verilog"),
    ("'1", 4, "verilog-2001"), ("0; 1", 2, "sv"),
])
def test_literal_rejects_illegal_digits_sizing_and_language(literal, width, language):
    valid, message = validate_literal(literal, width, language)
    assert not valid and message


@pytest.mark.parametrize("literal", ["'0", "'1", "4'hA", "4'b10_xz", "'b1", "4'd?", "-4'd1", "10"])
def test_literal_accepts_a_single_valid_integral_sv_constant(literal):
    assert validate_literal(literal, 4)[0]


def test_engine_and_drc_enforce_literal_rules():
    project = Project()
    instance(project, "sink", ("data", "input", 1))
    with pytest.raises(ValueError, match="digits"):
        project.connection_engine.set_tie_off("u_sink.data", "1'b2")
    with pytest.raises(ValueError, match="SystemVerilog"):
        project.connection_engine.set_tie_off("u_sink.data", "'0")
    assert not project.tie_offs
    project.tie_offs["u_sink.data"] = "1'b2"
    assert "INVALID_TIE_OFF" in {finding.rule_id for finding in DrcChecker.run(project).findings}
    assert "1'b2" not in WrapperGenerator.preview(project)
    with pytest.raises(DrcBlockedError):
        WrapperGenerator.generate(project)


def test_unknown_parameter_is_rejected_and_omitted_from_legacy_preview(tmp_path):
    rtl = tmp_path / "cell.sv"
    rtl.write_text("module cell_m #(parameter int WIDTH = 4) (); endmodule\n")
    project = Project(settings=ProjectSettings(rtl_files=[str(rtl)]))
    project.modules = parse_files([rtl]).modules
    project.add_instance("cell_m", "u_cell", {"WIDTH": "8"})
    before = project.to_dict()
    with pytest.raises(ValueError, match="TYPO"):
        project.update_instance_parameters("u_cell", {"TYPO": "2"})
    with pytest.raises(ValueError, match="TYPO"):
        project.add_instance("cell_m", "u_second", {"TYPO": "2"})
    assert project.to_dict() == before
    project.instances["u_cell"].parameter_overrides["TYPO"] = "2"
    code = WrapperGenerator.preview(project)
    assert ".WIDTH (8)" in code and ".TYPO" not in code
    assert "UNKNOWN_PARAMETER" in {finding.rule_id for finding in DrcChecker.run(project).findings}


def test_filelist_library_files_and_conflicting_defines(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    (library / "leaf.sv").write_text("module leaf; endmodule\n")
    (tmp_path / "ip.sv").write_text("module ip; leaf u_leaf(); endmodule\n")
    filelist = tmp_path / "ip.f"
    filelist.write_text("+define+CAPACITY=8\n-y library\n+libext+.sv\nip.sv\n")
    project = Project()
    package = project.import_ip(filelist, auto_instantiate=True)
    assert set(package.module_names) == {"ip", "leaf"}
    assert package.top_module == "ip"
    assert project.instance_packages == {"u_ip": package.ip_name}
    (tmp_path / "other.sv").write_text("module other; endmodule\n")
    incompatible = tmp_path / "other.f"
    incompatible.write_text("+define+CAPACITY=16\nother.sv\n")
    before = project.to_dict()
    with pytest.raises(ValueError, match="CAPACITY"):
        project.import_ip(incompatible)
    assert project.to_dict() == before


def test_small_no_match_plan_does_not_open_a_transaction(monkeypatch):
    project = Project()
    project.modules["cell_m"] = ModuleDefinition(
        "cell_m", ports=[PortInfo("x", "input", 1), PortInfo("y", "output", 1)],
    )
    for index in range(32):
        project.add_instance("cell_m", f"u_cell_{index}")

    def unexpected_copy():
        pytest.fail("planning must not take an edit snapshot")

    monkeypatch.setattr(project, "_capture", unexpected_copy)
    elapsed = []
    for _ in range(5):
        start = perf_counter()
        plan = plan_stitch(project, {"mode": "auto"})
        elapsed.append(perf_counter() - start)
        assert not plan["rows"] and len(plan["unmatched"]) == 32
    assert sorted(elapsed)[2] < 0.050


def test_real_verilator_duplicate_top_and_bad_width_fail(tmp_path):
    rtl = tmp_path / "original.sv"
    rtl.write_text("module duplicate; endmodule\nmodule leaf; endmodule\n")
    project = Project(settings=ProjectSettings(rtl_files=[str(rtl)], top_module_name="duplicate", wrapper_language="sv"))
    duplicate = run_verilator_lint(project, "module duplicate; leaf child(); endmodule", language="sv")
    assert duplicate.available and re.search(r"\b5\.050\b", duplicate.version)
    assert not duplicate.passed and duplicate.exit_code != 0, duplicate.stderr
    assert any(issue["code"] == "MODDUP" and issue["severity"] == "error" for issue in duplicate.diagnostics)
    assert {"-Werror-MODDUP", "-Werror-WIDTH", "-Werror-MULTIDRIVEN"} <= set(duplicate.command)
    width = run_verilator_lint(
        project, "module wide(input logic [7:0] a, output logic [1:0] b); assign b = a; endmodule",
        top_module_name="wide", language="sv",
    )
    assert not width.passed and any(issue["code"].startswith("WIDTH") for issue in width.diagnostics)


def test_real_verilator_ascending_and_offset_ranges_preserve_bit_positions(tmp_path):
    rtl = tmp_path / "consumer.sv"
    rtl.write_text(
        "module consumer(input logic [1:0] lower, input logic [3:0] signed_wide, input logic tie_value, "
        "output logic [6:0] result); assign result = {lower, signed_wide, tie_value}; endmodule\n"
    )
    project = Project(settings=ProjectSettings(
        top_module_name="ranged", rtl_files=[str(rtl)], wrapper_language="sv",
    ))
    project.modules = parse_files([rtl]).modules
    project.add_instance("consumer", "u_consumer")
    project.top_parameters = [ParameterInfo("BOARD_REV", "3", 3)]
    project.add_top_port("bus", "input", width=4, range="[0:3]")
    project.add_top_port("signed_slice", "input", width=2, range="[5:4]")
    project.add_top_port("result", "output", width=7, range="[10:16]")
    engine = project.connection_engine
    engine.connect("TOP:bus", "u_consumer.lower", "TRUNCATE", invert=True)
    engine.connect("TOP:signed_slice", "u_consumer.signed_wide", "EXTEND_SIGN")
    engine.set_tie_off("u_consumer.tie_value", "'1")
    engine.connect("u_consumer.result", "TOP:result")
    wrapper = WrapperGenerator.generate(project, GenerationOptions(language="sv", emit_header=False))
    assert "[0:3]" in wrapper and "[5:4]" in wrapper and "[10:16]" in wrapper
    assert "~bus[2:3]" in wrapper and "signed_slice[5]" in wrapper and "parameter BOARD_REV = 3" in wrapper
    lint = run_verilator_lint(project, wrapper, language="sv")
    assert lint.passed, lint.stderr
    (tmp_path / "ranged.sv").write_text(wrapper)
    (tmp_path / "tb.sv").write_text(
        "module tb; logic [0:3] bus; logic [5:4] signed_slice; logic [10:16] result;\n"
        "ranged dut(.*); initial begin\n"
        "bus=4'b1001; signed_slice=2'b10; #1; if (result !== 7'b1011101) $fatal;\n"
        "bus=4'b1010; signed_slice=2'b01; #1; if (result !== 7'b0100011) $fatal;\n"
        "$finish; end endmodule\n"
    )
    verilator = shutil.which("verilator")
    build = subprocess.run(
        [verilator, "--binary", "--timing", "--top-module", "tb", "-Wno-fatal", "-Werror-WIDTH",
         "consumer.sv", "ranged.sv", "tb.sv"],
        cwd=tmp_path, capture_output=True, text=True, timeout=60,
    )
    assert build.returncode == 0, build.stderr
    simulation = subprocess.run([tmp_path / "obj_dir" / "Vtb"], capture_output=True, text=True, timeout=15)
    assert simulation.returncode == 0, simulation.stdout + simulation.stderr
