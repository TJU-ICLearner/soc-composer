import json
from pathlib import Path
from textwrap import dedent

import pytest

from rtl_studio.core.models import ProjectSettings
from rtl_studio.core.project import Project
from rtl_studio.generator.wrapper_gen import WrapperGenerator
from rtl_studio.parser.hierarchy import (
    analyze_hierarchy,
    analyze_project_hierarchy,
    detect_top_candidates,
    format_hierarchy_tree,
)
from rtl_studio.parser.slang_parser import parse_files


def write_rtl(tmp_path, name, source):
    path = tmp_path / name
    path.write_text(dedent(source).lstrip(), encoding="utf-8")
    return path


def test_multilevel_hierarchy_propagates_effective_parameters(tmp_path):
    fifo_rtl = write_rtl(tmp_path, "fifo.sv", """
        module fifo #(parameter longint DATA_WIDTH = 32, parameter int ADDR_WIDTH = 4)
                     (input logic [DATA_WIDTH-1:0] data);
            localparam int DEPTH = 1 << ADDR_WIDTH;
        endmodule
    """)
    chip_rtl = write_rtl(tmp_path, "chip.sv", """
        module apb_slave; endmodule
        module subsys_b;
            apb_slave u_apb();
        endmodule
        module dma_core #(parameter int W = 32);
            fifo #(.DATA_WIDTH(W), .ADDR_WIDTH($clog2(W))) u_fifo(.data('0));
        endmodule
        module subsys_a #(parameter int W = 32);
            dma_core #(.W(W)) u_dma();
        endmodule
        module chip_top;
            subsys_a #(.W(64)) u_sub_a();
            subsys_b u_sub_b();
        endmodule
    """)
    assert detect_top_candidates([chip_rtl, fifo_rtl]) == ["chip_top"]
    report = analyze_hierarchy([chip_rtl, fifo_rtl])

    assert report.top_candidates == ["chip_top"]
    assert report.all_modules == ["apb_slave", "chip_top", "dma_core", "fifo", "subsys_a", "subsys_b"]
    assert report.total_instances == 6
    assert report.max_depth == 4
    assert report.unresolved_modules == []
    assert report.diagnostics == []
    root, = report.roots
    subsystem_a, subsystem_b = root.children
    dma, = subsystem_a.children
    fifo, = dma.children
    apb, = subsystem_b.children
    assert root.instance_name == root.module_name == root.hierarchical_path == "chip_top"
    assert subsystem_a.hierarchical_path == "chip_top.u_sub_a"
    assert subsystem_b.hierarchical_path == "chip_top.u_sub_b"
    assert dma.hierarchical_path == "chip_top.u_sub_a.u_dma"
    assert fifo.hierarchical_path == "chip_top.u_sub_a.u_dma.u_fifo"
    assert apb.hierarchical_path == "chip_top.u_sub_b.u_apb"
    assert dma.parameters == {"W": "64"}
    assert fifo.parameters == {"DATA_WIDTH": "64", "ADDR_WIDTH": "6"}
    assert fifo.port_count == 1
    assert (fifo.source_file, fifo.source_line) == (str(fifo_rtl.resolve()), 1)
    assert root.total_instances == 6
    assert root.max_depth == 4
    assert root.leaf_modules == ["fifo", "apb_slave"]

    truncated = analyze_hierarchy([chip_rtl, fifo_rtl], max_depth=2)
    assert truncated.max_depth == 2
    assert truncated.total_instances == 3
    assert truncated.roots[0].leaf_modules == ["subsys_a", "subsys_b"]


def test_active_generate_branches_and_indexed_instance_arrays(tmp_path):
    rtl = write_rtl(tmp_path, "generate.sv", """
        module cell_ip #(parameter int WIDTH = 8); endmodule
        module idle_ip; endmodule
        module gen_top #(parameter bit ENABLE = 1);
            generate
                if (ENABLE) begin : enabled
                    cell_ip u_enabled();
                end else begin : disabled
                    idle_ip u_disabled();
                    absent_in_inactive_branch u_absent();
                end
                for (genvar lane = 0; lane < 2; lane++) begin : gen_lane
                    cell_ip #(.WIDTH(16 * (lane + 1))) u_lane();
                    cell_ip u_array[3:2][-1:0]();
                end
            endgenerate
        endmodule
    """)
    report = analyze_hierarchy([rtl])
    assert report.top_candidates == ["gen_top"]
    assert report.unresolved_modules == []
    root, = report.roots
    expected = ["enabled.u_enabled"]
    for lane in range(2):
        expected.append(f"gen_lane[{lane}].u_lane")
        expected.extend(
            f"gen_lane[{lane}].u_array[{row}][{col}]"
            for row in (2, 3) for col in (-1, 0)
        )
    assert [child.instance_name for child in root.children] == expected
    assert [child.hierarchical_path for child in root.children] == [
        f"gen_top.{name}" for name in expected
    ]
    lane_widths = [
        child.parameters["WIDTH"] for child in root.children
        if child.instance_name.endswith(".u_lane")
    ]
    assert lane_widths == ["16", "32"]
    assert root.leaf_modules == ["cell_ip"]
    assert report.total_instances == 12
    assert report.max_depth == 2


def test_unknown_modules_are_blackboxes(tmp_path):
    rtl = write_rtl(tmp_path, "clocking.sv", """
        module clock_top(input wire clk);
            vendor_pll_macro u_pll(.refclk(clk)), u_pll_backup(.refclk(clk));
        endmodule
    """)
    report = analyze_hierarchy([rtl])

    assert report.all_modules == ["clock_top"]
    assert report.unresolved_modules == ["vendor_pll_macro"]
    root, = report.roots
    pll, backup = root.children
    assert pll.is_blackbox and backup.is_blackbox
    assert pll.module_name == "vendor_pll_macro"
    assert pll.hierarchical_path == "clock_top.u_pll"
    assert (pll.source_file, pll.source_line) == (str(rtl.resolve()), 2)
    assert root.leaf_modules == ["vendor_pll_macro"]
    assert format_hierarchy_tree(report) == (
        "clock_top (1 port)\n"
        "├── u_pll: vendor_pll_macro [blackbox]\n"
        "└── u_pll_backup: vendor_pll_macro [blackbox]"
    )


def test_independent_ips_and_explicit_top_selection(tmp_path):
    ip_b = write_rtl(tmp_path, "ip_b.sv", """
        module ip_b_top; ip_b_sub u_b(); endmodule
        module ip_b_sub; endmodule
    """)
    ip_a = write_rtl(tmp_path, "ip_a.sv", """
        module ip_a_top; ip_a_sub u_a(); endmodule
        module ip_a_sub; endmodule
    """)
    report = analyze_hierarchy([ip_b, ip_a])

    assert detect_top_candidates([ip_a, ip_b]) == report.top_candidates == ["ip_a_top", "ip_b_top"]
    assert [root.module_name for root in report.roots] == ["ip_a_top", "ip_b_top"]
    assert report.total_instances == 4

    selected = analyze_hierarchy([ip_b, ip_a], top_modules=["ip_a_top"])
    assert selected.top_candidates == report.top_candidates
    assert [root.module_name for root in selected.roots] == ["ip_a_top"]
    assert selected.roots[0].leaf_modules == ["ip_a_sub"]
    assert selected.total_instances == 2

    submodule = analyze_hierarchy([ip_b, ip_a], top_modules=["ip_a_sub"])
    assert [root.module_name for root in submodule.roots] == ["ip_a_sub"]
    assert submodule.max_depth == 1

    unavailable = analyze_hierarchy([ip_b, ip_a], top_modules=["missing_top"])
    assert not unavailable.roots
    assert "missing_top" in "\n".join(unavailable.diagnostics)


def test_project_includes_defines_and_explicit_tops(tmp_path):
    include_dir = tmp_path / "headers"
    include_dir.mkdir()
    header = write_rtl(include_dir, "cell.svh", """
        `ifdef ENABLE_CELL
        module cell_ip #(parameter int WIDTH = `DEFAULT_WIDTH); endmodule
        `endif
    """)
    rtl = write_rtl(tmp_path, "wrapper.sv", """
        `include "cell.svh"
        module wrapper; cell_ip u_cell(); endmodule
    """)
    project = Project(settings=ProjectSettings(
        rtl_files=[str(rtl), str(header)],
        include_paths=[str(include_dir)],
        defines=["-DENABLE_CELL", "DEFAULT_WIDTH=48"],
    ))

    report = analyze_project_hierarchy(project, top_modules=["cell_ip"])
    assert report.top_candidates == ["wrapper"]
    assert report.diagnostics == []
    cell, = report.roots
    assert cell.parameters == {"WIDTH": "48"}
    assert (cell.source_file, cell.source_line) == (str(header.resolve()), 2)


def test_wrapper_instantiates_the_selected_ip_top_without_flattening(tmp_path):
    rtl = write_rtl(tmp_path, "ips.sv", """
        module selected_leaf; endmodule
        module selected_ip; selected_leaf u_internal(); endmodule
        module other_ip; endmodule
    """)
    project = Project(settings=ProjectSettings(
        rtl_files=[str(rtl)], top_module_name="integration_top",
    ))
    project.modules = parse_files(project.ordered_rtl_files()).modules
    project.add_instance("selected_ip", "u_selected")
    wrapper = tmp_path / "integration_top.v"
    wrapper.write_text(WrapperGenerator.generate(project), encoding="utf-8")

    report = analyze_hierarchy([rtl, wrapper], top_modules=["integration_top"])

    assert report.top_candidates == ["integration_top", "other_ip"]
    root, = report.roots
    selected, = root.children
    internal, = selected.children
    assert selected.module_name == "selected_ip"
    assert selected.hierarchical_path == "integration_top.u_selected"
    assert internal.module_name == "selected_leaf"
    assert internal.hierarchical_path == "integration_top.u_selected.u_internal"


def test_generated_acceptance_wrapper_remains_read_only(tmp_path):
    example = Path(__file__).resolve().parents[1] / "examples" / "acceptance_example"
    project_path = example / "acceptance_example.rtlis"
    project = Project.load(project_path)
    wrapper = tmp_path / "acceptance_top.v"
    wrapper.write_text(WrapperGenerator.generate(project), encoding="utf-8")
    files = [*(Path(path) for path in project.ordered_rtl_files()), wrapper]
    source_state = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in [*files, project_path]}

    report = analyze_hierarchy(files)

    assert report.top_candidates == ["acceptance_top"]
    assert report.total_instances == 8
    assert report.max_depth == 2
    assert report.unresolved_modules == []
    root, = report.roots
    assert root.port_count == 23
    children = {child.instance_name: child for child in root.children}
    assert list(children) == [
        "u_clk_gen", "u_rst_ctrl", "u_apb", "u_sram_ctrl", "u_fifo", "u_fifo64", "u_gpio",
    ]
    assert children["u_fifo64"].parameters == {"DATA_WIDTH": "64", "ADDR_WIDTH": "6"}
    assert root.leaf_modules.count("fifo") == 1
    assert json.loads(json.dumps(report.to_dict()))["roots"] == [root.to_dict()]
    tree = format_hierarchy_tree(report)
    assert tree.splitlines()[0] == "acceptance_top (23 ports)"
    assert "├── u_fifo64: fifo (DATA_WIDTH=64, ADDR_WIDTH=6) [8 ports]" in tree
    assert tree.endswith("└── u_gpio: gpio_ctrl [6 ports]")
    names_only = format_hierarchy_tree(report, show_params=False, show_ports=False)
    assert "├── u_fifo64: fifo\n" in names_only
    assert source_state == {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in source_state}


def test_cycles_fall_back_to_ordered_roots(tmp_path):
    rtl = write_rtl(tmp_path, "cycle.sv", """
        module cycle_b; cycle_a u_a(); endmodule
        module cycle_a; cycle_b u_b(); endmodule
    """)
    report = analyze_hierarchy([rtl], max_depth=3)

    assert report.top_candidates == []
    assert [root.module_name for root in report.roots] == ["cycle_a", "cycle_b"]
    assert report.max_depth == 3
    assert report.total_instances == 6
    assert "recursive instantiation" in "\n".join(report.diagnostics)


@pytest.mark.parametrize("source", [None, "", "module broken(input logic ;"])
def test_empty_or_invalid_source_reports_diagnostics(tmp_path, source):
    rtl_files = [] if source is None else [write_rtl(tmp_path, "input.sv", source)]
    report = analyze_hierarchy(rtl_files)

    assert report.diagnostics
    if not source:
        assert report.roots == []
        assert report.top_candidates == []
        assert report.total_instances == report.max_depth == 0
        assert format_hierarchy_tree(report) == ""
    else:
        assert "error" in "\n".join(report.diagnostics)
