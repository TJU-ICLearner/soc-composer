from hashlib import sha256

import pytest

from rtl_studio.core.models import ConnectionStatus, InstanceStatus, ModuleParseStatus, PortDirection, PortTypeStatus, ProjectSettings
from rtl_studio.core.project import Project
from rtl_studio.parser.dependency import collect_rtl_files, order_files
from rtl_studio.parser.slang_parser import elaborate_instance, parse_files
from rtl_studio.parser.sync import apply_source_changes, detect_source_changes


def write_rtl(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def test_discovery_order_and_parse(tmp_path):
    include_dir = tmp_path / "inc"
    include_dir.mkdir()
    header = write_rtl(include_dir / "config.svh", "\x60define COMPUTED (\x60BASE + 2)\n")
    second_header = write_rtl(include_dir / "flags.h", "// package ignored;\n")
    package = write_rtl(tmp_path / "types.sv", "package types; typedef logic [2:0] word_t; endpackage\n")
    rtl = write_rtl(tmp_path / "module.sv", """
`include "config.svh"
module indexed import types::*; #(parameter N = `COMPUTED) (
    input logic signed [N-1:0] payload, output word_t flags
);
  helper child();
endmodule
module helper(); endmodule
""")
    old = write_rtl(tmp_path / "legacy.v", "module legacy(out, in); output [0:3] out; input in; endmodule\n")
    write_rtl(tmp_path / "readme.txt", "ignored")
    files = [header, rtl, old, package, second_header]
    assert order_files(files) == [package, rtl, old, header, second_header]
    assert set(collect_rtl_files([tmp_path, rtl])) == {str(path) for path in files}
    original = {path: path.read_bytes() for path in files}
    result = parse_files(order_files(files), [include_dir], ["BASE=6"])
    target = result.modules["indexed"]
    assert target.parse_status == ModuleParseStatus.OK, target.parse_messages
    assert target.is_ansi
    assert target.package_dependencies == ["types"]
    assert target.dependencies == ["helper"]
    assert target.source_hash == sha256(original[rtl]).hexdigest()
    assert target.source_mtime == rtl.stat().st_mtime
    assert str(header) in result.file_fingerprints
    assert target.parameters[0].value_int == 8
    assert [(p.port_name, p.width, p.direction, p.declaration_order) for p in target.ports] == [
        ("payload", 8, PortDirection.INPUT, 0), ("flags", 3, PortDirection.OUTPUT, 1),
    ]
    assert target.ports[0].range == "[7:0]"
    assert target.ports[0].signed
    assert target.ports[1].canonical_type == "types::word_t"
    legacy = result.modules["legacy"]
    assert not legacy.is_ansi
    assert not legacy.ports[0].is_ansi
    assert legacy.ports[0].range == "[0:3]"
    assert {path: path.read_bytes() for path in files} == original


@pytest.fixture
def fifo(tmp_path):
    return write_rtl(tmp_path / "fifo.sv", """
module fifo #(parameter int DEPTH = 256, WIDTH = 32, parameter type T = logic) (
    input logic [WIDTH-1:0] wr_data, output T rd_bit
);
    localparam UNUSED = 0;
endmodule
module required #(parameter W)(input logic [W-1:0] data); endmodule
""")


@pytest.mark.parametrize(("overrides", "width"), [
    ({}, 32), ({"WIDTH": "64"}, 64), ({"WIDTH": "8*2"}, 16),
    ({"WIDTH": "$clog2(DEPTH)"}, 8), ({"WIDTH": "$clog2(DEPTH)", "DEPTH": 1024}, 10),
])
def test_parameter_elaboration(fifo, overrides, width):
    original = fifo.read_bytes()
    result = parse_files([fifo])
    mod = result.modules["fifo"]
    assert [param.name for param in mod.parameters] == ["DEPTH", "WIDTH", "T"]
    assert mod.parameters[1].default_value == "32"
    assert mod.parameters[1].has_default
    assert not result.modules["required"].parameters[0].has_default
    status, message, ports = elaborate_instance("fifo", overrides, [fifo])
    assert status == InstanceStatus.OK, message
    assert ports[0].width == width
    assert ports[0].source_line == mod.ports[0].source_line
    assert fifo.read_bytes() == original


def test_type_parameter_and_parameter_without_default(fifo):
    status, message, ports = elaborate_instance("fifo", {"T": "logic [4:0]"}, [fifo])
    assert status == InstanceStatus.OK, message
    assert ports[1].width == 5
    status, message, ports = elaborate_instance("required", {"W": "12"}, [fifo])
    assert status == InstanceStatus.OK, message
    assert ports[0].width == 12


@pytest.mark.parametrize("overrides", [
    {"WIDTH": "bad_name"}, {"WIDTH": "64 32"}, {"WIDTH": ""},
    {"WIDTH": "16, parameter EXTRA = 1"}, {"UNUSED": "1"}, {"ABSENT": "1"},
])
def test_bad_override_returns_original_ports(fifo, overrides):
    status, message, ports = elaborate_instance("fifo", overrides, [fifo])
    assert status == InstanceStatus.ERROR
    assert message
    assert ports[0].width == 32


def test_unsupported_ports_and_error_isolation(tmp_path):
    file = write_rtl(tmp_path / "ports.sv", """
interface bus; logic value; modport mp(input value); endinterface
module invalid (
    bus.mp iface, input logic [3:0] unpacked [2], input string str,
    input real fraction, input chandle handle, input event ev,
    input missing_pkg::missing_t absent, ref int by_ref, input logic scalar,
    input logic [MISSING_WIDTH-1:0] unknown_width
); endmodule
module healthy(input logic [3:0] d, output bit q); endmodule
""")
    broken = write_rtl(tmp_path / "broken.sv", "module incomplete(input [);")
    result = parse_files([broken, file, tmp_path / "absent.sv"])
    invalid = result.modules["invalid"]
    statuses = {p.port_name: (p.type_status, p.width) for p in invalid.ports}
    assert statuses["iface"] == (PortTypeStatus.UNSUPPORTED_INTERFACE, None)
    for name in ("unpacked", "str", "fraction", "handle", "ev", "by_ref"):
        assert statuses[name] == (PortTypeStatus.UNSUPPORTED_TYPE, None)
    assert statuses["absent"] == (PortTypeStatus.UNRESOLVED_TYPE, None)
    assert statuses["unknown_width"] == (PortTypeStatus.UNKNOWN, None)
    assert statuses["scalar"] == (PortTypeStatus.OK, 1)
    assert invalid.has_unknown_types
    assert invalid.parse_status == ModuleParseStatus.PARTIAL
    assert result.modules["healthy"].parse_status == ModuleParseStatus.OK
    assert result.modules["healthy"].ports[0].width == 4
    assert result.diagnostics


def test_sync_reports_changes_updates_instances_and_preserves_connections(tmp_path):
    producer = write_rtl(tmp_path / "producer.sv", """
module src #(parameter W=8)(output logic [W-1:0] data, output logic done); endmodule
""")
    consumer = write_rtl(tmp_path / "consumer.sv", """
module dst(input logic [15:0] data, input logic done, input logic dropped, input logic mode); endmodule
module disappears; endmodule
""")
    project = Project(settings=ProjectSettings(
        rtl_files=[str(tmp_path)], file_order=[str(consumer), str(producer)],
    ))
    apply_source_changes(project, parse_files([consumer, producer]))
    src = project.add_instance("src", "sender", {"W": "8*2"})
    project.add_instance("dst", "receiver")
    engine = project.connection_engine
    data = engine.connect("sender.data", "receiver.data")
    done = engine.connect("sender.done", "receiver.done")
    dropped = engine.connect("sender.done", "receiver.dropped")
    assert src.resolved_ports[0].width == 16
    assert not detect_source_changes(project).has_changes

    write_rtl(consumer, """
module dst(input logic [31:0] data, input logic done, output bit mode, input logic extra); endmodule
module added; endmodule
""")
    report = detect_source_changes(project)
    assert report.has_changes
    assert report.changed_files == [str(consumer)]
    assert report.added_modules == ["added"]
    assert report.removed_modules == ["disappears"]
    diff = report.port_diffs["dst"]
    assert diff.added_ports == ["extra"]
    assert diff.removed_ports == ["dropped"]
    assert diff.direction_changed_ports == ["mode"]
    assert diff.type_changed_ports == ["mode"]
    assert diff.width_changed_ports == ["data"]
    assert data.status == dropped.status == ConnectionStatus.OK
    assert "disappears" in project.modules
    new_source_bytes = consumer.read_bytes()

    apply_source_changes(project, report.parse_result)
    assert project.modules["dst"].source_hash == sha256(new_source_bytes).hexdigest()
    assert project.connections[data.conn_id].status == ConnectionStatus.STALE
    assert "width" in project.connections[data.conn_id].status_message
    assert project.connections[dropped.conn_id].status == ConnectionStatus.STALE
    assert "does not exist" in project.connections[dropped.conn_id].status_message
    assert project.connections[done.conn_id].status == ConnectionStatus.OK
    assert len(project.connections) == 3
    assert project.instances["sender"].resolved_ports[0].width == 16
    assert consumer.read_bytes() == new_source_bytes

    sender = project.update_instance_parameters("sender", {"W": "32"})
    assert sender.status == InstanceStatus.OK
    assert project.connections[data.conn_id].status == ConnectionStatus.OK
    assert project.undo() == "Update instance parameters"
    assert project.connections[data.conn_id].status == ConnectionStatus.STALE
    assert project.undo() == "Connect endpoints"
    assert dropped.conn_id not in project.connections
    assert project.connections[data.conn_id].status == ConnectionStatus.STALE
    assert project.redo() == "Connect endpoints"
    assert project.connections[dropped.conn_id].status == ConnectionStatus.STALE


def test_sync_detects_header_only_edit(tmp_path):
    header = write_rtl(tmp_path / "defs.vh", "\x60define W 2\n")
    source = write_rtl(tmp_path / "bus.v", "\x60include \"defs.vh\"\nmodule bus(input [\x60W-1:0] x); endmodule\n")
    project = Project(settings=ProjectSettings(rtl_files=[str(source)]))
    apply_source_changes(project, parse_files([source]))
    write_rtl(header, "\x60define W 5\n")
    report = detect_source_changes(project)
    assert report.changed_files == [str(header)]
    assert report.port_diffs["bus"].width_changed_ports == ["x"]
    assert report.parse_result.modules["bus"].ports[0].width == 5
