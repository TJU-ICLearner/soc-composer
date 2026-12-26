"""v2.1 tests: symmetric invert/concat reverse-import round-trip, parameters, ranges, and loss reporting."""

from pathlib import Path

import pytest

from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.models import PortDirection, ProjectSettings, WidthMapping
from rtl_studio.core.project import Project
from rtl_studio.generator.verilator import run_verilator_lint, verilator_version
from rtl_studio.generator.wrapper_gen import GenerationOptions, WrapperGenerator
from rtl_studio.parser.reverse_import import reverse_import_top
from rtl_studio.parser.slang_parser import parse_files


def write(root: Path, name: str, contents: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    return path


@pytest.mark.parametrize(("language", "ext"), [("sv", ".sv"), ("verilog", ".v")])
def test_symmetric_invert_and_width_mappings_round_trip(tmp_path, language, ext):
    ip = write(tmp_path, "ip.sv", """
module src(output logic signed [3:0] q, output logic [1:0] hi, output logic [1:0] lo, output logic unused_o);
    assign q = 4'b1010;
    assign hi = 2'b11;
    assign lo = 2'b01;
    assign unused_o = 1'b0;
endmodule
module sink(
    input [3:0] inv_full,
    input [5:0] inv_zero,
    input [5:0] inv_sign,
    input [5:0] inv_custom,
    input [1:0] inv_trunc,
    input [1:0] inv_part,
    input       inv_bit,
    input [3:0] concat_in,
    input [3:0] dup_concat_in,
    input       tied_in
);
endmodule
""")
    project = Project("Symmetric", settings=ProjectSettings(
        rtl_files=[str(ip)], top_module_name="sym_top", wrapper_language=language, ansi_style=True,
    ))
    project.modules = parse_files([ip]).modules
    project.add_top_port("top_inv_out", PortDirection.OUTPUT, width=4, range="[3:0]")
    project.add_top_port("top_concat_out", PortDirection.OUTPUT, width=4, range="[3:0]")
    project.add_top_port("ext_a", PortDirection.INPUT, width=2, range="[1:0]")
    project.add_top_port("ext_b", PortDirection.INPUT, width=2, range="[1:0]")
    project.add_top_port("top_mix_concat", PortDirection.OUTPUT, width=4, range="[3:0]")
    project.add_instance("src", "u_src")
    project.add_instance("sink", "u_sink")

    eng = project.connection_engine
    eng.connect("u_src.q", "u_sink.inv_full", WidthMapping.FULL, invert=True)
    eng.connect("u_src.q", "u_sink.inv_zero", WidthMapping.EXTEND_ZERO, invert=True)
    eng.connect("u_src.q", "u_sink.inv_sign", WidthMapping.EXTEND_SIGN, invert=True)
    eng.connect("u_src.q", "u_sink.inv_custom", WidthMapping.EXTEND_CUSTOM, custom_pad="2'b10", invert=True)
    eng.connect("u_src.q", "u_sink.inv_trunc", WidthMapping.TRUNCATE, invert=True)
    eng.connect("u_src.q", "u_sink.inv_part", WidthMapping.PART_SELECT, msb=3, lsb=2, invert=True)
    eng.connect("u_src.q", "u_sink.inv_bit", WidthMapping.BIT_SELECT, lsb=1, invert=True)
    eng.connect("u_src.q", "TOP:top_inv_out", WidthMapping.FULL, invert=True)
    eng.set_concat("u_sink.concat_in", ["u_src.hi", "u_src.lo"])
    eng.set_concat("u_sink.dup_concat_in", ["TOP:ext_a", "TOP:ext_a"])
    eng.set_concat("TOP:top_concat_out", ["u_src.hi", "u_src.lo"])
    eng.set_concat("TOP:top_mix_concat", ["u_src.hi", "TOP:ext_b"])
    eng.set_tie_off("u_sink.tied_in", "1'b1")
    project.add_waiver("FLOATING_OUTPUT", "u_src", "unused_o", "Intentional NC")

    wrapper = WrapperGenerator.save(project, tmp_path / f"sym_top{ext}", GenerationOptions(language=language))
    imported, report = reverse_import_top([ip, wrapper], "sym_top")

    assert report.lossless is True
    assert report.issues == []
    assert report.unmapped_expressions == []
    assert report.imported_instances == 2
    assert report.imported_connections == 8
    assert report.imported_concats == 4
    assert report.imported_tie_offs == 1

    conn_map = {
        c.destination: (c.source, c.width_mapping, c.mapping_msb, c.mapping_lsb, c.mapping_custom, c.invert)
        for c in imported.connections.values()
    }
    assert conn_map == {
        "u_sink.inv_full": ("u_src.q", WidthMapping.FULL, None, None, "", True),
        "u_sink.inv_zero": ("u_src.q", WidthMapping.EXTEND_ZERO, None, None, "", True),
        "u_sink.inv_sign": ("u_src.q", WidthMapping.EXTEND_SIGN, None, None, "", True),
        "u_sink.inv_custom": ("u_src.q", WidthMapping.EXTEND_CUSTOM, None, None, "2'b10", True),
        "u_sink.inv_trunc": ("u_src.q", WidthMapping.TRUNCATE, None, None, "", True),
        "u_sink.inv_part": ("u_src.q", WidthMapping.PART_SELECT, 3, 2, "", True),
        "u_sink.inv_bit": ("u_src.q", WidthMapping.BIT_SELECT, None, 1, "", True),
        "TOP:top_inv_out": ("u_src.q", WidthMapping.FULL, None, None, "", True),
    }
    assert {target: binding.sources for target, binding in imported.concats.items()} == {
        "u_sink.concat_in": ["u_src.hi", "u_src.lo"],
        "u_sink.dup_concat_in": ["TOP:ext_a", "TOP:ext_a"],
        "TOP:top_concat_out": ["u_src.hi", "u_src.lo"],
        "TOP:top_mix_concat": ["u_src.hi", "TOP:ext_b"],
    }
    assert imported.tie_offs == {"u_sink.tied_in": "1'b1"}
    assert "FLOATING_OUTPUT|u_src|unused_o" in imported.waivers

    drc = DrcChecker.run(imported)
    assert drc.error_count == 0, [f.description for f in drc.findings]
    regenerated = WrapperGenerator.save(imported, tmp_path / "regen" / wrapper.name, GenerationOptions(language=language))
    reimported, second_report = reverse_import_top([ip, regenerated], "sym_top")
    assert second_report.lossless is True
    assert {t: b.sources for t, b in reimported.concats.items()} == {t: b.sources for t, b in imported.concats.items()}
    assert {(c.source, c.destination, c.width_mapping, c.invert) for c in reimported.connections.values()} == {
        (c.source, c.destination, c.width_mapping, c.invert) for c in imported.connections.values()
    }

    if verilator_version():
        lint = run_verilator_lint(
            imported, regenerated.read_text(encoding="utf-8"), language=language,
            extra_args=("+1364-2001ext+v",) if language == "verilog" else (),
        )
        assert lint.passed and lint.exit_code == 0, lint.stderr


def test_intermediate_invert_chains_and_noncommutative_constant_extension(tmp_path):
    ip = write(tmp_path, "ip.sv", """
module src(output logic [3:0] q); assign q = 4'h5; endmodule
module dst(input [3:0] a, input [1:0] b, input [5:0] c, input [5:0] d); endmodule
""")
    wrapper = write(tmp_path, "wrap.sv", """
module wrap;
    logic [3:0] q, inv_q;
    src u_src(.q(q));
    assign inv_q = ~q;
    dst u_dst(
        .a(inv_q),
        .b(inv_q[1:0]),
        .c({{2{inv_q[3]}}, inv_q}),
        .d({{2{1'b0}}, inv_q})
    );
endmodule
""")
    project, report = reverse_import_top([ip, wrapper], "wrap")
    conns = {c.destination: (c.width_mapping, c.invert) for c in project.connections.values()}
    assert conns == {
        "u_dst.a": (WidthMapping.FULL, True),
        "u_dst.b": (WidthMapping.TRUNCATE, True),
        "u_dst.c": (WidthMapping.EXTEND_SIGN, True),
    }
    # Zero-extending an already-inverted signal is not equal to inverting the zero-extended signal.
    assert report.lossless is False
    assert [u.location for u in report.unmapped_expressions] == ["u_dst.d"]
    assert any(issue["code"] == "unsupported_expression" for issue in report.issues)


def test_top_parameters_and_non_normalized_port_ranges_are_extracted_and_flagged(tmp_path):
    ip = write(tmp_path, "leaf.sv", "module leaf(input [7:0] d, output [0:7] q); assign q = d; endmodule\n")
    wrapper = write(tmp_path, "param_wrap.sv", """
module param_wrap #(
    parameter int W = 8,
    parameter int D = W * 2
) (
    input  logic [W-1:0] bus_in,
    input  logic [0:7]   rev_in,
    output logic [7:4]   offset_out,
    output logic [0:0]   vec1_out
);
    logic [0:7] q_sig;
    leaf u_leaf(.d(rev_in), .q(q_sig));
    assign offset_out = q_sig[0:3];
    assign vec1_out = q_sig[0];
endmodule
""")
    project, report = reverse_import_top([ip, wrapper], "param_wrap")
    assert report.lossless is False
    assert [(p["name"], p["defaultExpr"], p["effective"], p["overridable"]) for p in report.parameters] == [
        ("W", "8", "8", True),
        ("D", "W * 2", "16", True),
    ]
    assert report.port_ranges["bus_in"]["expression"] == "[W-1:0]"
    assert report.port_ranges["bus_in"]["range"] == "[7:0]"
    assert report.port_ranges["rev_in"]["expression"] == "[0:7]"
    assert report.port_ranges["rev_in"]["range"] == "[0:7]"
    assert report.port_ranges["offset_out"]["expression"] == "[7:4]"
    assert report.port_ranges["offset_out"]["range"] == "[7:4]"
    assert report.port_ranges["vec1_out"]["range"] == "[0:0]"
    codes = {issue["code"] for issue in report.issues}
    assert {"top_parameters", "original_port_range"} <= codes
    # q_sig[0:3] and q_sig[0] translate on [0:7] to normalized bits [7:4] and bit 7.
    offset_conn = next(c for c in project.connections.values() if c.destination == "TOP:offset_out")
    assert (offset_conn.width_mapping, offset_conn.mapping_msb, offset_conn.mapping_lsb) == (
        WidthMapping.PART_SELECT, 7, 4,
    )
    vec1_conn = next(c for c in project.connections.values() if c.destination == "TOP:vec1_out")
    assert (vec1_conn.width_mapping, vec1_conn.mapping_lsb) == (WidthMapping.BIT_SELECT, 7)

    # Parameter overrides evaluate dependent parameter expressions and port widths.
    _, overridden = reverse_import_top([ip, wrapper], "param_wrap", overrides={"W": "16"})
    assert {p["name"]: p["effective"] for p in overridden.parameters} == {"W": "16", "D": "32"}
    assert overridden.port_ranges["bus_in"]["width"] == 16


def test_generate_subinstances_never_silently_lost_and_lossy_constructs_reported(tmp_path):
    rtl = write(tmp_path, "gen_wrap.sv", """
module cell_ip(input logic clk); endmodule
module gen_wrap #(parameter int N = 1) (input logic clk, output logic reg_q);
    always_ff @(posedge clk) reg_q <= ~reg_q;
    for (genvar i = 0; i < N; i++) begin : lane
        cell_ip u_cell(.clk(clk));
    end
    if (N == 4) begin : extra
        missing_opt u_opt();
    end
    unknown_macro u_bb(.clk(clk));
endmodule
""")
    _, default_report = reverse_import_top([rtl], "gen_wrap")
    assert default_report.lossless is False
    codes = {issue["code"] for issue in default_report.issues}
    assert {"top_parameters", "procedural_block", "unsupported_generate", "blackbox", "shared_wrapper_source"} <= codes
    assert [child["path_segments"] for child in default_report.hierarchy["children"]] == [
        ["gen_wrap", "lane[0]", "u_cell"],
        ["gen_wrap", "u_bb"],
    ]
    assert default_report.hierarchy["children"][1]["is_blackbox"] is True
    assert [item["module_name"] for item in default_report.hierarchy["inactive_instances"]] == ["missing_opt"]

    # Overriding N=3 yields all 3 generate children plus the blackbox with exact source lines.
    _, expanded_report = reverse_import_top([rtl], "gen_wrap", overrides={"N": "3"})
    lane_children = [c for c in expanded_report.hierarchy["children"] if c["module_name"] == "cell_ip"]
    assert [c["path_segments"] for c in lane_children] == [
        ["gen_wrap", f"lane[{idx}]", "u_cell"] for idx in range(3)
    ]
    assert all((c["source_line"], c["instance_source_line"]) == (2, 6) for c in lane_children)
