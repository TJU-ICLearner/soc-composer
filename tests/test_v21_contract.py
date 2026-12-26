"""Replay the v2.1 JSON-RPC contract fixture against the Python server."""

import json
from pathlib import Path

from test_v21_smart_rpc import call, target


CONTRACT = json.loads((Path(__file__).parent / "fixtures/v21/contracts.json").read_text())


def _expect_fields(actual, expected):
    assert actual.keys() == set(expected)


def test_golden_requests_and_snapshots(tmp_path):
    producer = tmp_path / "producer.sv"
    consumer = tmp_path / "consumer.sv"
    producer.write_text("module producer #(parameter W = 4)(output logic [W-1:0] paddr, output logic psel); endmodule\n")
    consumer.write_text("module consumer(input logic [3:0] paddr, input logic psel); endmodule\n")
    file_path = str(tmp_path / "draft.soc.yaml")
    base = """top: integration
language: sv
ips:
  u_producer: {from: producer.sv}
  u_consumer: {from: consumer.sv}
top_ports:
  - {name: extra, dir: INPUT}
  - {name: readout, dir: OUTPUT, width: 5}
concats:
  - {target: TOP:readout, sources: [u_producer.paddr, TOP:extra]}
"""
    doc = {"filePath": file_path, "text": base, "bundleBuses": True}

    handshake = call("backend.capabilities", **CONTRACT["backend.capabilities"]["params"])
    expected = CONTRACT["backend.capabilities"]["result"]
    _expect_fields(handshake, expected)
    assert handshake["methods"] == sorted(handshake["methods"])
    assert set(expected["methods"]) <= set(handshake["methods"])
    assert handshake["api"] == expected["api"] and handshake["canvas"] == expected["canvas"]

    scan_contract = CONTRACT["workspace.inspectTargets"]
    scanned = call("workspace.inspectTargets", **(scan_contract["params"] | {"targets": [target(producer)]}))
    _expect_fields(scanned, scan_contract["result"])
    chosen = next(item for item in scanned["candidates"] if item["id"] in scanned["selectedIds"])
    sample = scan_contract["result"]["candidates"][0]
    assert set(sample) <= chosen.keys()
    assert {key: chosen[key] for key in ("top", "line", "kind", "unresolved", "children")} == {
        key: sample[key] for key in ("top", "line", "kind", "unresolved", "children")
    }
    assert chosen["unitId"] and chosen["reasons"] and chosen["path"] == str(producer)
    open_contract = CONTRACT["project.openSmart"]
    opened = call("project.openSmart", **(open_contract["params"] | {
        "draftPath": file_path, "fingerprint": scanned["fingerprint"], "candidateIds": scanned["selectedIds"],
    }))
    _expect_fields(opened, open_contract["resultFields"])
    assert opened["mode"] == open_contract["mode"]

    plan_contract = CONTRACT["project.planStitch"]
    plan = call("project.planStitch", **(plan_contract["params"] | doc))
    _expect_fields(plan, plan_contract["result"])
    assert plan["planned"] == 2 and plan["skipped"] == 0
    row = next(row for row in plan["rows"] if row["source"] == "u_producer.paddr")
    sample_row = plan_contract["result"]["rows"][0]
    _expect_fields(row, sample_row)
    locked = ("source", "target", "status", "confidence", "checked", "sourceWidth", "targetWidth", "allowedMappings")
    assert {key: row[key] for key in locked} == {key: sample_row[key] for key in locked}
    apply_contract = CONTRACT["project.applyStitch"]
    applied = call("project.applyStitch", **(apply_contract["params"] | doc | {
        "planId": plan["planId"], "fingerprint": plan["fingerprint"], "selected": [{"id": row["id"]}],
    }))
    _expect_fields(applied, apply_contract["resultFields"])
    assert applied["applied"] == 1

    preview_contract = CONTRACT["project.previewInstance"]
    preview = call("project.previewInstance", **(preview_contract["params"] | doc))
    _expect_fields(preview, preview_contract["resultFields"])
    assert preview["affectedConnIds"] == []
    assert "u_source" in {node["id"] for node in preview["state"]["nodes"]}

    save_contract = CONTRACT["project.prepareSaveAs"]
    destination = tmp_path / "save" / "design.soc.yaml"
    saved = call("project.prepareSaveAs", **(save_contract["params"] | doc | {"destination": str(destination)}))
    _expect_fields(saved, save_contract["resultFields"])
    assert Path(saved["outputPath"]).name == save_contract["outputName"]
    assert not destination.exists()

    wired = base + """connect:
  - pin: u_producer.paddr -> u_consumer.paddr
  - {pin: u_producer.psel -> u_consumer.psel, net: request}
"""
    snapshot = call("project.updateText", **(doc | {"text": wired}))
    _expect_fields(snapshot, CONTRACT["snapshotFields"])
    assert hex(int(snapshot["fingerprint"], 16))[2:].zfill(64) == snapshot["fingerprint"]
    assert snapshot["inputPaths"] == sorted([str(producer), str(consumer)])
    state = snapshot["state"]
    canvas = CONTRACT["canvas"]
    assert state["protocolVersion"] == canvas["protocolVersion"]
    assert state["issues"] == snapshot["issues"]
    producer_node = next(node for node in state["nodes"] if node["id"] == "u_producer")
    assert producer_node["parameters"] == canvas["parameters"]
    assert any(group.get("interfaceId") for group in producer_node["busGroups"])
    concat, = state["concats"]
    assert {**concat, "verilogLine": "<line>"} == canvas["concats"][0]
    assert state["wrapperCode"].splitlines()[concat["verilogLine"] - 1].strip().startswith("assign readout")
    bus, = (edge for edge in state["edges"] if edge["isBus"])
    assert len(bus["members"]) == 2
    member = bus["members"][1]
    assert member["connId"] == bus["connIds"][1]
    assert member["netId"] and member["netId"] != bus["members"][0]["netId"]
    expected = canvas["member"]
    assert {**{key: member[key] for key in expected}, "connId": "<connection>", "netId": "<net>"} == expected
    renamed = call("project.renameNet", **(doc | {"text": wired}), netId=member["netId"], newName="renamed")
    assert renamed["state"]["edges"][0]["members"][1]["netName"] == "renamed"


def test_golden_error_data(tmp_path):
    result = call("project.openSmart", scanId="missing-scan", fingerprint="missing", intent="leaf",
                  candidateIds=["missing"], draftPath=str(tmp_path / "draft.soc.yaml"), bundleBuses=True,
                  error=CONTRACT["errors"]["expired"])
    assert result["data"] == {"issues": [], "retryable": True}
    error = call("workspace.inspectTargets", scanId="invalid", targets=[], limits={"files": "many"},
                 error=CONTRACT["errors"]["invalid"])
    assert error["data"] == {"issues": [], "retryable": False}
