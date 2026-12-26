import json
from copy import deepcopy
from pathlib import Path

import pytest

from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.models import InstanceDefinition, PortInfo
from rtl_studio.core.project import Project
from rtl_studio.core.smart_wiring import (
    apply_wiring_plan,
    detect_bus_groups,
    plan_bus_bundle_match,
    plan_clock_reset_broadcast,
    plan_exact_name_match,
    plan_regex_prefix_match,
)
from rtl_studio.core.table_io import export_connection_table, import_connection_table


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "acceptance_example" / "acceptance_example.rtlis"
HEADER = (
    "kind,source,destination,net_name,width_mapping,mapping_msb,mapping_lsb,mapping_custom,"
    "tie_off,top_direction,top_width,top_data_type,top_signed,description"
)


def instance(project, owner, *, inputs=(), outputs=()):
    ports = [
        PortInfo(name, direction, width)
        for names, direction in ((inputs, "INPUT"), (outputs, "OUTPUT"))
        for name, width in names
    ]
    project.add_instance(InstanceDefinition(owner, owner, resolved_ports=ports))


def pairs(plan):
    return {(proposal.source, proposal.destination) for proposal in plan.proposals}


def test_exact_name_match_unique_ambiguous_and_occupied():
    project = Project()
    instance(project, "u_driver", outputs=[("unique_data", 8), ("payload", 8), ("shared", 1), ("busy", 1), ("tied", 1)])
    instance(project, "u_duplicate", outputs=[("payload", 4), ("shared", 1)])
    instance(project, "u_sink", inputs=[
        ("unique_data", 8), ("payload", 8), ("shared", 1), ("busy", 1), ("tied", 1), ("ctrl", 1),
    ])
    project.add_top_port("hold", "INPUT")
    project.add_top_port("ctrl", "INPUT")
    original = project.connection_engine.connect("TOP:hold", "u_sink.busy")
    project.connection_engine.set_tie_off("u_sink.tied", "1'b1")

    plan = plan_exact_name_match(project)
    assert pairs(plan) == {("u_driver.unique_data", "u_sink.unique_data"), ("TOP:ctrl", "u_sink.ctrl")}
    assert plan.valid_count == 2
    assert plan.skipped_count == 4
    conflicts = {item.destination: item for item in plan.skipped}
    assert conflicts["u_sink.shared"].reason == "Ambiguous multiple drivers"
    assert conflicts["u_sink.payload"].reason == "Ambiguous multiple drivers"
    assert all(not item.valid and item.conflict_reason for item in conflicts.values())
    assert len(project.connections) == 1
    assert apply_wiring_plan(project, plan) == (2, [])
    assert project.connections[original.conn_id] == original
    assert project.tie_offs == {"u_sink.tied": "1'b1"}
    assert plan_exact_name_match(project, instances=["u_driver"], include_top=False).valid_count == 0


@pytest.mark.parametrize(("source", "target"), [(r"^m_(.*)$", r"^s_(.*)$"), (r"^m_", r"^s_")])
def test_regex_prefix_match(source, target):
    project = Project()
    instance(project, "u_master", outputs=[("m_data", 8), ("m_ack", 1), ("m_busy", 2)])
    instance(project, "u_other", outputs=[("m_data", 8)])
    instance(project, "u_slave", inputs=[("s_data", 8), ("s_ack", 1), ("s_busy", 1)])
    plan = plan_regex_prefix_match(
        project, source_pattern=source, target_pattern=target, source_owner="u_master", target_owner="u_slave",
    )
    assert pairs(plan) == {("u_master.m_data", "u_slave.s_data"), ("u_master.m_ack", "u_slave.s_ack")}
    assert plan.skipped[0].destination == "u_slave.s_busy"


def test_clock_reset_broadcast_expands_fanout_and_undoes_once():
    project = Project()
    instance(project, "u_clock", inputs=[("clk_in", 1)], outputs=[("clk_out", 1)])
    instance(project, "u_reset", inputs=[("rst_n", 1)], outputs=[("srst_n", 1)])
    instance(project, "u_apb", inputs=[("pclk", 1), ("presetn", 1)])
    instance(project, "u_fifo", inputs=[("clk", 1), ("rst_n", 1), ("data_clk", 4)])
    project.add_top_port("clk_in", "INPUT")
    project.add_top_port("arst_n", "INPUT")

    # Competing generators and cross-domain sinks must not be auto-wired without an explicit choice.
    auto = plan_clock_reset_broadcast(project)
    assert not (pairs(auto) & {
        ("u_clock.clk_out", "u_apb.pclk"), ("u_clock.clk_out", "u_fifo.clk"),
        ("u_reset.srst_n", "u_apb.presetn"), ("u_reset.srst_n", "u_fifo.rst_n"),
    })

    plan = plan_clock_reset_broadcast(project, clock_source="u_clock.clk_out", reset_source="u_reset.srst_n")
    assert pairs(plan) == {
        ("u_clock.clk_out", "u_apb.pclk"), ("u_clock.clk_out", "u_fifo.clk"),
        ("u_reset.srst_n", "u_apb.presetn"), ("u_reset.srst_n", "u_fifo.rst_n"),
    }
    assert apply_wiring_plan(project, plan) == (4, [])
    assert len(project.nets) == 2
    assert project.undo() == "Smart batch connect"
    assert not project.connections and not project.nets
    explicit = plan_clock_reset_broadcast(project, clock_source="TOP:clk_in", reset_source="TOP:arst_n")
    assert ("TOP:clk_in", "u_clock.clk_in") in pairs(explicit)
    assert ("TOP:arst_n", "u_reset.rst_n") in pairs(explicit)


def test_apply_revalidates_a_stale_plan_and_skips_conflicts():
    project = Project()
    instance(project, "u_driver", outputs=[("data", 8), ("flag", 1)])
    instance(project, "u_sink", inputs=[("data", 8), ("flag", 1)])
    plan = plan_exact_name_match(project)
    project.connection_engine.set_tie_off("u_sink.flag", "1'b0")
    count, errors = apply_wiring_plan(project, plan)
    assert count == 1 and len(errors) == 1 and "tie-off" in errors[0]
    assert project.undo() == "Smart batch connect"
    assert project.tie_offs == {"u_sink.flag": "1'b0"}
    plan = plan_exact_name_match(project, replace_existing=True)
    assert apply_wiring_plan(project, plan) == (2, [])
    assert not project.tie_offs
    project.undo()
    assert project.tie_offs == {"u_sink.flag": "1'b0"}


@pytest.mark.parametrize(("owner", "prefix", "forward", "reverse", "protocol"), [
    ("u_apb", "apb_", [("paddr", 8), ("psel", 1)], [("pready", 1), ("prdata", 32)], "apb"),
    ("u_sram_ctrl", "sram_", [("req", 1), ("addr", 8)], [("ready", 1), ("rdata", 32)], "sram"),
    ("u_axi", "m_axi_", [("awaddr", 32), ("wdata", 32)], [("awready", 1), ("rdata", 32)], "axi"),
])
def test_detected_bus_bundle_between_top_and_instance(owner, prefix, forward, reverse, protocol):
    project = Project()
    instance(project, owner, inputs=forward, outputs=reverse)
    for signals, direction in ((forward, "INPUT"), (reverse, "OUTPUT")):
        for signal, width in signals:
            project.add_top_port(prefix + signal, direction, width=width)
    expected = {
        *((f"TOP:{prefix}{signal}", f"{owner}.{signal}") for signal, _ in forward),
        *((f"{owner}.{signal}", f"TOP:{prefix}{signal}") for signal, _ in reverse),
    }
    assert pairs(plan_bus_bundle_match(project, source_owner="TOP", target_owner=owner)) == expected
    assert pairs(plan_bus_bundle_match(project, source_owner=owner, target_owner="TOP")) == expected
    assert {(group["owner"], group["protocol"], group["prefix"]) for group in detect_bus_groups(project)} == {
        ("TOP", protocol, prefix), (owner, protocol, ""),
    }


def test_fifo_and_generic_bus_bundle_between_instances():
    project = Project()
    instance(project, "u_master", inputs=[("m_dout", 8), ("m_full", 1), ("m_grant", 1)],
             outputs=[("m_din", 8), ("m_wr_en", 1), ("m_tag", 3)])
    instance(project, "u_slave", inputs=[("s_din", 8), ("s_wr_en", 1), ("s_tag", 3)],
             outputs=[("s_dout", 8), ("s_full", 1), ("s_grant", 1)])
    fifo = plan_bus_bundle_match(project, source_owner="u_master", target_owner="u_slave")
    assert pairs(fifo) == {
        ("u_master.m_din", "u_slave.s_din"), ("u_master.m_wr_en", "u_slave.s_wr_en"),
        ("u_slave.s_dout", "u_master.m_dout"), ("u_slave.s_full", "u_master.m_full"),
    }
    full = plan_bus_bundle_match(
        project, source_owner="u_master", target_owner="u_slave", source_prefix="m_", target_prefix="s_",
    )
    assert pairs(full) == pairs(fifo) | {
        ("u_master.m_tag", "u_slave.s_tag"), ("u_slave.s_grant", "u_master.m_grant"),
    }
    assert apply_wiring_plan(project, full) == (6, [])
    assert {group["protocol"] for group in detect_bus_groups(project)} == {"fifo"}


def wiring(project):
    return {
        (conn.source, conn.destination, project.nets[conn.net_id].net_name,
         conn.width_mapping, conn.mapping_msb, conn.mapping_lsb, conn.mapping_custom)
        for conn in project.connections.values()
    }


@pytest.mark.parametrize("fmt", ["csv", "json", "yaml"])
def test_acceptance_table_round_trip(fmt, tmp_path):
    original = Project.load(EXAMPLE)
    target = Project(settings=deepcopy(original.settings))
    target.modules = deepcopy(original.modules)
    target.instances = deepcopy(original.instances)
    path = tmp_path / f"wiring.{fmt}"
    assert export_connection_table(original, path) == path
    if fmt == "csv":
        assert path.read_text(encoding="utf-8").splitlines()[0] == HEADER
    preview = import_connection_table(target, path, dry_run=True)
    assert (preview.added_top_ports, preview.added_connections, preview.added_tie_offs) == (23, 35, 3)
    assert not preview.errors and not preview.skipped and not preview.applied
    assert not target.dirty and target.undo_label is None
    assert not target.top_ports and not target.connections and not target.nets and not target.tie_offs
    report = import_connection_table(target, path)
    assert (report.added_top_ports, report.added_connections, report.added_tie_offs) == (23, 35, 3)
    assert report.applied and not report.errors and not report.skipped
    assert target.top_ports == original.top_ports
    assert target.tie_offs == original.tie_offs
    assert wiring(target) == wiring(original)
    drc = DrcChecker.run(target)
    assert (drc.error_count, drc.warning_count) == (0, 3)
    repeat = import_connection_table(target, path)
    assert repeat.skipped == 61 and not repeat.errors and not repeat.applied
    assert target.undo() == "Import connection table"
    assert not target.top_ports and not target.connections and not target.nets and not target.tie_offs
    assert target.undo_label is None
    assert target.instances == original.instances


def test_invalid_rows_rollback_individually_and_dry_run_matches_apply(tmp_path):
    project = Project()
    instance(project, "u_driver", outputs=[("bus_out", 4)])
    instance(project, "u_sink", inputs=[("bus_in", 4), ("ready", 1), ("flag", 1)])
    project.connection_engine.set_tie_off("u_sink.bus_in", "4'b0")
    project.connection_engine.set_tie_off("u_sink.ready", "1'b1")
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps([
        {"kind": "CONNECTION", "source": "u_driver.bus_out", "destination": "u_sink.bus_in", "net_name": "u_sink"},
        {"kind": "CONNECTION", "source": "u_driver.bus_out", "destination": "u_sink.ready"},
        {"kind": "TIE_OFF", "destination": "u_sink.flag", "tie_off": "1'b0"},
        {"kind": "TOP_PORT", "destination": "TOP:bad", "top_direction": "INPUT", "top_width": "4.5"},
        {"kind": "CONNECTION", "source": "unknown.d", "destination": "u_sink.ready"},
        {"kind": "NOT_A_KIND"},
    ]), encoding="utf-8")
    original_tie_offs = dict(project.tie_offs)
    dry = import_connection_table(project, path, dry_run=True, replace_existing=True)
    assert project.tie_offs == original_tie_offs and not project.connections
    report = import_connection_table(project, path, replace_existing=True)
    assert report.applied and report.errors == dry.errors and report.skipped == dry.skipped == 5
    assert report.added_connections == report.added_top_ports == 0
    assert report.added_tie_offs == 1
    assert project.tie_offs == {**original_tie_offs, "u_sink.flag": "1'b0"}
    assert not project.nets and not project.connections
    assert project.undo() == "Import connection table"
    assert project.tie_offs == original_tie_offs


def test_grouped_yaml_and_all_width_mapping_modes(tmp_path):
    project = Project()
    widths = [4, 7, 7, 7, 3, 2, 1]
    modes = ["FULL", "EXTEND_ZERO", "EXTEND_SIGN", "EXTEND_CUSTOM", "TRUNCATE", "PART_SELECT", "BIT_SELECT"]
    instance(project, "u_sink", inputs=[(f"sink_{i}", width) for i, width in enumerate(widths)] + [("enabled", 1)])
    path = tmp_path / "wiring.yml"
    rows = [
        "connections:",
        *[
            field
            for i, mode in enumerate(modes)
            for field in (
                "  - source: TOP:bus_in",
                f"    destination: u_sink.sink_{i}",
                "    net_name: reviewed_bus",
                f"    width_mapping: {mode}",
                "    mapping_msb: 2 # upper index",
                "    mapping_lsb: 1",
                "    mapping_custom: 3'b01x",
            )
        ],
        "top_ports:",
        "- port_name: bus_in",
        "  direction: INPUT",
        "  width: 4",
        "  signed: true",
        "  description: 'Data: assigned by the team''s review #7'",
        "tie_offs:",
        "- destination: u_sink.enabled",
        "  expression: 1'b1 # default",
    ]
    path.write_text("\n".join(rows), encoding="utf-8")
    report = import_connection_table(project, path)
    assert not report.errors
    assert (report.added_top_ports, report.added_connections, report.added_tie_offs) == (1, 7, 1)
    assert project.top_ports["bus_in"].description == "Data: assigned by the team's review #7"
    assert project.top_ports["bus_in"].signed is True
    assert project.tie_offs == {"u_sink.enabled": "1'b1"}
    assert {conn.width_mapping for conn in project.connections.values()} == set(modes)
    assert {net.net_name for net in project.nets.values()} == {"reviewed_bus"}
    assert next(conn.mapping_custom for conn in project.connections.values()
                if conn.width_mapping == "EXTEND_CUSTOM") == "3'b01x"


def test_table_replacement_preserves_earlier_net_names(tmp_path):
    project = Project()
    instance(project, "u_driver", outputs=[("data", 4)])
    instance(project, "u_sink", inputs=[("first", 4), ("second", 4)])
    project.connection_engine.set_tie_off("u_sink.first", "4'b0")
    path = tmp_path / "wiring.json"
    path.write_text(json.dumps([
        {"kind": "CONNECTION", "source": "u_driver.data", "destination": "u_sink.first", "net_name": "named_data"},
        {"kind": "CONNECTION", "source": "u_driver.data", "destination": "u_sink.second", "net_name": "other_name"},
    ]), encoding="utf-8")
    report = import_connection_table(project, path, replace_existing=True)
    assert report.added_connections == 1
    assert report.skipped == 1 and "Conflicting net name" in report.errors[0]
    assert wiring(project) == {("u_driver.data", "u_sink.first", "named_data", "FULL", None, None, "")}
    assert not project.tie_offs
    assert project.undo() == "Import connection table"
    assert not project.connections and project.tie_offs == {"u_sink.first": "4'b0"}


def test_export_top_alias_after_earlier_fanout(tmp_path):
    original = Project()
    instance(original, "u_driver", outputs=[("data", 4)])
    instance(original, "u_sink", inputs=[("sink", 4)])
    original.add_top_port("external_data", "OUTPUT", width=4)
    original.connection_engine.connect("u_driver.data", "u_sink.sink")
    conn = original.connection_engine.connect("u_driver.data", "TOP:external_data")
    original.connection_engine.rename_net(conn.net_id, "external_data")
    path = export_connection_table(original, tmp_path / "table.json")
    target = Project()
    target.instances = deepcopy(original.instances)
    report = import_connection_table(target, path)
    assert not report.errors
    assert wiring(target) == wiring(original)


def test_smart_wiring_dialog_applies_only_checked_rows():
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QDialog

    from rtl_studio.gui.dialogs.smart_wiring_dialog import SmartWiringDialog

    app = QApplication.instance() or QApplication([])
    project = Project()
    instance(project, "u_driver", outputs=[("data", 4), ("flag", 1), ("other", 1)])
    instance(project, "u_sink", inputs=[("data", 4), ("flag", 1), ("other", 1)])
    dialog = SmartWiringDialog(project)
    dialog.show()
    app.processEvents()
    assert not dialog.apply_button.isEnabled()
    dialog.preview_button.click()
    assert dialog.table.rowCount() == 3
    assert len(project.connections) == 0
    dialog.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
    assert dialog.apply_button.text() == "Apply Selected (2)"
    dialog.apply_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.applied_count == 2
    assert {conn.destination for conn in project.connections.values()} == {"u_sink.data", "u_sink.other"}
    assert project.undo() == "Smart batch connect"
    assert not project.connections and not project.nets
