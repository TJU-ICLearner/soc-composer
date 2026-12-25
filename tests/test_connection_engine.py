import pytest

from rtl_studio.core.connection_engine import ConnectionValidationError
from rtl_studio.core.models import ConnectionStatus, ConnectionType, ModuleDefinition, NetType, PortInfo, PortTypeStatus
from rtl_studio.core.project import Project


@pytest.fixture
def project():
    project = Project()
    project.modules["io"] = ModuleDefinition("io", ports=[
        PortInfo("din", "input", 8), PortInfo("dout", "output", 8),
        PortInfo("signed_out", "output", 8, signed=True),
        PortInfo("named_out", "output", 8, canonical_type="pkg::out_t"),
        PortInfo("named_in", "input", 8, canonical_type="pkg::in_t"),
        PortInfo("pad", "inout", 8), PortInfo("wide_pad", "inout", 16),
        PortInfo("unresolved", "input", type_status=PortTypeStatus.UNRESOLVED_TYPE, type_reason="absent pkg"),
        PortInfo("unknown", "input", type_status=PortTypeStatus.UNKNOWN),
        PortInfo("wide_in", "input", 10),
    ])
    for name in ("a", "b", "c", "d"):
        project.add_instance("io", name)
    project.add_top_port("incoming", "input", width=8)
    project.add_top_port("outgoing", "output", width=8)
    project.add_top_port("shared", "inout", width=8)
    return project


@pytest.mark.parametrize(("src", "dst", "mapping", "title", "code"), [
    ("ghost.z", "ghost.z", "oops", "Invalid Width Mapping", "WIDTH_MISMATCH"),
    ("ghost.z", "ghost.z", "FULL", "Unknown Source Endpoint", "UNKNOWN_ENDPOINT"),
    ("a.dout", "b.missing", "FULL", "Unknown Target Endpoint", "UNKNOWN_ENDPOINT"),
    ("a.pad", "a.pad", "FULL", "Direction Mismatch", "DIRECTION_MISMATCH"),
    ("a.din", "b.unresolved", "FULL", "Direction Mismatch", "DIRECTION_MISMATCH"),
    ("a.pad", "b.din", "FULL", "Direction Mismatch", "DIRECTION_MISMATCH"),
    ("TOP:incoming", "TOP:outgoing", "FULL", "Direction Mismatch", "DIRECTION_MISMATCH"),
    ("a.dout", "b.unresolved", "FULL", "Unresolved Type", "UNRESOLVED_TYPE"),
    ("a.dout", "b.unknown", "FULL", "Unknown Width", "UNKNOWN_WIDTH"),
    ("a.dout", "b.wide_in", "FULL", "Width Mismatch", "WIDTH_MISMATCH"),
    ("a.pad", "b.wide_pad", "EXTEND_ZERO", "Inout Conflict", "INOUT_CONFLICT"),
    ("a.pad", "b.wide_pad", "FULL", "Width Mismatch", "WIDTH_MISMATCH"),
    ("a.named_out", "b.named_in", "FULL", "Type Mismatch", "TYPE_MISMATCH"),
])
def test_validation_order_and_errors(project, src, dst, mapping, title, code):
    result = project.connection_engine.validate(src, dst, mapping)
    assert not result.ok
    assert result.title == title
    assert result.error_code == code
    assert result.message


def test_validation_warnings_and_mappings(project):
    engine = project.connection_engine
    assert "signedness" in engine.validate("a.signed_out", "b.din").warnings[0]
    assert "named type" in engine.validate("a.named_out", "b.din").warnings[0]
    conn = engine.connect("a.dout", "b.wide_in", "EXTEND_CUSTOM", custom_pad="2'B1X")
    assert conn.mapping_custom == "2'b1x"
    assert engine.update_connection_mapping(conn.conn_id, "EXTEND_ZERO").mapping_custom == ""
    assert conn.status == ConnectionStatus.OK
    with pytest.raises(ConnectionValidationError, match="Width Mismatch"):
        engine.update_connection_mapping(conn.conn_id, "FULL")
    assert project.connections[conn.conn_id].width_mapping == "EXTEND_ZERO"


def test_fanout_and_replace_existing_in_one_undo(project):
    engine = project.connection_engine
    first = engine.connect("a.dout", "b.din")
    second = engine.connect("a.dout", "c.din")
    assert first.net_id == second.net_id
    assert project.nets[first.net_id].sinks == ["b.din", "c.din"]
    assert engine.validate("a.dout", "b.din").title == "Already Connected"
    assert engine.validate("d.dout", "b.din").title == "Multiple Drivers"
    with pytest.raises(ConnectionValidationError, match="Width Mismatch"):
        engine.connect("d.dout", "b.din", "TRUNCATE", replace_existing=True)
    assert set(project.connections) == {first.conn_id, second.conn_id}
    replacement = engine.connect("d.dout", "b.din", replace_existing=True)
    assert set(project.connections) == {second.conn_id, replacement.conn_id}
    assert project.undo() == "Connect endpoints"
    assert set(project.connections) == {first.conn_id, second.conn_id}
    assert project.redo() == "Connect endpoints"
    engine.disconnect(replacement.conn_id)
    assert replacement.net_id not in project.nets


def test_tie_off_excludes_drivers_and_follows_endpoint(project):
    engine = project.connection_engine
    for ref, expr in [("b.din", " "), ("a.dout", "'0"), ("TOP:incoming", "'0"), ("b.unresolved", "'0")]:
        with pytest.raises(ValueError):
            engine.set_tie_off(ref, expr)
    engine.set_tie_off("b.din", "8'h0")
    assert engine.validate("a.dout", "b.din", "TRUNCATE").title == "Tie-off Conflict"
    project.rename_instance("b", "b_new")
    assert project.tie_offs == {"b_new.din": "8'h0"}
    engine.clear_tie_off("b_new.din")
    engine.connect("a.dout", "b_new.din")
    with pytest.raises(ValueError, match="Tie-off Conflict"):
        engine.set_tie_off("b_new.din", "'0")
    engine.disconnect_endpoint("b_new.din")
    assert not project.nets
    engine.set_tie_off("b_new.din", "8'h1")
    project.remove_instance("b_new")
    assert not project.tie_offs


def test_inout_merge_split_and_dissolve(project):
    engine = project.connection_engine
    first = engine.connect("TOP:shared", "a.pad")
    second = engine.connect("b.pad", "c.pad")
    bridge = engine.connect("a.pad", "b.pad")
    assert first.connection_type == ConnectionType.TOP_INOUT_TO_INOUT
    assert len(project.nets) == 1
    net = project.nets[first.net_id]
    assert net.net_type == NetType.INOUT
    assert net.inout_members == ["TOP:shared", "a.pad", "b.pad", "c.pad"]
    assert second.net_id == net.net_id
    assert engine.validate("c.pad", "TOP:shared").title == "Already Connected"
    engine.disconnect(bridge.conn_id)
    assert len(project.nets) == 2
    assert len({conn.net_id for conn in project.connections.values()}) == 2
    engine.disconnect_endpoint("b.pad")
    assert len(project.nets) == 1
    engine.disconnect(first.conn_id)
    assert not project.nets
    assert not project.connections


def test_top_output_idempotency_conflicts_and_net_rename(project):
    engine = project.connection_engine
    project.add_top_port("dout", "input")
    exported = engine.output_to_top_port("a.dout")
    assert exported.port_name == "a_dout"
    history_length = len(project._undo_stack)
    assert engine.output_to_top_port("a.dout") is exported
    assert len(project._undo_stack) == history_length
    net = project.find_net_by_driver("a.dout")
    assert net.net_name == "a_dout"
    engine.rename_net(net.net_id, "bus_export")
    engine.rename_net(net.net_id, exported.port_name)
    assert net.net_name == exported.port_name
    with pytest.raises(ValueError):
        engine.rename_net(net.net_id, "incoming")


def test_disconnect_releases_unattached_top_port_name(project):
    engine = project.connection_engine
    exported = engine.connect("a.dout", "TOP:outgoing")
    sink = engine.connect("a.dout", "b.din")
    assert project.nets[sink.net_id].net_name == "outgoing"
    engine.disconnect(exported.conn_id)
    assert project.nets[sink.net_id].net_name == "dout"
    assert "outgoing" in project.top_ports


def test_top_input_replace_and_atomic_tie_off_rollback(project):
    engine = project.connection_engine
    original = engine.connect("a.dout", "b.din")
    with pytest.raises(ConnectionValidationError, match="Multiple Drivers"):
        engine.input_from_top_port("b.din")
    assert "din" not in project.top_ports
    exported = engine.input_from_top_port("b.din", replace_existing=True)
    assert exported.port_name == "din"
    newest = engine.input_from_top_port("b.din", replace_existing=True)
    assert newest.port_name == "b_din"
    assert project.undo() == "Connect input from top port"
    assert "b_din" not in project.top_ports
    assert project.undo() == "Connect input from top port"
    assert original.conn_id in project.connections
    assert "din" not in project.top_ports
    engine.set_tie_off("c.din", "8'h0")
    with pytest.raises(ConnectionValidationError, match="Tie-off Conflict"):
        engine.input_from_top_port("c.din", replace_existing=True)
    assert "din" not in project.top_ports
    assert project.tie_offs["c.din"] == "8'h0"
