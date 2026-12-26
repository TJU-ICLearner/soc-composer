"""Exercise smart discovery, read-only sessions, previews and checked edits."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from rtl_studio.server import rpc_server


def call(method, *, error=None, **params):
    reply = rpc_server._dispatch({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    if error is not None:
        assert reply["error"]["code"] == error, reply
        return reply["error"]
    assert "result" in reply, reply
    return reply["result"]


def target(path, *, kind="file"):
    return {"path": str(path), "kind": kind, "explicit": True}


def scan(*targets, limits=None):
    return call("workspace.inspectTargets", scanId="test-scan", targets=list(targets),
                limits=limits or {"files": 100, "bytes": 500_000, "depth": 16})


def open_scan(result, path, **overrides):
    return call("project.openSmart", scanId=result["scanId"], fingerprint=result["fingerprint"],
                **({"intent": result["intent"], "candidateIds": result["selectedIds"],
                    "draftPath": str(path), "bundleBuses": True} | overrides))


def signatures(root):
    return {str(path.relative_to(root)): (path.stat().st_mtime_ns, path.read_bytes())
            for path in root.rglob("*") if path.is_file()}


@pytest.fixture
def example(tmp_path):
    rtl = tmp_path / "rtl inputs"
    rtl.mkdir()
    (rtl / "width.svh").write_text("`define SAMPLE_WIDTH 4\n")
    (rtl / "driver.sv").write_text(
        "module driver #(parameter W = 4, parameter DOUBLE = 2*W)(output wire [W-1:0] data); "
        "assign data = '0; endmodule\n",
    )
    (rtl / "sink.sv").write_text(
        '`include "width.svh"\nmodule sink(input wire [`SAMPLE_WIDTH-1:0] data); endmodule\n',
    )
    wrapper = rtl / "original.sv"
    wrapper.write_text(
        "module integration; wire [3:0] data; "
        "driver u_driver(.data(data)); sink u_sink(.data(data)); endmodule\n",
    )
    doc = {
        "filePath": str(tmp_path / "draft.soc.yaml"),
        "text": """top: integration
language: sv
include_paths: ["rtl inputs"]
ips:
  u_driver: {from: "rtl inputs/driver.sv"}
  u_sink: {from: "rtl inputs/sink.sv"}
""",
        "bundleBuses": True,
    }
    return rtl, wrapper, doc


def test_capabilities_does_not_probe_verilator(monkeypatch):
    def external_tool():
        pytest.fail("capabilities invoked Verilator")

    monkeypatch.setattr(rpc_server, "verilator_version", external_tool)
    capabilities = call("backend.capabilities")
    assert capabilities["methods"] == sorted(rpc_server._METHODS)
    assert (capabilities["api"], capabilities["canvas"]) == (1, 2)
    assert capabilities["pyslang"] and capabilities["backendVersion"]


def test_stdio_progress_notifications_are_flushed_before_scan_response(example):
    rtl, _, _ = example
    request = {"jsonrpc": "2.0", "id": 19, "method": "workspace.inspectTargets",
               "params": {"scanId": "progress", "targets": [target(rtl, kind="folder")],
                          "limits": {"files": 100, "bytes": 100_000, "depth": 10}}}
    result = subprocess.run(
        [sys.executable, "-m", "rtl_studio.server.rpc_server"],
        input=json.dumps(request) + "\n", capture_output=True, text=True, check=True, timeout=15,
    )
    *progress, response = [json.loads(line) for line in result.stdout.splitlines()]
    assert response["id"] == 19 and response["result"]["scanId"] == "progress"
    assert {notification["params"]["phase"] for notification in progress} == {"walk", "parse", "elaborate"}
    for notification in progress:
        assert notification.keys() == {"jsonrpc", "method", "params"}
        assert notification["method"] == "workspace.scanProgress"
        assert notification["params"]["scanId"] == "progress"
        assert notification["params"]["done"] >= 0


def test_open_wrapper_is_read_only_and_does_not_probe_draft_path(example, monkeypatch):
    rtl, wrapper, _ = example
    baseline = signatures(rtl)
    scanned = scan(target(wrapper))
    draft = rtl / "virtual.soc.yaml"
    original_lstat = Path.lstat
    original_stat = Path.stat

    def guarded_lstat(path):
        assert path != draft, "openSmart resolved its logical path"
        return original_lstat(path)

    def guarded_stat(path, *args, **kwargs):
        assert path != draft, "openSmart statted its logical path"
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", guarded_lstat)
    monkeypatch.setattr(Path, "stat", guarded_stat)
    opened = open_scan(scanned, draft)
    assert opened["mode"] == "inspect"
    assert opened["originalRtl"] == str(wrapper)
    assert opened["state"]["wrapperCode"] == wrapper.read_text()
    assert opened["lossless"] and opened["yamlText"]
    assert set(opened["inputPaths"]) >= {str(wrapper), str(rtl / "width.svh")}
    assert signatures(rtl) == baseline


def test_leaf_open_add_to_and_quick_add(example):
    rtl, _, doc = example
    (rtl / "original.sv").unlink()
    scored = scan(target(rtl / "driver.sv"), target(rtl / "driver.sv"))
    assert scored["intent"] == "leaf"
    virtual = rtl / "draft.soc.yaml"
    opened = open_scan(scored, virtual)
    assert opened["mode"] == "draft"
    assert not virtual.exists()
    package = opened["state"]["ipTree"][0]
    assert package["topModule"] == "driver"
    quick = call("project.instantiateIp", filePath=str(virtual), text=opened["yamlText"], packageId=package["id"],
                 position={"x": 12, "y": 42}, instanceName="u_extra")
    assert quick["state"]["savedPositions"]["u_extra"] == {"x": 12, "y": 42}
    reused = open_scan(scored, virtual, addTo=doc)
    assert [node["id"] for node in reused["state"]["nodes"]] == ["u_driver", "u_sink"]
    assert reused["yamlText"] == doc["text"]


def test_existing_projects_and_competing_project_candidates(tmp_path):
    first = tmp_path / "one.soc.yaml"
    first.write_text("top: one\nlayout: {pin: {x: 2, y: 4}}\n")
    existing = open_scan(scan(target(tmp_path, kind="folder")), tmp_path / "virtual.soc.yaml")
    assert existing["mode"] == "existing" and existing["yamlText"] == first.read_text()
    assert existing["state"]["yamlPath"] == str(first)
    assert existing["state"]["savedPositions"]["pin"] == {"x": 2, "y": 4}
    (tmp_path / "two.stitch.yaml").write_text("top: two\n")
    competing = scan(target(tmp_path, kind="folder"))
    assert competing["intent"] == "choose" and competing["selectedIds"] == []
    assert {candidate["top"] for candidate in competing["candidates"]} == {"one", "two"}


def test_header_and_partial_rtl_show_read_only_issues(tmp_path):
    header = tmp_path / "width.svh"
    header.write_text("`define W 8\n")
    opened = open_scan(scan(target(header)), tmp_path / "unused.soc.yaml")
    assert opened["mode"] == "inspect" and not opened["lossless"]
    assert not opened["yamlText"]
    wrapper = tmp_path / "blackbox.sv"
    wrapper.write_text("module blackbox(input logic a); missing u_missing(.a(a)); endmodule\n")
    partial = open_scan(scan(target(wrapper)), tmp_path / "partial.soc.yaml")
    assert partial["mode"] == "inspect" and not partial["lossless"]
    assert [item["module"] for item in partial["state"]["designHierarchy"]["instances"]] == ["missing"]
    assert partial["issues"] == partial["state"]["issues"]
    assert any(item["code"] == "UNMAPPED_RTL" and item["line"] == 1 for item in partial["issues"])
    saved = call("project.prepareSaveAs", filePath=str(tmp_path / "partial.soc.yaml"), text=partial["yamlText"],
                 bundleBuses=True, destination=str(tmp_path / "portable.soc.yaml"), originalRtl=str(wrapper))
    assert not saved["lossless"] and "partial_import: true" in saved["yamlText"]
    call("project.generateWrapper", filePath=str(tmp_path / "portable.soc.yaml"), text=saved["yamlText"], error=-32011)


def test_scan_limits_stale_inputs_expired_scans_and_invalid_params(example):
    rtl, wrapper, _ = example
    truncated = scan(target(rtl, kind="folder"), limits={"files": 1})
    assert truncated["truncated"] and not truncated["selectedIds"]
    assert any(item["code"] == "SCAN_LIMIT" for item in truncated["issues"])
    inspected = scan(target(wrapper))
    virtual = rtl / "test.soc.yaml"
    (rtl / "width.svh").write_text("`define SAMPLE_WIDTH 6\n")
    stale = open_scan(inspected, virtual, error=-32010)
    assert stale["data"]["retryable"]
    call("project.openSmart", scanId="expired", fingerprint="old", intent="leaf", candidateIds=["leaf"],
         draftPath=str(virtual), bundleBuses=True, error=-32013)
    call("workspace.inspectTargets", scanId="broken", targets=[{"path": str(rtl)}], limits={}, error=-32602)


def test_prepare_save_as_rebases_sources_and_reserves_new_output(tmp_path, example):
    rtl, wrapper, doc = example
    (rtl / "deps.f").write_text("+incdir+.\nsink.sv\n")
    doc["text"] = doc["text"].replace('from: "rtl inputs/sink.sv"', 'from: "rtl inputs/deps.f"')
    doc["text"] += "sources: [\"rtl inputs/width.svh\"]\n"
    new = tmp_path / "new portfolio"
    new.mkdir()
    existing = new / "integration.generated.sv"
    existing.write_text("hand written")
    destination = new / "design.soc.yaml"
    before = signatures(tmp_path)
    prepared = call("project.prepareSaveAs", **doc, destination=str(destination), originalRtl=str(wrapper))
    assert prepared["outputPath"] == str(new / "integration.generated.1.sv")
    assert "../rtl inputs/deps.f" in prepared["yamlText"]
    assert "../rtl inputs" in prepared["yamlText"]
    assert str(rtl / "width.svh") in prepared["inputPaths"]
    assert str(wrapper) in prepared["inputPaths"]
    assert prepared["state"]["yamlPath"] == str(destination)
    assert signatures(tmp_path) == before
    write_conflict = call("project.prepareSaveAs", **doc, destination=str(wrapper), error=-32012)
    assert write_conflict["data"] == {"issues": [], "retryable": False}


def test_stitch_verifies_fingerprint_and_applies_only_selected_rows(example):
    rtl, _, doc = example
    scope = {"mode": "exact", "owners": ["u_driver", "u_sink"]}
    plan = call("project.planStitch", **doc, scope=scope)
    row, = plan["rows"]
    assert (row["source"], row["target"], row["status"]) == ("u_driver.data", "u_sink.data", "ready")
    apply = dict(planId=plan["planId"], fingerprint=plan["fingerprint"], scope=scope)
    no_edit = call("project.applyStitch", **doc, **apply, selected=[])
    assert no_edit["applied"] == 0 and no_edit["yamlText"] == doc["text"]
    committed = call("project.applyStitch", **doc, **apply, selected=[{"id": row["id"]}])
    assert committed["applied"] == 1 and len(committed["state"]["edges"]) == 1
    assert not Path(doc["filePath"]).exists()
    (rtl / "width.svh").write_text("`define SAMPLE_WIDTH 5\n")
    call("project.applyStitch", **doc, **apply, selected=[{"id": row["id"]}], error=-32010)
    width = call("project.planStitch", **doc, scope=scope)["rows"][0]
    assert width["status"] == "width" and "EXTEND_ZERO" in width["allowedMappings"]


def test_preview_instance_validates_and_reports_original_connection_ids(example):
    _, _, doc = example
    doc["text"] += "connect:\n  - pin: u_driver.data -> u_sink.data\n"
    initial = call("project.load", **doc)
    preview = call("project.previewInstance", **doc, instanceName="u_driver", newName="u_source", params={"W": "2 + 3"})
    original_connection, = initial["state"]["edges"][0]["connIds"]
    assert preview["affectedConnIds"] == [original_connection]
    node = next(node for node in preview["state"]["nodes"] if node["id"] == "u_source")
    assert {param["name"]: param["effective"] for param in node["parameters"]} == {"W": "5", "DOUBLE": "10"}
    assert node["busGroups"][0]["pins"][0]["width"] == 5
    call("project.previewInstance", **doc, instanceName="u_driver", params={"BAD": "1"}, error=-32602)
    assert not Path(doc["filePath"]).exists()


def test_layout_reuses_loaded_design_and_shifts_yaml_locations(example, monkeypatch):
    _, _, doc = example
    doc["text"] = "layout: {u_driver: {x: 2, y: 3}}\n" + doc["text"]
    before = call("project.load", **doc)

    def no_compile(*args, **kwargs):
        pytest.fail("Layout recompiled a loaded project")

    monkeypatch.setattr(rpc_server, "load_stitch_yaml", no_compile)
    saved = call("project.saveLayout", **doc, positions={"u_sink": {"x": 8, "y": 9}})
    assert saved["state"]["wrapperCode"] == before["state"]["wrapperCode"]
    yaml_lines = saved["yamlText"].splitlines()
    for item in saved["state"]["nodes"]:
        assert yaml_lines[item["yamlLine"] - 1].lstrip().startswith(item["id"] + ":")
    cleared = call("project.clearLayout", **(doc | {"text": saved["yamlText"]}))
    assert cleared["yamlText"] == doc["text"].split("\n", 1)[1]
    assert not cleared["state"]["savedPositions"]


@pytest.mark.parametrize("contents", [
    "include_paths: abc\n",
    "top_ports: [{name: out, dir: OUTPUT, width: 0}]\n",
    "sources: [{bad: 1}]\n",
])
def test_malformed_yaml_schema_is_invalid_params(tmp_path, contents):
    errors = call("project.load", filePath=str(tmp_path / "bad.soc.yaml"), text=contents, error=-32602)
    assert errors["message"].startswith("Line 1:")


def test_single_path_add_ip_deduplicates_and_accepts_module_header(tmp_path):
    rtl = tmp_path / "rtl"
    rtl.mkdir()
    mod = rtl / "mod.sv"
    mod.write_text("module mod(input logic a, output logic y); assign y = a; endmodule\n")
    hdr = rtl / "hdr_mod.svh"
    hdr.write_text("module hdr_mod(input logic a, output logic y); assign y = ~a; endmodule\n")
    spec = str(tmp_path / "draft.soc.yaml")
    base = "top: demo\nlanguage: sv\nips: {}\n"

    first = call("project.addIp", filePath=spec, text=base, sourcePath=str(mod), autoInstantiate=True)
    second = call("project.addIp", filePath=spec, text=first["yamlText"], sourcePath=str(mod), autoInstantiate=True)
    assert [node["id"] for node in first["state"]["nodes"] if node["kind"] == "ip"] == ["u_mod"]
    assert [node["id"] for node in second["state"]["nodes"] if node["kind"] == "ip"] == ["u_mod"]

    with_hdr = call("project.addIp", filePath=spec, text=second["yamlText"], sourcePath=str(hdr), autoInstantiate=True)
    assert {node["id"] for node in with_hdr["state"]["nodes"] if node["kind"] == "ip"} == {"u_mod", "u_hdr_mod"}
    reloaded = call("project.load", filePath=spec, text=with_hdr["yamlText"])
    assert {node["id"] for node in reloaded["state"]["nodes"] if node["kind"] == "ip"} == {"u_mod", "u_hdr_mod"}


def test_invalid_tie_off_literal_and_nc_clears_concat(example):
    _, _, doc = example
    call("project.setTieOff", **doc, endpoint="u_sink.data", value="1'b2", error=-32602)
    with_concat = doc["text"] + "top_ports:\n  - {name: out, dir: OUTPUT, width: 4}\nconcats:\n  - {target: TOP:out, sources: [u_driver.data]}\n"
    loaded = call("project.load", **(doc | {"text": with_concat}))
    assert len(loaded["state"]["concats"]) == 1
    floated = call("project.setFloating", **(doc | {"text": with_concat}), endpoint="u_driver.data", floating=True)
    assert floated["state"]["concats"] == []


def test_save_as_allows_virtual_draft_path_and_rejects_empty_text(example):
    _, _, doc = example
    prepared = call("project.prepareSaveAs", **doc, destination=doc["filePath"])
    assert prepared["state"]["yamlPath"] == doc["filePath"]
    assert not Path(doc["filePath"]).exists()
    call("project.prepareSaveAs", filePath=doc["filePath"], text="", bundleBuses=True,
         destination=str(Path(doc["filePath"]).with_name("out.soc.yaml")), error=-32011)


def test_broken_yaml_and_missing_explicit_target_in_inspect(tmp_path):
    (tmp_path / "broken.soc.yaml").write_text("top: ok\ninclude_paths: [1, 2]\n\tbad: 1\n")
    (tmp_path / "sibling.sv").write_text("module sibling(input logic a); endmodule\n")
    scanned = scan(target(tmp_path, kind="folder"))
    assert any(item["code"] == "INVALID_PROJECT" and item.get("line") == 3 for item in scanned["issues"])
    missing = scan(target(tmp_path / "does_not_exist.sv"))
    assert missing["intent"] == "empty"
    assert any(item["code"] == "MISSING_INPUT" for item in missing["issues"])


def test_simultaneous_rename_and_param_change_preserves_bus_bindings(tmp_path):
    (tmp_path / "bus_dev.sv").write_text(
        "module bus_dev #(parameter W = 8)(input logic [W-1:0] paddr, input logic pwrite, output logic [W-1:0] prdata);\n"
        "  assign prdata = pwrite ? paddr : '0;\nendmodule\n"
    )
    text = """top: fabric
language: sv
ips:
  u_dev: {from: bus_dev.sv}
top_ports:
  - {name: cpu_paddr, dir: INPUT, width: 8}
  - {name: cpu_pwrite, dir: INPUT, width: 1}
  - {name: cpu_prdata, dir: OUTPUT, width: 8}
connect:
  - bus: TOP:apb:cpu <-> u_dev.apb
"""
    spec = str(tmp_path / "fabric.soc.yaml")
    updated = call("project.updateInstance", filePath=spec, text=text,
                   instanceName="u_dev", newName="u_target", params={"W": "16"})
    assert "bus: TOP:apb:cpu" not in updated["yamlText"]
    assert "u_target.paddr" in updated["yamlText"]
    assert "u_dev." not in updated["yamlText"]
    assert updated["state"]["stats"]["connections"] == 3


def test_multi_ip_demo_discovery_and_read_only_composition(tmp_path):
    demo = Path(__file__).resolve().parents[1] / "examples" / "multi_ip_import_demo"
    baseline = signatures(demo)
    whole = scan(target(demo, kind="folder"))
    assert whole["intent"] == "choose" and whole["selectedIds"] == []
    assert {item["top"] for item in whole["candidates"] if item["kind"] == "project"} == {
        "my_multi_ip_top", "multi_ip_top",
    }

    composed_scan = scan(
        target(demo / "ip_a_mac", kind="folder"),
        target(demo / "ip_b_sensor", kind="folder"),
        target(demo / "loose_rtl", kind="folder"),
    )
    assert composed_scan["intent"] == "composition"
    opened = open_scan(composed_scan, tmp_path / "composed.soc.yaml")
    assert opened["mode"] == "draft"
    assert {item["module"] for item in opened["state"]["designHierarchy"]["instances"]} == {
        "mac_top", "sensor_hub", "pwm_top", "watchdog",
    }
    assert not (tmp_path / "composed.soc.yaml").exists()
    assert signatures(demo) == baseline


def test_reconcile_wrapper_preserves_concats_and_wave2_adapters(example, monkeypatch):
    from types import SimpleNamespace
    from rtl_studio.core.models import ConcatBinding
    from rtl_studio.server import smart_session
    from rtl_studio.server.yaml_spec import load_stitch_yaml, reconcile_wrapper

    _, _, doc = example
    loaded = load_stitch_yaml(doc["filePath"], text_override=doc["text"])
    imported = load_stitch_yaml(doc["filePath"], text_override=doc["text"]).project
    imported.concats["u_sink.data"] = ConcatBinding("u_sink.data", ["u_driver.data"])
    reconcile_wrapper(loaded.project, imported)
    assert loaded.project.concats == imported.concats

    # Verify native stitch_plan adapter works without StitchPlanError and with 3-arg validate_literal.
    applied_calls = []

    def fake_plan_stitch(project, scope):
        return {
            "rows": [{
                "id": "r1", "source": "u_driver.data", "target": "u_sink.data", "rule": "Exact",
                "reason": "Exact", "status": "ready", "confidence": "high", "checked": True,
                "sourceWidth": 4, "targetWidth": 4, "allowedMappings": [],
            }],
            "unmatched": [], "planned": 1, "skipped": 0, "issues": [],
        }

    def fake_apply_stitch(project, plan, selected):
        applied_calls.append(selected)
        project.connection_engine.connect("u_driver.data", "u_sink.data")
        return {"applied": len(selected)}

    def fake_validate_literal(value, width, language):
        if value == "BAD":
            raise ValueError("bad literal")

    fake_stitch = SimpleNamespace(
        plan_stitch=fake_plan_stitch, apply_stitch=fake_apply_stitch, validate_literal=fake_validate_literal,
    )
    monkeypatch.setattr(smart_session, "optional_module", lambda name: fake_stitch if name.endswith("stitch_plan") else None)
    scope = {"mode": "exact", "owners": ["u_driver", "u_sink"]}
    plan = call("project.planStitch", **doc, scope=scope)
    applied = call("project.applyStitch", **doc, scope=scope, planId=plan["planId"],
                   fingerprint=plan["fingerprint"], selected=[{"id": "r1"}])
    assert applied["applied"] == 1 and len(applied_calls) == 1
