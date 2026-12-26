import re

import pytest

from rtl_studio.core.models import ModuleDefinition, Net, ParameterInfo, PortInfo
from rtl_studio.core.project import Project
from rtl_studio.generator.wrapper_gen import DrcBlockedError, GenerationOptions, WrapperGenerator, normalize_output_path


def output_project():
    project = Project("Example")
    project.modules["cell_a"] = ModuleDefinition("cell_a", ports=[
        PortInfo("src", "input", 8, signed=True, declaration_order=0),
        PortInfo("dst", "output", 8, signed=True, declaration_order=1),
        PortInfo("one", "output", 1, "[0:0]", declaration_order=2),
    ])
    project.add_instance("cell_a", "u_cell")
    return project


@pytest.mark.parametrize(("language", "ansi", "kind"), [
    ("verilog", True, "wire"), ("verilog", False, "wire"), ("sv", True, "logic"),
    ("systemverilog", False, "logic"),
])
def test_ansi_and_non_ansi_ports_and_extension(tmp_path, language, ansi, kind):
    project = output_project()
    engine = project.connection_engine
    engine.input_from_top_port("u_cell.src")
    engine.output_to_top_port("u_cell.dst")
    engine.output_to_top_port("u_cell.one")
    options = GenerationOptions(top_module_name="top", language=language, ansi_style=ansi)
    output = WrapperGenerator.save(project, tmp_path / "nested" / "wrapper.txt", options)
    assert output == normalize_output_path(tmp_path / "nested" / "wrapper.txt", language)
    assert output.suffix == (".v" if language == "verilog" else ".sv")
    assert not output.with_suffix(output.suffix + ".tmp").exists()
    code = output.read_text()
    assert re.search(rf"input\s+{kind}\s+signed\s+\[7:0\]\s+src", code)
    assert re.search(rf"output\s+{kind}\s+signed\s+\[7:0\]\s+dst", code)
    assert "[0:0]" not in code
    assert ("module top (\n    src,\n    dst,\n    one\n);" in code) == (not ansi)
    assert "DRC STATUS : PASSED (0 error(s), 0 warning(s))" in code
    assert "Project     : Example" in code
    assert "assign " not in code and not re.search(r"^\s*(wire|logic)\s", code, re.MULTILINE)
    assert re.search(r"\.dst\s+\(dst\)", code)


def test_reused_top_input_and_output_with_extra_assignments():
    project = output_project()
    engine = project.connection_engine
    engine.input_from_top_port("u_cell.src")
    engine.output_to_top_port("u_cell.dst")
    project.add_top_port("z_trimmed", "output", width=4)
    project.add_top_port("a_other", "output", width=8)
    engine.connect("u_cell.dst", "TOP:z_trimmed", "TRUNCATE")
    engine.connect("u_cell.dst", "TOP:a_other")
    code = WrapperGenerator.generate(project)
    assert not re.search(r"^\s+wire\s", code, re.MULTILINE)
    assert "assign dst" not in code
    assert "assign a_other = dst;" in code
    assert "assign z_trimmed = dst[3:0];" in code
    assert code.index("assign a_other") < code.index("assign z_trimmed")


def test_internal_wire_deduplication_and_numeric_order():
    project = output_project()
    engine = project.connection_engine
    engine.set_tie_off("u_cell.src", "8'h00")
    engine.output_to_top_port("u_cell.dst")
    engine.output_to_top_port("u_cell.one")
    first = project.find_net_by_driver("u_cell.dst")
    second = project.find_net_by_driver("u_cell.one")
    first.net_name, first.net_id = "u_cell", "net_10"
    second.net_name, second.net_id = "u_cell_2", "net_2"
    project.nets = {first.net_id: first, second.net_id: second}
    for conn in project.connections.values():
        conn.net_id = first.net_id if conn.source == first.driver else second.net_id
    code = WrapperGenerator.generate(project, GenerationOptions(language="sv"))
    assert "logic u_cell_2;" in code
    assert "logic signed [7:0] u_cell_3;" in code
    assert code.index("logic u_cell_2;") < code.index("logic signed [7:0] u_cell_3;")
    assert "assign dst = u_cell_3;" in code
    assert "assign one = u_cell_2;" in code
    assert re.search(r"\.src\s+\(8'h00\)", code)


@pytest.mark.parametrize(("mapping", "sw", "dw", "msb", "lsb", "pad", "rendered"), [
    ("FULL", 4, 4, None, None, "", "bus"),
    ("EXTEND_ZERO", 4, 6, None, None, "", "{{2{1'b0}}, bus}"),
    ("EXTEND_SIGN", 4, 6, None, None, "", "{{2{bus[3]}}, bus}"),
    ("EXTEND_CUSTOM", 4, 6, None, None, "2'B1X", "{2'b1x, bus}"),
    ("TRUNCATE", 4, 2, None, None, "", "bus[1:0]"),
    ("PART_SELECT", 4, 2, 3, 2, "", "bus[3:2]"),
    ("BIT_SELECT", 4, 1, None, 2, "", "bus[2]"),
])
def test_all_width_mappings_in_wrapper(mapping, sw, dw, msb, lsb, pad, rendered):
    project = Project()
    project.modules["producer"] = ModuleDefinition("producer", ports=[PortInfo("bus", "output", sw)])
    project.modules["consumer"] = ModuleDefinition("consumer", ports=[PortInfo("data_in", "input", dw)])
    project.add_instance("producer", "u_producer")
    project.add_instance("consumer", "u_consumer")
    project.connection_engine.connect("u_producer.bus", "u_consumer.data_in", mapping, msb, lsb, pad)
    code = WrapperGenerator.generate(project)
    assert f".data_in ({rendered})" in code
    assert "wire [3:0] bus;" in code


@pytest.mark.parametrize("language", ["verilog", "sv"])
def test_inout_top_reuse_and_internal_wire(language):
    project = Project()
    project.modules["pads"] = ModuleDefinition("pads", ports=[
        PortInfo("gpio_a", "inout", 8), PortInfo("gpio_b", "inout", 8, declaration_order=1),
    ])
    for name in ("u_a", "u_b"):
        project.add_instance("pads", name)
    project.add_top_port("shared", "inout", width=8)
    engine = project.connection_engine
    engine.connect("TOP:shared", "u_a.gpio_a")
    engine.connect("u_a.gpio_a", "u_b.gpio_a")
    engine.connect("u_a.gpio_b", "u_b.gpio_b")
    code = WrapperGenerator.generate(project, GenerationOptions(language=language))
    assert "inout wire [7:0] shared" in code
    assert code.count(".gpio_a (shared)") == 2
    assert code.count(".gpio_b (gpio_b)") == 2
    assert "wire [7:0] gpio_b;" in code
    assert sum(line.strip() == "wire [7:0] shared;" for line in code.splitlines()) == 0


def test_parameter_and_instance_order_and_empty_ports():
    project = Project()
    project.modules["cell_m"] = ModuleDefinition("cell_m", parameters=[
        ParameterInfo("WIDTH"), ParameterInfo("DEPTH"), ParameterInfo("ALPHA"), ParameterInfo("BETA"),
    ])
    first = project.add_instance("cell_m", "u_second")
    first.parameter_overrides = {"BETA": "7", "DEPTH": "8", "WIDTH": "8*2", "ALPHA": "1"}
    project.add_instance("cell_m", "u_first")
    code = WrapperGenerator.generate(project, GenerationOptions(top_module_name="top", emit_header=False))
    assert code.startswith("module top ();")
    assert ".WIDTH (8*2)" in code
    assert [item for item in re.findall(r"\.(\w+)\s+\(", code)] == ["WIDTH", "DEPTH", "ALPHA", "BETA"]
    assert code.index("u_second ();") < code.index("u_first ();")
    first.parameter_overrides["TYPO"] = "9"
    with pytest.raises(DrcBlockedError):
        WrapperGenerator.generate(project, GenerationOptions(top_module_name="top", emit_header=False))
    assert ".TYPO" not in WrapperGenerator.preview(project, GenerationOptions(top_module_name="top", emit_header=False))


def test_drc_block_preview_and_force_header(tmp_path):
    project = output_project()
    no_header = GenerationOptions(emit_header=False, include_drc_status=False)
    path = tmp_path / "new.v"
    with pytest.raises(DrcBlockedError):
        WrapperGenerator.generate(project, no_header)
    with pytest.raises(DrcBlockedError):
        WrapperGenerator.save(project, path, no_header)
    assert not path.exists()
    preview = WrapperGenerator.preview(project, no_header)
    assert preview.startswith("// RTL Integration Studio")
    assert "// DRC STATUS : NOT PASSED - 1 error(s) remain - FORCE GENERATED WRAPPER" in preview
    code = WrapperGenerator.save(project, path, GenerationOptions(
        force=True, emit_header=False, include_drc_status=False,
    )).read_text()
    assert "WARNING: DRC NOT PASSED - THIS WRAPPER WAS FORCE GENERATED WITH UNRESOLVED DRC ERRORS" in code
    assert re.search(r"\.src\s+\(\)", code)


def test_floating_output_with_empty_net_has_no_internal_wire():
    project = output_project()
    project.connection_engine.set_tie_off("u_cell.src", "8'h00")
    project.nets["empty"] = Net("empty", "no_sinks", width=8, signed=True, driver="u_cell.dst")
    code = WrapperGenerator.generate(project)
    assert "no_sinks" not in code
    assert re.search(r"\.dst\s+\(\)", code)


def test_generation_does_not_overwrite_an_imported_source(tmp_path):
    rtl = tmp_path / "cell.v"
    rtl.write_text("module cell_m; endmodule\n")
    project = Project()
    project.modules["cell_m"] = ModuleDefinition("cell_m", source_file=str(rtl))
    with pytest.raises(ValueError, match="overwrite imported RTL"):
        WrapperGenerator.save(project, rtl)
    assert rtl.read_text() == "module cell_m; endmodule\n"
    with pytest.raises(ValueError, match="Unsupported wrapper language"):
        normalize_output_path(rtl, "vhdl")
