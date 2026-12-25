from collections import defaultdict
from math import isfinite
from pathlib import Path

import pytest

from rtl_studio.core.models import Connection, InstanceDefinition, PortInfo
from rtl_studio.core.project import Project
from rtl_studio.schematic import SchematicGraph, build_schematic_graph
from rtl_studio.schematic.layout import MAX_COLUMN_HEIGHT, PIN_ROW_HEIGHT


@pytest.fixture
def acceptance_project():
    path = Path(__file__).resolve().parents[1] / "examples/acceptance_example/acceptance_example.rtlis"
    return Project.load(path)


def _assert_routes(graph):
    for wire in graph.wires:
        source = graph.pins_by_endpoint[wire.source]
        destination = graph.pins_by_endpoint[wire.destination]
        assert len(wire.points) >= 2
        assert wire.points[0] == (source.x, source.y)
        assert wire.points[-1] == (destination.x, destination.y)
        for (x0, y0), (x1, y1) in zip(wire.points, wire.points[1:]):
            assert all(map(isfinite, (x0, y0, x1, y1)))
            assert (x0 == x1) != (y0 == y1)
            for block in graph.blocks:
                right = block.x + block.width
                bottom = block.y + block.height
                if x0 == x1 and block.x < x0 < right:
                    assert max(y0, y1) <= block.y or min(y0, y1) >= bottom
                if y0 == y1 and block.y < y0 < bottom:
                    assert max(x0, x1) <= block.x or min(x0, x1) >= right


def _add_instance(project, name, ports, *, status="OK"):
    return project.add_instance(InstanceDefinition(name, "unit", resolved_ports=ports, status=status))


def test_acceptance_graph(acceptance_project):
    graph = build_schematic_graph(acceptance_project)
    assert [block.kind for block in graph.blocks] == ["TOP_INPUT", "TOP_INOUT", *["INSTANCE"] * 7, "TOP_OUTPUT"]
    assert graph.summary() == "10 block(s) · 66 pins · 35 wire(s) · 25 net(s)"
    assert {wire.net_id for wire in graph.wires} == set(acceptance_project.nets)
    assert graph.skipped_connections == 0
    assert len(graph.net_peers("u_clk_gen.clk_out")) == 6
    assert len(graph.net_wires("u_fifo.clk")) == 6
    assert graph.block_ids_for_endpoint("u_fifo.clk") == {
        "u_clk_gen", "u_rst_ctrl", "u_apb", "u_sram_ctrl", "u_fifo", "u_fifo64", "u_gpio",
    }
    inputs, inouts, *_, outputs = graph.blocks
    assert inputs.column == inouts.column == 0
    assert inouts.y > inputs.y + inputs.height
    assert outputs.column == max(block.column for block in graph.blocks)
    assert [pin.port_name for pin in inputs.pins] == [
        port.port_name for port in acceptance_project.top_ports.values() if port.direction == "INPUT"
    ]
    for block in graph.blocks:
        for pin in block.pins:
            assert graph.pins_by_endpoint[pin.endpoint] is pin
            expected_side = {"TOP_INPUT": "right", "TOP_INOUT": "right", "TOP_OUTPUT": "left"}.get(
                block.kind, "right" if pin.direction == "OUTPUT" else "left",
            )
            assert pin.side == expected_side
            assert pin.x == block.x + (block.width if pin.side == "right" else 0)
    _assert_routes(graph)


def test_feedback_and_same_column_routes():
    project = Project()
    ports = [PortInfo("i", "INPUT", 1), PortInfo("o", "OUTPUT", 1), PortInfo("pad", "INOUT", 1)]
    for name in ("a", "b", "c"):
        _add_instance(project, name, ports)
    project.connection_engine.connect("a.o", "b.i")
    project.connection_engine.connect("b.o", "a.i")
    project.connection_engine.connect("a.pad", "c.pad")

    graph = build_schematic_graph(project)
    blocks = {block.block_id: block for block in graph.blocks}
    assert blocks["a"].column == blocks["c"].column < blocks["b"].column
    assert len(graph.wires) == 3
    for wire in graph.wires[1:]:
        assert len(wire.points) == 6
        assert any(y < min(block.y for block in graph.blocks) or
                   y > max(block.y + block.height for block in graph.blocks) for _, y in wire.points)
    assert graph == build_schematic_graph(project)
    _assert_routes(graph)


def test_height_wrapping_and_dynamic_block_size():
    project = Project()
    ports = [PortInfo(f"long_input_signal_name_{i}", "INPUT", 32) for i in range(10)]
    ports += [PortInfo("long_output_signal_name", "OUTPUT", 32), PortInfo("pad", "INOUT", 1)]
    for index in range(6):
        _add_instance(project, f"inst_{index}", ports)
    _add_instance(project, "sink", [PortInfo("i", "INPUT", 32)])
    project.add_top_port("result", "OUTPUT", width=32)
    project.connection_engine.connect("inst_0.long_output_signal_name", "sink.i")
    project.connection_engine.connect("inst_0.long_output_signal_name", "TOP:result")

    graph = build_schematic_graph(project)
    columns = defaultdict(list)
    for block in graph.blocks:
        columns[block.column].append(block)
        assert block.width >= 200.0
    assert [len(columns[index]) for index in (1, 2, 3, 4, 5)] == [2, 2, 2, 1, 1]
    for index in (1, 2, 3):
        first, last = columns[index]
        assert first.y + first.height < last.y
        assert last.y + last.height - first.y <= MAX_COLUMN_HEIGHT
        assert first.width > 220.0
        assert first.pins[1].y - first.pins[0].y == PIN_ROW_HEIGHT
    _assert_routes(graph)


def test_parallel_forward_wires_have_distinct_tracks():
    project = Project()
    for index in range(3):
        project.add_top_port(f"i{index}", "INPUT")
    _add_instance(project, "unit", [PortInfo(f"i{index}", "INPUT", 1) for index in range(3)])
    for index in range(3):
        project.connection_engine.connect(f"TOP:i{index}", f"unit.i{2 - index}")

    graph = build_schematic_graph(project)
    assert len({wire.points[1][0] for wire in graph.wires}) == 3
    _assert_routes(graph)


def test_pin_states_error_instance_mapping_labels_and_skipped_connections():
    project = Project()
    _add_instance(project, "source", [PortInfo("o", "OUTPUT", 4)])
    mappings = [
        ("FULL", 4, {}, ""),
        ("EXTEND_ZERO", 6, {}, "EXTEND_ZERO"),
        ("EXTEND_SIGN", 6, {}, "EXTEND_SIGN"),
        ("EXTEND_CUSTOM", 6, {"custom_pad": "10"}, "EXTEND_CUSTOM[2'b10]"),
        ("TRUNCATE", 2, {}, "TRUNCATE"),
        ("PART_SELECT", 2, {"msb": 3, "lsb": 2}, "PART_SELECT[3:2]"),
        ("BIT_SELECT", 1, {"msb": 2}, "BIT_SELECT[2]"),
    ]
    ports = [PortInfo(mapping.lower(), "INPUT", width) for mapping, width, _, _ in mappings]
    ports += [PortInfo("tied", "INPUT", 1), PortInfo("unresolved", "INPUT")]
    _add_instance(project, "target", ports, status="ERROR")
    for mapping, _, args, _ in mappings:
        conn = project.connection_engine.connect("source.o", f"target.{mapping.lower()}", mapping, **args)
        if mapping == "TRUNCATE":
            conn.status = "STALE"
            conn.status_message = "Input width changed"
    project.connection_engine.set_tie_off("target.tied", "1'b0")
    project.connections["broken"] = Connection("broken", "source.o", "target.missing", conn.net_id)

    graph = build_schematic_graph(project)
    assert graph.skipped_connections == 1
    assert graph.summary().endswith(" · 1 invalid connection(s) skipped")
    assert len(graph.wires) == 7
    assert [wire.mapping_label for wire in graph.wires] == [expected for _, _, _, expected in mappings]
    assert [wire.mapping_label for wire in graph.wires if wire.is_stale] == ["TRUNCATE"]
    assert graph.blocks[1].is_error and graph.blocks[1].subtitle == "unit · ERROR"
    tied = graph.pins_by_endpoint["target.tied"]
    assert not tied.connected and tied.tie_off == "1'b0" and tied.display_label == "tied"
    assert "Tie-off (1'b0)" in tied.tooltip
    stale = graph.pins_by_endpoint["target.truncate"]
    assert stale.connected and stale.stale and stale.display_label == "truncate[1:0]"
    assert "STALE (Input width changed)" in stale.tooltip
    unresolved = graph.pins_by_endpoint["target.unresolved"]
    assert not unresolved.connected and unresolved.display_label == "unresolved[?]"
    assert unresolved.tooltip.splitlines() == [
        "Endpoint: target.unresolved", "Owner: target", "Direction: INPUT",
        "Width: Unknown", "Type: logic", "State: Unconnected",
    ]
    _assert_routes(graph)


def test_bidirectional_net_routes_n_minus_one_pairs():
    project = Project()
    project.add_top_port("pad", "INOUT", data_type="wire")
    for name in ("a", "b", "c"):
        _add_instance(project, name, [PortInfo("pad", "INOUT", 1, data_type="wire")])
    first = project.connection_engine.connect("TOP:pad", "a.pad")
    project.connection_engine.connect("a.pad", "b.pad")
    project.nets[first.net_id].inout_members.append("c.pad")
    project.connections["redundant"] = Connection(
        "redundant", "TOP:pad", "b.pad", first.net_id, connection_type="TOP_INOUT_TO_INOUT",
    )

    graph = build_schematic_graph(project, bundle_buses=True)
    assert len(graph.wires) == 3
    assert all(wire.is_inout and not wire.is_bundle for wire in graph.wires)
    assert {(wire.net_id, wire.color_index) for wire in graph.wires} == {(first.net_id, 0)}
    assert graph.net_peers("c.pad") == {"TOP:pad", "a.pad", "b.pad"}
    assert graph.net_wires("c.pad") == graph.wires
    _assert_routes(graph)


def test_bus_folding_preserves_connectivity(acceptance_project):
    unfolded = build_schematic_graph(acceptance_project)
    folded = build_schematic_graph(acceptance_project, bundle_buses=True)
    assert folded.bundle_mode
    assert len(folded.wires) < len(unfolded.wires)
    assert folded.summary().endswith(" · 25 net(s)")
    for block_id, prefix, count in (("u_sram_ctrl", "sram", 4), ("u_apb", "apb", 3), ("u_fifo64", "fifo64", 3)):
        member_wires = [wire for wire in unfolded.wires if wire.source.startswith("TOP:")
                        and wire.destination.startswith(f"{block_id}.")]
        wires = [wire for wire in folded.wires if wire.source.startswith("TOP:")
                 and wire.destination.startswith(f"{block_id}.")]
        assert len(wires) == 1
        bundle = wires[0]
        assert bundle.is_bundle and bundle.bundle_count == len(member_wires) == count
        assert bundle.bundle_nets == [wire.net_name for wire in member_wires]
        assert bundle.mapping_label == f"{prefix} ({count} signals)"
        for member in member_wires:
            assert bundle in folded.net_wires(member.source)
            assert bundle in folded.net_wires(member.destination)
    for endpoint in unfolded.pins_by_endpoint:
        assert folded.net_peers(endpoint) == unfolded.net_peers(endpoint)
        assert folded.block_ids_for_endpoint(endpoint) == unfolded.block_ids_for_endpoint(endpoint)
    _assert_routes(folded)


def test_fallback_folding_and_stale_exclusion():
    project = Project()
    names = ["ready", "valid", "data", "request"]
    _add_instance(project, "producer", [PortInfo(name, "OUTPUT", 1) for name in names])
    _add_instance(project, "consumer", [PortInfo(name, "INPUT", 1) for name in names])
    for name in names:
        conn = project.connection_engine.connect(f"producer.{name}", f"consumer.{name}")
        project.nets[conn.net_id].net_name = name
    conn.status = "STALE"

    graph = build_schematic_graph(project, bundle_buses=True)
    bundle, stale = graph.wires
    assert bundle.mapping_label == "bus (3 signals)"
    assert bundle.bundle_nets == names[:3]
    assert stale.is_stale and not stale.is_bundle
    assert graph.net_peers("consumer.request") == {"producer.request"}


def test_empty_project():
    graph = build_schematic_graph(Project())
    assert graph == SchematicGraph([], [], {})
    assert graph.summary() == "0 block(s) · 0 pins · 0 wire(s) · 0 net(s)"
    assert graph.net_peers("missing") == set()
    assert graph.net_wires("missing") == []
    assert graph.block_ids_for_endpoint("missing") == set()
