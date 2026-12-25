import pytest

from rtl_studio.checker.drc import DrcChecker, DrcSeverity
from rtl_studio.core.models import (
    Connection, ConnectionStatus, InstanceStatus, ModuleDefinition, Net,
    NetType, PortInfo, PortTypeStatus, Waiver, WidthMapping,
)
from rtl_studio.core.project import Project
from rtl_studio.generator.wrapper_gen import DrcBlockedError, WrapperGenerator


@pytest.fixture
def project():
    project = Project()
    project.modules["cell_m"] = ModuleDefinition("cell_m", ports=[
        PortInfo("data_in", "input", 8), PortInfo("data_out", "output", 8),
        PortInfo("pad", "inout", 8),
    ])
    for name in ("a", "b", "c", "d"):
        project.add_instance("cell_m", name)
    return project


def findings(project, rule):
    return [finding for finding in DrcChecker.run(project).findings if finding.rule_id == rule]


def test_unconnected_inputs_require_known_types_and_ignore_tieoffs(project):
    project.connection_engine.set_tie_off("b.data_in", "8'b0")
    project.instances["c"].resolved_ports[0].type_status = PortTypeStatus.UNKNOWN
    assert {item.endpoint for item in findings(project, "UNCONNECTED_INPUT")} == {"a.data_in", "d.data_in"}


def test_floating_outputs_cover_both_missing_and_empty_nets(project):
    project.connection_engine.connect("a.data_out", "b.data_in")
    project.nets["empty"] = Net("empty", "empty_net", driver="c.data_out")
    result = findings(project, "FLOATING_OUTPUT")
    assert {item.endpoint for item in result} == {"b.data_out", "c.data_out", "d.data_out"}
    assert all(item.severity == DrcSeverity.WARNING for item in result)
    assert next(item for item in result if item.endpoint == "c.data_out").net_id == "empty"


def test_unused_top_ports_per_direction(project):
    for name, direction in (
        ("unused_in", "input"), ("unused_out", "output"), ("unused_pad", "inout"),
        ("used_in", "input"), ("used_out", "output"), ("used_pad", "inout"),
    ):
        project.add_top_port(name, direction, width=8)
    engine = project.connection_engine
    engine.connect("TOP:used_in", "a.data_in")
    engine.connect("a.data_out", "TOP:used_out")
    engine.connect("b.pad", "TOP:used_pad")
    assert {item.endpoint for item in findings(project, "TOP_PORT_UNUSED")} == {
        "TOP:unused_in", "TOP:unused_out", "TOP:unused_pad",
    }


@pytest.mark.parametrize("driver", [None, "missing.data_out"])
def test_no_driver(project, driver):
    project.nets["broken"] = Net("broken", "broken", driver=driver, sinks=["a.data_in"])
    result = findings(project, "NO_DRIVER")
    assert len(result) == 1 and result[0].net_id == "broken"


@pytest.mark.parametrize(("case", "description"), [
    ("incoming", "multiple incoming"),
    ("tie_off", "connection and a tie-off"),
    ("driver_mismatch", "does not match"),
    ("sink_multiple_nets", "Sink belongs"),
    ("driver_multiple_nets", "Driver owns"),
])
def test_all_multiple_driver_subcases(project, case, description):
    conn = project.connection_engine.connect("a.data_out", "b.data_in")
    if case == "incoming":
        project.connections["other"] = Connection("other", "c.data_out", conn.destination, "missing")
    elif case == "tie_off":
        project.tie_offs[conn.destination] = "8'hff"
    elif case == "driver_mismatch":
        project.nets[conn.net_id].driver = "c.data_out"
    elif case == "sink_multiple_nets":
        project.nets["second"] = Net("second", "second", driver="c.data_out", sinks=[conn.destination])
    else:
        project.nets["second"] = Net("second", "second", driver=conn.source, sinks=["c.data_in"])
    assert any(description in item.description for item in findings(project, "MULTIPLE_DRIVERS"))


def test_width_mapping_and_unknown_width_skip(project):
    conn = project.connection_engine.connect("a.data_out", "b.data_in")
    project.get_endpoint(conn.destination).width = 4
    assert findings(project, "WIDTH_MISMATCH")[0].endpoint == conn.destination
    project.get_endpoint(conn.destination).type_status = PortTypeStatus.UNKNOWN
    assert not findings(project, "WIDTH_MISMATCH")


def test_inout_width_checks_members_and_connections(project):
    engine = project.connection_engine
    conn = engine.connect("a.pad", "b.pad")
    engine.connect("b.pad", "c.pad")
    project.get_endpoint("c.pad").width = 16
    result = findings(project, "WIDTH_MISMATCH")
    assert len(result) == 2
    assert all(item.endpoint == "c.pad" and item.net_id == conn.net_id for item in result)


def test_direction_pairing_and_invalid_normal_driver(project):
    conn = project.connection_engine.connect("a.data_out", "b.data_in")
    project.get_endpoint("a.data_out").direction = "INPUT"
    project.get_endpoint("b.data_in").direction = "INOUT"
    result = findings(project, "DIRECTION_MISMATCH")
    assert len(result) == 2
    assert {item.endpoint for item in result} == {conn.source, conn.destination}


@pytest.mark.parametrize(("left", "right", "signed", "severity"), [
    ("p::a_t", "p::b_t", False, DrcSeverity.ERROR),
    ("p::a_t", "logic[7:0]", False, DrcSeverity.WARNING),
    ("logic[7:0]", "logic[7:0]", True, DrcSeverity.WARNING),
])
def test_named_type_and_signedness_rules(project, left, right, signed, severity):
    conn = project.connection_engine.connect("a.data_out", "b.data_in")
    project.get_endpoint(conn.source).canonical_type = left
    project.get_endpoint(conn.destination).canonical_type = right
    project.get_endpoint(conn.source).signed = signed
    result = findings(project, "TYPE_MISMATCH")
    assert len(result) == 1 and result[0].severity == severity


@pytest.mark.parametrize(("case", "description"), [
    ("mapping", "require full"),
    ("singleton", "at least two"),
    ("normal_member", "invalid direction"),
    ("normal_and_inout", "both normal and inout"),
    ("two_inouts", "multiple inout"),
    ("misassigned_connection", "do not share"),
])
def test_inout_conflict_subcases(project, case, description):
    conn = project.connection_engine.connect("a.pad", "b.pad")
    net = project.nets[conn.net_id]
    if case == "mapping":
        conn.width_mapping = WidthMapping.TRUNCATE
    elif case == "singleton":
        net.inout_members = ["a.pad"]
    elif case == "normal_member":
        net.inout_members.append("c.data_in")
    elif case == "normal_and_inout":
        project.nets["other"] = Net("other", "other", driver="a.pad", sinks=["d.data_in"])
    elif case == "two_inouts":
        project.nets["other"] = Net("other", "other", net_type=NetType.INOUT, inout_members=["a.pad", "c.pad"])
    else:
        net.inout_members = ["a.pad", "c.pad"]
    assert any(description in item.description for item in findings(project, "INOUT_CONFLICT"))


def test_unknown_unresolved_unconnected_inout_and_instance_error(project):
    project.instances["a"].status = InstanceStatus.ERROR
    project.instances["a"].status_message = "parameter failed"
    project.get_endpoint("a.data_in").type_status = PortTypeStatus.UNKNOWN
    project.get_endpoint("b.data_in").type_status = PortTypeStatus.UNRESOLVED_TYPE
    project.get_endpoint("c.data_in").type_status = PortTypeStatus.UNSUPPORTED_INTERFACE
    project.get_endpoint("d.data_in").type_status = PortTypeStatus.UNSUPPORTED_TYPE
    assert {item.endpoint for item in findings(project, "UNKNOWN_WIDTH")} == {"a.data_in"}
    assert {item.endpoint for item in findings(project, "UNRESOLVED_TYPE")} == {
        "b.data_in", "c.data_in", "d.data_in",
    }
    assert {item.endpoint for item in findings(project, "UNCONNECTED_INOUT")} == {
        "a.pad", "b.pad", "c.pad", "d.pad",
    }
    result = findings(project, "INSTANCE_ERROR")
    assert result[0].instance == "a" and result[0].description == "parameter failed"


def test_stale_connections_and_other_findings(project):
    conn = project.connection_engine.connect("a.data_out", "b.data_in")
    conn.status = ConnectionStatus.STALE
    conn.status_message = "source changed"
    assert findings(project, "STALE_CONNECTION")[0].description == "source changed"
    project.get_endpoint(conn.destination).width = 1
    assert not findings(project, "STALE_CONNECTION")
    conn.source = "missing.output"
    conn.destination = "missing.input"
    del project.nets[conn.net_id]
    assert len(findings(project, "STALE_CONNECTION")) == 3


def test_deduplication_sorting_and_report(project):
    conn = project.connection_engine.connect("a.data_out", "b.data_in")
    project.connections["again"] = Connection("again", conn.source, conn.destination, conn.net_id)
    report = DrcChecker.run(project)
    duplicates = [item for item in report.findings if item.rule_id == "MULTIPLE_DRIVERS"]
    assert len(duplicates) == 1
    keys = [(item.severity, item.rule_id, item.instance, item.port, item.description) for item in report.findings]
    assert keys == sorted(keys)
    assert not report.passed and not report.info_count
    assert report.to_dict()["error_count"] == report.error_count
    assert "Severity" in report.format_table() and "MULTIPLE_DRIVERS" in report.format_table()
    project.instances = dict(reversed(list(project.instances.items())))
    assert DrcChecker.run(project).to_dict() == report.to_dict()


def test_waiver_scopes_reasons_and_generation():
    project = Project()
    project.modules["cell_m"] = ModuleDefinition("cell_m", ports=[
        PortInfo("a", "input", 1), PortInfo("b", "input", 1),
    ])
    project.add_instance("cell_m", "u_first")
    project.add_instance("cell_m", "u_other")
    with pytest.raises(DrcBlockedError):
        WrapperGenerator.generate(project)
    rule = "UNCONNECTED_INPUT"
    with pytest.raises(ValueError, match="reason"):
        project.add_waiver(rule, "u_other", "a", "  ")
    with pytest.raises(ValueError, match="reason"):
        project.add_waiver(Waiver(rule))
    project.add_waiver(rule, "*", "*", "rule scope")
    project.add_waiver(rule, "u_first", "*", "instance scope")
    project.add_waiver(rule, "u_first", "a", "port scope")
    report = DrcChecker.run(project)
    reasons = {item.endpoint: item.waiver_reason for item in report.findings}
    assert reasons == {
        "u_first.a": "port scope", "u_first.b": "instance scope",
        "u_other.a": "rule scope", "u_other.b": "rule scope",
    }
    assert report.passed and report.waived_count == 4
    assert all(item.severity == DrcSeverity.WAIVED for item in report.findings)
    assert all(item.original_severity == DrcSeverity.ERROR for item in report.findings)
    assert "DRC STATUS : PASSED" in WrapperGenerator.generate(project, drc_report=report)
