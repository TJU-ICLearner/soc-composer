import json
import os
from pathlib import Path

import pytest

from rtl_studio.parser.dependency import collect_rtl_files, collect_source_inputs, order_files
from rtl_studio.parser.filelist import parse_filelist
from rtl_studio.parser.hierarchy import analyze_hierarchy
from rtl_studio.parser.reverse_import import reverse_import_top
from rtl_studio.parser.smart_open import analyze_instance, inspect_targets, resolve_design


def write(root, name, contents=""):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    return path


def inspect(*paths, **kwargs):
    return inspect_targets(
        "scan", [{"path": str(path), "kind": "folder" if path.is_dir() else "file", "explicit": True}
                 for path in paths], **kwargs,
    )


def selected(scan):
    return [item for item in scan["candidates"] if item["id"] in scan["selectedIds"]]


def test_hdl_filelist_literals_comments_and_option_diagnostics(tmp_path):
    chip = write(tmp_path, "a + b.sv", "module chip; endmodule\n")
    (tmp_path / "include space+").mkdir()
    (tmp_path / "include2").mkdir()
    manifest = write(tmp_path, "a.f", (
        "# variables and paths\r\n"
        "+define+MASK=8'hff+PAT=4'b1010+UNSIZED='0+HEX='hff+MSG='hello'+K=V+K2 \\\r\n"
        '+incdir+"include space+"+include2 /* ignored\n'
        '# ignored */ "a + b.sv" // ignored\n'
        "-top chip\n"
        "-I\n"
        "-notAFlag missing.sv\n"
        "-f missing_nested.f\n"
    ))
    result = parse_filelist(manifest)
    assert result.rtl_files == [str(chip), str(tmp_path / "missing.sv")]
    assert result.defines == ["MASK=8'hff", "PAT=4'b1010", "UNSIZED='0", "HEX='hff", "MSG=hello", "K=V", "K2"]
    assert result.include_paths == [str(tmp_path / "include space+"), str(tmp_path / "include2")]
    assert result.top_hints == [{"top": "chip", "path": str(manifest), "line": 5, "column": 6}]
    assert [(item["code"], item["line"], item["column"]) for item in result.issues] == [
        ("missing_argument", 6, 1), ("unknown_option", 7, 1), ("missing_file", 7, 11),
        ("missing_file", 8, 4),
    ]
    bad = write(tmp_path, "bad.f", '"a + b.sv"\n  "unclosed\n')
    parsed = parse_filelist(bad)
    assert parsed.rtl_files == [str(chip)]
    assert [(issue["code"], issue["line"], issue["column"]) for issue in parsed.issues] == [
        ("unterminated_quote", 2, 3),
    ]


def test_single_read_only_walk_prunes_and_deduplicates(tmp_path):
    leaf = write(tmp_path, "rtl/pmu.sv", "module pmu(input clk); endmodule\n")
    os.link(leaf, tmp_path / "rtl/pmu_copy.sv")
    (tmp_path / "rtl/loop").symlink_to(tmp_path, target_is_directory=True)
    (tmp_path / "rtl/alias.sv").symlink_to(leaf)
    for name in (".git", "node_modules", ".venv", "out", "build", "sim", "__pycache__"):
        write(tmp_path, f"{name}/invalid.sv", "this file should not be parsed")
    write(tmp_path, "rtl/c_header.h", (
        "#ifndef C_HEADER_H\n#define C_HEADER_H\n#include <stdint.h>\nextern int init_chip(void);\n#endif\n"
    ))
    write(tmp_path, "rtl/foreign.h", "module not_a_verilog_header; endmodule\n")
    write(tmp_path, "rtl/preview.sv", (
        "// RTL Integration Studio\n// Top module  : preview\nmodule preview; endmodule\n"
    ))
    before = {
        str(path): (path.stat().st_mtime_ns, path.read_bytes())
        for path in tmp_path.rglob("*") if path.is_file()
    }
    events = []
    scan = inspect(tmp_path, leaf, on_progress=events.append)
    assert scan["intent"] == "leaf"
    assert [(item["top"], item["path"], item["line"]) for item in selected(scan)] == [("pmu", str(leaf), 1)]
    assert {event["phase"] for event in events} == {"walk", "parse", "elaborate"}
    assert all(event["scanId"] == "scan" for event in events)
    assert scan["inputPaths"] == [str(leaf)]
    assert not scan["truncated"]
    assert str(tmp_path / "rtl/c_header.h") not in collect_rtl_files([tmp_path])
    assert not any(path.endswith(".h") for path in scan["inputPaths"])
    assert not any("invalid.sv" in path for path in collect_rtl_files([tmp_path]))
    assert all(
        (Path(path).stat().st_mtime_ns, Path(path).read_bytes()) == snapshot
        for path, snapshot in before.items()
    )
    assert set(before) == {str(path) for path in tmp_path.rglob("*") if path.is_file()}
    assert json.loads(json.dumps(scan)) == scan


def test_nested_list_and_library_search_match_reverse_import(tmp_path):
    manifest = write(tmp_path, "dut.f", "-F sub/sources.f\n-y lib1 -y lib2 +libext+.sv+.v\n-top soc\n")
    write(tmp_path, "sub/sources.f", '+define+MASK=8\'hff\n"I P.sv"\n')
    wrapper = write(tmp_path, "sub/I P.sv", (
        "module soc(input [7:0] a, output logic y);\n"
        "    cell_ip u_cell(.a(a), .y(y));\n"
        "endmodule\n"
    ))
    cell = write(tmp_path, "lib1/cell_ip.sv", (
        "module cell_ip(input [7:0] a, output logic y); assign y = a == `MASK; endmodule\n"
    ))
    write(tmp_path, "lib2/cell_ip.sv", "module cell_ip(output y); endmodule\n")
    write(tmp_path, "lib1/unused.sv", "module unused; endmodule\n")
    scan = inspect(tmp_path)
    assert scan["intent"] == "wrapper"
    assert [item.get("top") for item in scan["candidates"]] == ["soc"]
    candidate, = selected(scan)
    assert candidate["path"] == str(wrapper) and candidate["children"] == 1
    assert any("-top hint" in reason for reason in candidate["reasons"])
    choice = resolve_design("scan", [candidate["id"]], "wrapper", inspection=scan)
    compiler_input, = choice["inputs"]
    assert compiler_input["rtl_files"] == [str(wrapper), str(cell)]
    assert compiler_input["defines"] == ["MASK=8'hff"]
    assert choice["originalRtl"] == str(wrapper)
    files, options, diagnostics = collect_source_inputs([manifest])
    assert files == compiler_input["rtl_files"]
    assert not diagnostics
    project, report = reverse_import_top(files, "soc", **options)
    assert report.lossless and list(project.instances) == ["u_cell"]
    assert list(project.modules) == ["cell_ip"]


def test_real_multi_ip_playground_preserves_package_boundaries():
    sample = Path(__file__).resolve().parents[1] / "examples/multi_ip_import_demo"
    scan = inspect(sample)
    assert scan["intent"] == "choose"
    assert {item["top"] for item in scan["candidates"] if item["kind"] == "project"} == {
        "my_multi_ip_top", "multi_ip_top",
    }
    scan = inspect(
        sample / "ip_a_mac", sample / "ip_b_sensor", sample / "loose_rtl", sample / "ip_a_mac/mac_top.sv",
    )
    assert scan["intent"] == "composition"
    assert {item["top"] for item in selected(scan)} == {"mac_top", "sensor_hub", "pwm_top", "watchdog"}
    internal = {
        child["module_name"] for candidate in selected(scan)
        for child in scan["hierarchies"][candidate["id"]]["children"]
    }
    assert internal == {"mac_core", "sensor_core", "pwm_core"}
    assert not internal.intersection(item["top"] for item in scan["candidates"])

    # Mixed folder + single file in another folder should not drag in unselected sibling IPs.
    partial = inspect(sample / "ip_a_mac", sample / "loose_rtl/watchdog.v")
    assert partial["intent"] == "composition"
    assert {item["top"] for item in selected(partial)} == {"mac_top", "watchdog"}


def test_ambiguity_never_silently_picks_first(tmp_path):
    # Wrapper + orphan root in same unit must present choice instead of dropping orphan.
    orphan_dir = tmp_path / "wrapper_plus_orphan"
    write(orphan_dir, "sub.sv", "module sub(input a); endmodule\n")
    write(orphan_dir, "top.sv", "module top(input a); sub u(.a(a)); endmodule\n")
    write(orphan_dir, "orphan.sv", "module orphan(input b); endmodule\n")
    scan = inspect(orphan_dir)
    assert scan["intent"] == "choose"
    assert scan["selectedIds"] == []
    assert {item["top"] for item in scan["candidates"]} == {"top", "orphan"}

    # Duplicate module definitions must report duplicate_definition error and require choice.
    dup_dir = tmp_path / "duplicates"
    write(dup_dir, "a.sv", "module dup(input a); endmodule\n")
    write(dup_dir, "b.sv", "module dup(input a, input b); endmodule\n")
    dup_scan = inspect(dup_dir)
    assert dup_scan["intent"] == "choose"
    assert any(issue["code"] == "duplicate_definition" and issue["severity"] == "error" for issue in dup_scan["issues"])

    # Simulation testbench must not silently open as a design wrapper.
    tb_dir = tmp_path / "sim_tb"
    write(tb_dir, "dut.sv", "module dut(input a); endmodule\n")
    write(tb_dir, "tb_dut.sv", "module tb_dut; logic a; dut u(.a(a)); initial $finish; endmodule\n")
    tb_scan = inspect(tb_dir)
    assert tb_scan["intent"] == "choose"
    tb_candidate = next(item for item in tb_scan["candidates"] if item.get("top") == "tb_dut")
    assert "Possible simulation top" in tb_candidate["reasons"]

    # Progress callback cancellation aborts cleanly with zero disk writes.
    class Cancelled(Exception):
        pass

    def cancel_on_parse(event):
        if event["phase"] == "parse":
            raise Cancelled()

    with pytest.raises(Cancelled):
        inspect(orphan_dir, on_progress=cancel_on_parse)


def test_project_priority_real_association_and_invalid_config(tmp_path):
    wrapper = write(tmp_path, "wrapper.sv", "module wrapper(input a); absent u_missing(); endmodule\n")
    unrelated = write(tmp_path, "unrelated.sv", "module unrelated; endmodule\n")
    invalid = write(tmp_path, "invalid.stitch.yaml", "top: [broken\n")
    same_stem = write(tmp_path, "wrapper.composer.yaml", "top: wrapper\noutput: another.sv\n")
    scan = inspect(wrapper)
    assert scan["intent"] == "wrapper"
    assert selected(scan)[0]["unresolved"] == 1
    assert any(issue["path"] == str(invalid) and issue["line"] >= 1 for issue in scan["issues"])
    assert any(issue["code"] == "blackbox" and issue["line"] == 1 for issue in scan["issues"])

    same_stem.write_text("top: wrapper\noutput: wrapper.sv\n", encoding="utf-8")
    scan = inspect(wrapper)
    assert scan["intent"] == "project" and selected(scan)[0]["path"] == str(same_stem)
    assert resolve_design("scan", [], "project", inspection=scan)["projectPath"] == str(same_stem)
    assert inspect(tmp_path)["intent"] == "project"
    assert inspect(same_stem, unrelated)["intent"] == "choose"
    assert inspect(same_stem)["intent"] == "project"
    assert inspect(invalid)["intent"] == "empty"


def test_header_dependency_locations_and_independent_header_module(tmp_path):
    header = write(tmp_path, "chip_defs.svh", "`define WIDTH 4\n")
    consumer = write(tmp_path, "chip.sv", '`include "chip_defs.svh"\nmodule chip(input [`WIDTH-1:0] a); endmodule\n')
    scan = inspect(header)
    item, = selected(scan)
    assert scan["intent"] == "header" and "top" not in item
    assert item["consumers"] == [{"path": str(consumer), "line": 1, "unitId": item["consumers"][0]["unitId"]}]
    module = write(tmp_path, "independent.vh", "module independent(input b); endmodule\n")
    scan = inspect(module)
    assert scan["intent"] == "leaf" and selected(scan)[0]["top"] == "independent"


def test_configuration_conflicts_and_input_changes_require_new_evidence(tmp_path):
    rtl = write(tmp_path, "config.sv", "module core(input [`WIDTH-1:0] a); endmodule\n")
    write(tmp_path, "config_a.f", "+define+WIDTH=8 config.sv\n-top core\n")
    write(tmp_path, "config_b.f", "+define+WIDTH=16 config.sv\n-top core\n")
    scan = inspect(tmp_path)
    assert scan["intent"] == "choose" and scan["selectedIds"] == []
    candidates = [item for item in scan["candidates"] if item.get("top") == "core"]
    assert len(candidates) == 2 and candidates[0]["unitId"] != candidates[1]["unitId"]
    widths = []
    for candidate in candidates:
        resolution = resolve_design("scan", [candidate["id"]], "leaf", inspection=scan)
        widths.append(analyze_instance(resolution["inputs"][0], ["core"])["ports"][0]["width"])
    assert sorted(widths) == [8, 16]
    with pytest.raises(ValueError, match="current scan"):
        resolve_design("scan", ["unknown-id"], "leaf", inspection=scan)
    rtl.write_text("module changed; endmodule\n", encoding="utf-8")
    with pytest.raises(ValueError, match="inputs changed"):
        resolve_design("scan", [candidates[0]["id"]], "leaf", inspection=scan)


def test_limits_apply_to_directory_depth_filelists_libraries_and_includes(tmp_path):
    rtl = write(tmp_path, "wrapper.sv", '`include "rtl/defs.svh"\nmodule wrapper; leaf child(); endmodule\n')
    write(tmp_path, "rtl/defs.svh", "`define USE_CELL 1\n")
    write(tmp_path, "rtl/leaf.sv", "module leaf; endmodule\n")
    assert inspect(tmp_path, limits={"files": 1})["truncated"]
    assert inspect(tmp_path, limits={"depth": 0})["truncated"]
    assert inspect(rtl, limits={"bytes": 1})["truncated"]

    external = tmp_path / "elsewhere"
    manifest = write(tmp_path, "explicit/entry.f", "-F ../elsewhere/closure.f\n")
    write(external, "closure.f", "wrapper.sv -y lib +libext+.sv\n")
    write(external, "wrapper.sv", "module wrapper; leaf child(); endmodule\n")
    write(external, "lib/leaf.sv", "module leaf; endmodule\n")
    scan = inspect(manifest, limits={"files": 3})
    assert scan["truncated"] and scan["intent"] == "choose"
    assert any(issue["code"] == "limit_files" for issue in scan["issues"])
    assert inspect(manifest, limits={"depth": 1})["truncated"]
    good = inspect(manifest)
    assert good["intent"] == "wrapper"
    assert any(issue["code"] == "external_dependency" for issue in good["issues"])
    assert inspect(rtl, limits={"depth": 0})["truncated"]


def test_instance_overrides_target_actual_nested_index_and_keep_disabled_separate(tmp_path):
    rtl = write(tmp_path, "ip.sv", (
        "module cell_ip; endmodule\n"
        "module controller #(parameter int N=1);\n"
        "    for (genvar i=0; i<N; i++) begin : lane\n"
        "        cell_ip u();\n"
        "    end\n"
        "    if (N == 4) begin : extra\n"
        "        missing_optional u_optional();\n"
        "    end\n"
        "endmodule\n"
        "module shell;\n"
        "    for (genvar b=0; b<2; b++) begin : bank\n"
        "        controller #(.N(b+1)) u_control();\n"
        "    end\n"
        "endmodule\n"
    ))
    inputs = {"rtl_files": [str(rtl)], "top": "shell"}
    actual = analyze_instance(inputs, ["shell", "bank[1]", "u_control"])
    assert actual["parameters"] == {"N": "2"}
    assert len(actual["children"]) == 2
    overridden = analyze_instance(inputs, ["shell", "bank[1]", "u_control"], {"N": "3"})
    assert overridden["parameters"] == {"N": "3"}
    assert overridden["parameter_details"][0]["defaultExpr"] == "1"
    assert [child["path_segments"] for child in overridden["children"]] == [
        ["shell", "bank[1]", "u_control", f"lane[{index}]", "u"] for index in range(3)
    ]
    assert all((child["source_line"], child["instance_source_line"]) == (1, 4)
               for child in overridden["children"])
    assert overridden["inactive_instances"][0]["module_name"] == "missing_optional"
    assert not any(issue["code"] == "blackbox" for issue in overridden["issues"])
    report = analyze_hierarchy([rtl], top_modules=["controller"], overrides={"N": "3"}, max_depth=1)
    assert report.truncated and report.roots[0].truncated and report.roots[0].children == []
    with pytest.raises(ValueError, match="Unknown overridable parameter"):
        analyze_instance(inputs, ["bank[1]", "u_control"], {"N_TYPO": "3"})


def test_cross_unit_reference_and_package_dependency_order(tmp_path):
    one = write(tmp_path, "consumer_pkg.sv", "package consumer_pkg; import types_pkg::*; endpackage\n")
    two = write(tmp_path, "types_pkg.sv", "package types_pkg; typedef logic bit_t; endpackage\n")
    wrapper = write(tmp_path, "wrapper.sv", "module wrapper; leaf u(); endmodule\n")
    leaf = write(tmp_path, "leaf.sv", "module leaf; endmodule\n")
    write(tmp_path, "a.f", "wrapper.sv consumer_pkg.sv types_pkg.sv\n")
    write(tmp_path, "b.f", "leaf.sv\n")
    assert order_files(map(str, [one, two, wrapper, leaf])) == list(map(str, [two, one, wrapper, leaf]))
    scan = inspect(tmp_path)
    assert scan["intent"] == "wrapper"
    assert [item["top"] for item in selected(scan)] == ["wrapper"]
    assert scan["hierarchies"][selected(scan)[0]["id"]]["children"][0]["module_name"] == "leaf"
