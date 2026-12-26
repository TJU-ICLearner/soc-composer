import shutil
import subprocess
from copy import deepcopy

import pytest

from rtl_studio.core.models import InstanceDefinition, Net, PortInfo, ProjectSettings
from rtl_studio.core.project import Project
from rtl_studio.generator.surgical_patch import (
    PatchEdit,
    apply_project_surgical_patch,
    diff_projects_to_patch_edits,
    plan_surgical_patch,
)


RICH_WRAPPER = """\
module leaf #(parameter int DATA_WIDTH = 32) (
    input logic [DATA_WIDTH-1:0] data,
    input logic en,
    output logic alive,
    output logic unused
);
    assign alive = (&data) && en;
    assign unused = |data;
endmodule

// Handwritten wrapper — commentaire
module wrapper (
    input logic clk,
    input logic [31:0] legacy,
    input logic [63:0] payload,
    output logic status
);
    localparam int STAGES = 2; // Keep this sizing rule.
    logic [STAGES-1:0] pipe;
    logic [STAGES-1:0] mirror;
    logic spare;

`ifdef OBSERVER
    // Optional observation path.
    wire observer = &mirror;
`else
    /* The default configuration uses the first stage. */
    wire observer = mirror[0];
`endif

    always_ff @(posedge clk) begin
        // The shift register is handwritten.
        pipe <= {pipe[0], payload[0]};
    end

    generate
        for (genvar i = 0; i < STAGES; i++) begin : g_mirror
            assign mirror[i] = pipe[i]; // One assign per stage.
        end
    endgenerate

    // This comment belongs to u_leaf.
    leaf #(.DATA_WIDTH(32)) u_leaf (
        .data   (legacy),
        .en     (clk), // Keep alignment.
        .alive  (status),
        .unused (spare)
    );
endmodule // wrapper
"""


def test_surgical_patch_preserves_wrapper_bytes_and_passes_verilator(tmp_path):
    edits = [
        PatchEdit("rebind_port", instance="u_leaf", port="data", expr="payload"),
        PatchEdit("set_tie_off", instance="u_leaf", port="en", expr="1'b0"),
        PatchEdit("set_nc", instance="u_leaf", port="unused"),
        PatchEdit("update_param", instance="u_leaf", param_name="DATA_WIDTH", param_value="64"),
        PatchEdit("add_wire", wire_name="w_new_net", wire_width=8),
    ]
    result = plan_surgical_patch(RICH_WRAPPER, edits)
    assert result.ok, result.unpatchable_reasons
    expected = (
        RICH_WRAPPER.replace(".data   (legacy)", ".data   (payload)")
        .replace(".en     (clk)", ".en     (1'b0)")
        .replace(".unused (spare)", ".unused () /* NC */")
        .replace("#(.DATA_WIDTH(32))", "#(.DATA_WIDTH(64))")
        .replace("    // This comment belongs to u_leaf.",
                 "    logic [7:0] w_new_net;\n    // This comment belongs to u_leaf.")
    )
    assert result.patched_text.encode("utf-8") == expected.encode("utf-8")
    assert result.preserved_comment_count == 9
    assert {hunk.before for hunk in result.hunks} == {"", "32", "legacy", "clk", "spare"}
    parameter = next(hunk for hunk in result.hunks if hunk.before == "32")
    assert parameter.start_line == parameter.end_line == RICH_WRAPPER[:RICH_WRAPPER.index("u_leaf (")].count("\n") + 1
    assert "+        .unused () /* NC */" in result.unified_diff

    source = tmp_path / "wrapper.sv"
    source.write_bytes(result.patched_text.encode("utf-8"))
    executable = shutil.which("verilator")
    assert executable is not None, "Real Verilator is required for lint verification"
    run = subprocess.run([executable, "--lint-only", "--top-module", "wrapper", str(source)],
                         cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr


@pytest.mark.parametrize(("source", "edit", "reason"), [
    ("module top; c u(a, b); endmodule", PatchEdit("set_nc", instance="u", port="p"), "positional"),
    ("module top; c v(.p(a)); endmodule", PatchEdit("set_nc", instance="u", port="p"), "not found"),
    ("module top; c u(.q(a)); endmodule", PatchEdit("set_nc", instance="u", port="p"), "named port"),
    ("`define CELL c u(.p(a));\nmodule top; `CELL endmodule", PatchEdit("set_nc", instance="u", port="p"), "macro"),
    ("`define VALUE a\nmodule top; c u(.p(`VALUE)); endmodule", PatchEdit("set_nc", instance="u", port="p"), "macro"),
    ("module top; c #(2) u(.p(a)); endmodule", PatchEdit("update_param", instance="u", param_name="N",
                                                     param_value="3"), "positional"),
    ("module top; c #(.N(2)) u(.p(a)), v(.p(b)); endmodule", PatchEdit("update_param", instance="u",
                                                                        param_name="N", param_value="3"), "shared"),
    ("module top; c u(.p(a)); endmodule", PatchEdit("rebind_port", instance="u", port="p",
                                                  expr="a)); assign a = b; c w (.p(a"), "expression"),
])
def test_unpatchable_edit_aborts_the_entire_batch(source, edit, reason):
    result = plan_surgical_patch(source, [PatchEdit("add_wire", wire_name="new_net"), edit])
    assert not result.ok
    assert result.patched_text == source
    assert result.unified_diff == "" and not result.hunks
    assert any(reason in message for message in result.unpatchable_reasons)


def test_utf8_crlf_and_comments_inside_expressions():
    original = (
        "module top;\r\n"
        "\t// 测试\r\n"
        "\tcell_type #(.N(1 /* café */ + 2)) u (\r\n"
        "\t\t.in(a /* ingénieur */ + b),\r\n"
        "\t\t.out(q // untouched\r\n"
        "\t\t)\r\n"
        "\t);\r\n"
        "endmodule"
    )
    edits = [
        PatchEdit("update_param", instance="u", param_name="N", param_value="64"),
        PatchEdit("rebind_port", instance="u", port="in", expr="{a, b}"),
        PatchEdit("set_nc", instance="u", port="out"),
        PatchEdit("add_wire", wire_name="new_net"),
    ]
    result = plan_surgical_patch(original, edits)
    assert result.ok, result.unpatchable_reasons
    assert result.patched_text == (
        original.replace("\t// 测试", "\tlogic new_net;\r\n\t// 测试")
        .replace("1 /* café */ + 2", "64 /* café */  ")
        .replace("a /* ingénieur */ + b", "{a, b} /* ingénieur */  ")
        .replace("q // untouched\r\n\t\t)", " // untouched\r\n\t\t) /* NC */")
    )
    assert result.preserved_comment_count == 4
    assert result.unified_diff.endswith(" endmodule\n\\ No newline at end of file\n")


def test_append_ports_and_params_preserves_trailing_comments():
    original = """\
module top (
\tinput logic clk // header note
);
    c #(
        .A(1) /* param note */
    ) u (.p(clk));
endmodule
"""
    result = plan_surgical_patch(original, [
        PatchEdit("add_top_port", port="new_in", direction="INPUT", wire_width=4),
        PatchEdit("add_top_port", port="new_io", direction="INOUT"),
        PatchEdit("update_param", instance="u", param_name="B", param_value="2"),
        PatchEdit("update_param", instance="u", param_name="C", param_value="3"),
    ])
    assert result.ok, result.unpatchable_reasons
    assert result.patched_text == (
        original.replace("clk // header note", "clk, // header note\n\tinput logic [3:0] new_in,\n\tinout wire new_io")
        .replace(".A(1) /* param note */", ".A(1), /* param note */\n        .B(2),\n        .C(3)")
    )


def test_verilog_non_ansi_header_and_implicit_named_binding():
    original = "module top(clk); input clk; c u(.p); endmodule\n"
    result = plan_surgical_patch(original, [
        PatchEdit("add_top_port", port="new_in", direction="input"),
        PatchEdit("update_param", instance="u", param_name="N", param_value="2"),
        PatchEdit("rebind_port", instance="u", port="p", expr="new_in"),
    ], language="verilog")
    assert result.ok, result.unpatchable_reasons
    assert result.patched_text == "module top(clk, new_in); input clk; input wire new_in; c #(.N(2)) u(.p(new_in)); endmodule\n"
    assert result.unified_diff.startswith("--- a/wrapper.v\n+++ b/wrapper.v\n")


def test_wire_insertion_stays_in_module_scope_before_conditional_first_instance():
    original = """\
module top;
    // Alternative implementations.
    `ifdef USE_A
    c alt(.p(a));
    `else
    generate for (genvar i=0; i<2; i++) begin : g
        c u(.p(a));
    end endgenerate
    `endif
endmodule
"""
    result = plan_surgical_patch(original, [PatchEdit("add_wire", wire_name="new_net")])
    assert result.ok, result.unpatchable_reasons
    assert result.patched_text == original.replace("    // Alternative", "    logic new_net;\n    // Alternative")


def test_project_diff_applies_effective_bindings_and_declarations():
    old = Project(settings=ProjectSettings(top_module_name="top", wrapper_language="sv"))
    old.instances = {
        "src": InstanceDefinition("src", "producer", resolved_ports=[PortInfo("out", "OUTPUT", width=1)]),
        "sub": InstanceDefinition("sub", "consumer", {"N": "1"}, [
            PortInfo("data", "INPUT", width=1), PortInfo("en", "INPUT", width=1),
            PortInfo("done", "OUTPUT", width=1),
        ]),
    }
    old.add_top_port("a", "INPUT", width=1)
    old.connection_engine.connect("TOP:a", "sub.data")
    new = deepcopy(old)
    new.connection_engine.connect("src.out", "sub.data", replace_existing=True)
    net = new.find_net_by_driver("src.out")
    new.connection_engine.rename_net(net.net_id, "w_data")
    new.connection_engine.set_tie_off("sub.en", "1'b0")
    new._mark_floating_output("sub.done")
    new.instances["sub"].parameter_overrides["N"] = "2"
    new.add_top_port("extra", "INPUT", width=1)
    expected = [
        PatchEdit("rebind_port", instance="src", port="out", expr="w_data"),
        PatchEdit("update_param", instance="sub", param_name="N", param_value="2"),
        PatchEdit("rebind_port", instance="sub", port="data", expr="w_data"),
        PatchEdit("set_tie_off", instance="sub", port="en", expr="1'b0"),
        PatchEdit("set_nc", instance="sub", port="done"),
        PatchEdit("add_wire", wire_name="w_data"),
        PatchEdit("add_top_port", port="extra", direction="input"),
    ]
    assert diff_projects_to_patch_edits(old, new) == expected
    assert not diff_projects_to_patch_edits(new, deepcopy(new))
    original = """\
module top(input logic a);
    producer src (.out());
    consumer #(.N(1)) sub (.data(a), .en(), .done());
endmodule
"""
    result = apply_project_surgical_patch(original, old, new)
    assert result.ok, result.unpatchable_reasons
    assert result.patched_text == """\
module top(input logic a, input logic extra);
    logic w_data;
    producer src (.out(w_data));
    consumer #(.N(2)) sub (.data(w_data), .en(1'b0), .done() /* NC */);
endmodule
"""


def test_wire_only_project_diff_does_not_redeclare_existing_nets():
    old = Project(settings=ProjectSettings(wrapper_language="sv"))
    old.nets["old"] = Net("old", "w_old")
    new = deepcopy(old)
    new.nets["new"] = Net("new", "w_new", width=8)
    assert diff_projects_to_patch_edits(old, new) == [PatchEdit("add_wire", wire_name="w_new", wire_width=8)]
