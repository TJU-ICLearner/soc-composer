from rtl_studio.core.models import InstanceStatus, ModuleParseStatus, PortDirection, PortTypeStatus
from rtl_studio.core.project import Project
from rtl_studio.parser.dependency import collect_source_inputs, order_files
from rtl_studio.parser.filelist import parse_filelist
from rtl_studio.parser.slang_parser import elaborate_instance, parse_files


def write(root, name, contents=""):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    return path


def test_filelist_expands_environment_and_preserves_path_tokens(tmp_path, monkeypatch):
    root = write(tmp_path, "ip.f", """
        # Comment with bogus.sv
        $RTL_DIR//top.sv /* more bogus.sv */
        "${IP_ROOT}/rtl/with spaces//and # signs.sv" // End of line comment
        ${IP_ROOT}/rtl/tag#name.sv
        -f "${IP_ROOT}/lists/nested file.f"
        +incdir+$IP_ROOT/a+b+"$RTL_DIR/inc space"
        -I "$RTL_DIR/inc space"
        +define+W=32+EN -D OFFSET=4 -D'MESSAGE="https://host/#tag"'
        -y $RTL_DIR/libs -v "${IP_ROOT}/library cells/cell.v" +libext+.sv+.v
    """)
    main = write(tmp_path, "rtl/top.sv")
    quoted = write(tmp_path, "rtl/with spaces/and # signs.sv")
    tagged = write(tmp_path, "rtl/tag#name.sv")
    nested = write(tmp_path, "lists/nested file.f", "$RTL_DIR/nested.sv\n")
    nested_source = write(tmp_path, "rtl/nested.sv")
    explicit_library = write(tmp_path, "library cells/cell.v")
    discovered_library = write(tmp_path, "rtl/libs/helper.sv")
    write(tmp_path, "rtl/libs/header.svh")
    includes = [tmp_path / "a", tmp_path / "b", tmp_path / "rtl/inc space"]
    for directory in includes:
        directory.mkdir()
    monkeypatch.setenv("IP_ROOT", str(tmp_path / "overridden"))
    monkeypatch.setenv("RTL_DIR", "rtl")

    result = parse_filelist(root, env={"IP_ROOT": str(tmp_path)})
    assert result.rtl_files == list(map(str, [main, quoted, tagged, nested_source]))
    assert result.nested_filelists == [str(nested)]
    assert result.include_paths == list(map(str, includes))
    assert result.defines == ["W=32", "EN", "OFFSET=4", 'MESSAGE="https://host/#tag"']
    assert result.lib_files == [str(explicit_library)]
    assert result.lib_dirs == [str(discovered_library.parent)]
    assert result.lib_exts == [".sv", ".v"]
    assert result.warnings == []

    monkeypatch.setenv("IP_ROOT", str(tmp_path))
    files, options, warnings = collect_source_inputs([root])
    assert files == [*result.rtl_files, str(explicit_library), str(discovered_library)]
    assert options == {"include_paths": result.include_paths, "defines": result.defines}
    assert warnings == []


def test_nested_filelist_paths_use_invocation_fallback_and_strict_local_contexts(tmp_path, monkeypatch):
    root = write(tmp_path, "lists/ip.f", "-f nested/shared.f -F ${LIST_DIR}/shared.f -F $LIST_DIR/strict.f\n")
    write(tmp_path, "nested/shared.f", "same.sv local.sv -I inc -v libs/cell.v -y libs rtl/*.sv -f followup.f\n")
    write(tmp_path, "nested/followup.f", "followup.sv -F ../lists/ip.f\n")
    write(tmp_path, "nested/strict.f", "root_only.sv -I root_inc\n")
    for name in (
        "same.sv", "nested/same.sv", "nested/local.sv", "nested/followup.sv",
        "nested/rtl/glob.sv", "root_only.sv", "nested/libs/cell.v",
    ):
        write(tmp_path, name)
    for name in ("inc", "nested/inc", "root_inc"):
        (tmp_path / name).mkdir()
    monkeypatch.setenv("LIST_DIR", "../nested")

    result = parse_filelist(root, base_dir=tmp_path)
    assert result.rtl_files == [str(tmp_path / path) for path in (
        "same.sv", "nested/local.sv", "nested/rtl/glob.sv", "nested/followup.sv",
        "nested/same.sv", "nested/root_only.sv",
    )]
    assert result.nested_filelists == [str(tmp_path / path) for path in (
        "nested/shared.f", "nested/followup.f", "lists/ip.f", "nested/strict.f",
    )]
    assert result.include_paths == [str(tmp_path / path) for path in ("inc", "nested/inc", "nested/root_inc")]
    assert result.lib_files == [str(tmp_path / "nested/libs/cell.v")]
    assert result.lib_dirs == [str(tmp_path / "nested/libs")]
    assert len(result.warnings) == 3
    assert any("cycle" in warning for warning in result.warnings)
    assert any("missing file" in warning and "nested/root_only.sv" in warning for warning in result.warnings)
    assert any("missing directory" in warning and "nested/root_inc" in warning for warning in result.warnings)


def test_filelist_ip_uses_package_widths_in_ports_and_parameter_overrides(tmp_path):
    filelist = write(tmp_path, "bus_bridge.f", "bridge.sv -v pkg/bus_pkg.sv\n")
    bridge = write(tmp_path, "bridge.sv", """
module qualified(output logic [bus_pkg::DATA_W-1:0] data); endmodule
import bus_pkg::*;
module bus_bridge #(parameter int WIDTH = ADDR_W) (
    input logic [WIDTH-1:0] addr,
    output logic [DATA_W-1:0] data
); endmodule
""")
    package = write(tmp_path, "pkg/bus_pkg.sv", """
package bus_pkg;
    localparam int ADDR_W = 32;
    localparam int DATA_W = 64;
endpackage
""")
    project = Project()
    ip = project.import_ip(filelist, auto_instantiate=True)

    assert ip.diagnostics == []
    assert ip.top_module == "bus_bridge"
    assert project.ordered_rtl_files() == list(map(str, [package, bridge]))
    for name, widths in (("qualified", [64]), ("bus_bridge", [32, 64])):
        module = project.modules[name]
        assert module.parse_status == ModuleParseStatus.OK, module.parse_messages
        assert module.package_dependencies == ["bus_pkg"]
        assert [port.width for port in module.ports] == widths
        assert all(port.type_ok for port in module.ports)
    assert [port.width for port in project.instances["u_bus_bridge"].resolved_ports] == [32, 64]

    status, message, ports = elaborate_instance("bus_bridge", {"WIDTH": "bus_pkg::DATA_W"}, ip.rtl_files)
    assert status == InstanceStatus.OK, message
    assert [port.width for port in ports] == [64, 64]


def test_interface_ports_preserve_metadata_and_order_definitions_first(tmp_path):
    leaf = write(tmp_path, "axi_sub.sv", """
module axi_sub (input logic clk, apb_if.slave s_apb, apb_if m_apb, interface generic_bus);
endmodule
""")
    interface = write(tmp_path, "apb_if.sv", """
interface apb_if (input logic clk);
    logic [bus_pkg::ADDR_W-1:0] addr;
    logic ready;
    modport slave (input addr, output ready);
endinterface
""")
    package = write(tmp_path, "bus_pkg.sv", "package bus_pkg; localparam int ADDR_W = 32; endpackage\n")
    decoy = write(tmp_path, "helper.sv", 'module helper; localparam string S = "endinterface"; endmodule\n')
    header = write(tmp_path, "notes.svh", "// interface decoy; endinterface\n")

    files = [decoy, leaf, interface, header, package]
    assert order_files(files) == [package, interface, decoy, leaf, header]
    parsed = parse_files(files)
    assert parsed.diagnostics == []
    assert set(parsed.modules) == {"axi_sub", "helper"}
    module = parsed.modules["axi_sub"]
    assert module.parse_status == ModuleParseStatus.PARTIAL
    assert module.has_inout
    clk, slave, whole, generic = module.ports
    assert (clk.port_name, clk.direction, clk.width, clk.type_ok) == ("clk", PortDirection.INPUT, 1, True)
    for index, (port, name, data_type, canonical_type) in enumerate((
        (slave, "s_apb", "interface:apb_if.slave", "apb_if.slave"),
        (whole, "m_apb", "interface:apb_if", "apb_if"),
        (generic, "generic_bus", "interface", "interface"),
    ), start=1):
        assert (port.port_name, port.data_type, port.canonical_type) == (name, data_type, canonical_type)
        assert port.direction == PortDirection.INOUT
        assert port.width is None
        assert port.type_status == PortTypeStatus.UNSUPPORTED_INTERFACE
        assert not port.type_ok
        assert port.declaration_order == index
    status, message, ports = elaborate_instance("axi_sub", {}, files)
    assert status == InstanceStatus.OK, message
    assert ports == module.ports
