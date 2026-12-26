from pathlib import Path

import pytest

from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.models import NetType, PortDirection, WidthMapping
from rtl_studio.core.project import Project
from rtl_studio.generator.verilator import run_verilator_lint
from rtl_studio.generator.wrapper_gen import GenerationOptions, WrapperGenerator
from rtl_studio.parser.reverse_import import reverse_import_top


ACCEPTANCE = Path(__file__).resolve().parents[1] / "examples" / "acceptance_example" / "acceptance_example.rtlis"


@pytest.mark.parametrize(("language", "extension"), [("verilog", ".v"), ("sv", ".sv")])
def test_acceptance_wrapper_round_trip(tmp_path, language, extension):
    original = Project.load(ACCEPTANCE)
    options = GenerationOptions(language=language, ansi_style=True)
    wrapper = WrapperGenerator.save(original, tmp_path / f"acceptance_top{extension}", options)
    files = [*map(Path, original.ordered_rtl_files()), wrapper]
    before = {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in files}

    project, report = reverse_import_top(files, "acceptance_top")

    def ports(project):
        return [(p.port_name, p.direction, p.width, p.order) for p in project.top_ports.values()]

    assert project.settings.top_module_name == "acceptance_top"
    assert project.settings.wrapper_language == language
    assert project.settings.rtl_files == [str(path) for path in files[:-1]]
    assert str(wrapper) not in project.source_fingerprints
    assert "acceptance_top" not in project.modules
    assert len(project.top_ports) == 23
    assert ports(project) == ports(original)
    assert len(project.instances) == 7
    assert list(project.instances) == list(original.instances)
    assert project.instances["u_fifo64"].parameter_overrides == {"DATA_WIDTH": "64", "ADDR_WIDTH": "6"}
    assert project.get_endpoint("u_fifo64.dout").width == 64
    assert len(project.connections) == 35
    assert {(c.source, c.destination) for c in project.connections.values()} == {
        (c.source, c.destination) for c in original.connections.values()
    }
    nets = {net.net_name: net for net in project.nets.values()}
    assert len(nets["clk_out"].sinks) == 6
    assert len(nets["srst_n"].sinks) == 5
    assert nets["gpio"].net_type == NetType.INOUT
    assert set(nets["gpio"].inout_members) == {"TOP:gpio", "u_gpio.gpio"}
    assert project.tie_offs == {"u_fifo.wr_en": "1'b0", "u_fifo.rd_en": "1'b0", "u_fifo.din": "32'b0"}
    counts = {
        "top_module": "acceptance_top",
        "imported_top_ports": 23,
        "imported_instances": 7,
        "imported_connections": 35,
        "imported_tie_offs": 3,
        "unmapped_expressions": [],
        "warnings": [],
    }
    payload = report.to_dict()
    assert {key: payload[key] for key in counts} == counts
    assert payload["lossless"] and payload["issues"] == []
    assert list(payload["port_ranges"]) == list(project.top_ports)
    assert "35 connections" in report.summary()
    assert not project.dirty and project.undo_label is None
    assert before == {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in files}

    drc = DrcChecker().run(project)
    assert (drc.error_count, drc.warning_count) == (0, 3)
    assert {finding.rule_id for finding in drc.findings} == {"FLOATING_OUTPUT"}
    assert {finding.endpoint for finding in drc.findings} == {"u_fifo.dout", "u_fifo.empty", "u_fifo.full"}
    regenerated = WrapperGenerator.save(project, tmp_path / "regenerated" / wrapper.name)
    result = run_verilator_lint(
        project, regenerated.read_text(), language=language,
        extra_args=("+1364-2001ext+v",) if language == "verilog" else (),
    )
    assert result.available, result.message
    assert result.passed and result.exit_code == 0, result.stderr


def test_all_width_mappings(tmp_path):
    ip = tmp_path / "ip.sv"
    ip.write_text(
        "module source(output logic signed [3:0] q); assign q = 4'b1001; endmodule\n"
        "module sink(input [3:0] direct, input [5:0] zero_pad, sign_pad, custom_pad,\n"
        "            input [1:0] truncated, part, input bit_in); endmodule\n"
    )
    wrapper = tmp_path / "wiring.sv"
    wrapper.write_text(
        "module wiring(output logic [5:0] top_mapped, output logic signed [3:0] top_direct);\n"
        "    wire signed [3:0] sig;\n"
        "    localparam PAD = 2;\n"
        "    source u_source (.q(sig));\n"
        "    sink u_sink (.direct(sig), .zero_pad({{PAD{1'b0}}, sig}),\n"
        "                 .sign_pad({{2{sig[3]}}, sig}), .custom_pad({2'b10, sig}),\n"
        "                 .truncated(sig[1:0]), .part(sig[3:2]), .bit_in(sig[2]));\n"
        "    assign top_mapped = {2'b01, sig}, top_direct = sig;\n"
        "endmodule\n"
    )

    project, report = reverse_import_top([ip, wrapper], "wiring")
    assert not report.unmapped_expressions
    expected = {
        "u_sink.direct": (WidthMapping.FULL, None, None, ""),
        "u_sink.zero_pad": (WidthMapping.EXTEND_ZERO, None, None, ""),
        "u_sink.sign_pad": (WidthMapping.EXTEND_SIGN, None, None, ""),
        "u_sink.custom_pad": (WidthMapping.EXTEND_CUSTOM, None, None, "2'b10"),
        "u_sink.truncated": (WidthMapping.TRUNCATE, None, None, ""),
        "u_sink.part": (WidthMapping.PART_SELECT, 3, 2, ""),
        "u_sink.bit_in": (WidthMapping.BIT_SELECT, None, 2, ""),
        "TOP:top_mapped": (WidthMapping.EXTEND_CUSTOM, None, None, "2'b01"),
        "TOP:top_direct": (WidthMapping.FULL, None, None, ""),
    }
    assert {
        conn.destination: (conn.width_mapping, conn.mapping_msb, conn.mapping_lsb, conn.mapping_custom)
        for conn in project.connections.values()
    } == expected
    assert {conn.source for conn in project.connections.values()} == {"u_source.q"}
    net, = project.nets.values()
    assert net.net_name == "sig"
    top_port = project.top_ports["top_direct"]
    assert (top_port.direction, top_port.width, top_port.range, top_port.data_type, top_port.signed) == (
        PortDirection.OUTPUT, 4, "[3:0]", "logic", True,
    )


def test_only_direct_instances_and_shared_source_retained(tmp_path):
    shared = tmp_path / "shared.v"
    shared.write_text(
        "module ip_a_top #(parameter WIDTH=2) (input [WIDTH-1:0] a, output [WIDTH-1:0] y);\n"
        "    ip_a_sub #(WIDTH) grandchild (.a(a), .y(y));\n"
        "endmodule\n"
        "module wrapper(a, y);\n"
        "    input [3:0] a;\n"
        "    output [3:0] y;\n"
        "    localparam WIDTH=4;\n"
        "    wire [3:0] intermediate;\n"
        "    ip_a_top #(WIDTH) u_ip_a (a, intermediate);\n"
        "    ip_b_top u_ip_b (intermediate, y);\n"
        "endmodule\n"
    )
    other = tmp_path / "other.v"
    other.write_text(
        "module ip_a_sub #(parameter WIDTH=2) (input [WIDTH-1:0] a, output [WIDTH-1:0] y);\n"
        "    assign y = ~a;\n"
        "endmodule\n"
        "module ip_b_top(input [3:0] a, output [3:0] y); assign y = a; endmodule\n"
    )

    project, report = reverse_import_top([shared, other], "wrapper", project_name="Existing wrapper")
    assert not report.unmapped_expressions
    assert project.project_name == "Existing wrapper"
    assert project.settings.rtl_files == list(map(str, [shared, other]))
    assert not project.settings.ansi_style
    assert list(project.top_ports) == ["a", "y"]
    assert list(project.instances) == ["u_ip_a", "u_ip_b"]
    assert project.instances["u_ip_a"].parameter_overrides == {"WIDTH": "4"}
    assert project.get_endpoint("u_ip_a.y").width == 4
    assert set(project.modules) == {"ip_a_top", "ip_a_sub", "ip_b_top"}
    assert {(c.source, c.destination) for c in project.connections.values()} == {
        ("TOP:a", "u_ip_a.a"), ("u_ip_a.y", "u_ip_b.a"), ("u_ip_b.y", "TOP:y"),
    }


def test_complex_glue_reports_expression_text_and_line(tmp_path):
    ip = tmp_path / "sink.sv"
    ip.write_text("module sink(input din, output dout); assign dout = din; endmodule\n")
    wrapper = tmp_path / "glue.sv"
    wrapper.write_text(
        "module glue(input logic a, b, sel, output logic passthrough, comb, mux);\n"
        "    always_comb comb = a ^ b;\n"
        "    sink u_complex (.din(a & b), .dout());\n"
        "    sink u_clean (.din(a), .dout(passthrough));\n"
        "    assign mux = sel ? a : b;\n"
        "endmodule\n"
    )

    project, report = reverse_import_top([ip, wrapper], "glue")
    assert report.imported_instances == 2
    assert {(c.source, c.destination) for c in project.connections.values()} == {
        ("TOP:a", "u_clean.din"), ("u_clean.dout", "TOP:passthrough"),
    }
    assert not report.warnings
    assert {
        item.location: (item.expression, item.source_line) for item in report.unmapped_expressions
    } == {
        "always_comb": ("always_comb comb = a ^ b;", 2),
        "u_complex.din": ("a & b", 3),
        "assign mux": ("mux = sel ? a : b", 5),
    }
    assert all(item.to_dict()["reason"] for item in report.unmapped_expressions)


def test_preprocessed_bindings_tie_off_literals_and_shared_inout(tmp_path):
    headers = tmp_path / "headers"
    headers.mkdir()
    (headers / "width.svh").write_text("`define BUS_WIDTH 8\n")
    ip = tmp_path / "device.sv"
    ip.write_text(
        '`include "width.svh"\n'
        "module device(input [`BUS_WIDTH-1:0] din, input a, b, c, inout wire pin); endmodule\n"
    )
    wrapper = tmp_path / "existing.sv"
    wrapper.write_text(
        "`ifdef ENABLE_WRAPPER\n"
        "module existing(inout wire pin);\n"
        "    device u_a (.din(8'hFF), .a('0), .b('1), .c(0), .pin);\n"
        "    device u_b (.pin(pin));\n"
        "endmodule\n"
        "`endif\n"
    )

    project, report = reverse_import_top(
        [ip, wrapper], "existing", include_paths=[headers], defines=["ENABLE_WRAPPER"],
    )
    assert not report.unmapped_expressions
    assert project.settings.include_paths == [str(headers)]
    assert project.settings.defines == ["ENABLE_WRAPPER"]
    assert project.tie_offs == {"u_a.din": "8'hFF", "u_a.a": "'0", "u_a.b": "'1", "u_a.c": "0"}
    net, = project.nets.values()
    assert net.net_name == "pin"
    assert net.net_type == NetType.INOUT
    assert set(net.inout_members) == {"TOP:pin", "u_a.pin", "u_b.pin"}
    assert report.imported_connections == 2


def test_wrapper_source_retained_for_included_ip(tmp_path):
    ip = tmp_path / "included.svh"
    ip.write_text("module passthrough(input a, output y); assign y = a; endmodule\n")
    wrapper = tmp_path / "existing.sv"
    wrapper.write_text(
        '`include "included.svh"\n'
        "module existing(input a, output y);\n"
        "    wire intermediate;\n"
        "    assign intermediate = a;\n"
        "    passthrough u_ip (.a(intermediate), .y(y));\n"
        "endmodule\n"
    )

    project, report = reverse_import_top([wrapper], "existing")
    assert not report.unmapped_expressions
    assert project.settings.rtl_files == [str(wrapper)]
    assert list(project.modules) == ["passthrough"]
    assert list(project.instances) == ["u_ip"]
    assert {(c.source, c.destination) for c in project.connections.values()} == {
        ("TOP:a", "u_ip.a"), ("u_ip.y", "TOP:y"),
    }


def test_unknown_top_fails_explicitly(tmp_path):
    wrapper = tmp_path / "wrapper.v"
    wrapper.write_text("module wrapper; endmodule\n")
    with pytest.raises(ValueError, match="Top module 'missing' was not found"):
        reverse_import_top([wrapper], "missing")
