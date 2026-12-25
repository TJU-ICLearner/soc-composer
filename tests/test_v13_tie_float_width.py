"""Exercise v1.3 pin mutations and editable width mappings through JSON-RPC."""

import re
from pathlib import Path

import pytest

from rtl_studio.server.rpc_server import _dispatch
from rtl_studio.server.yaml_spec import load_stitch_yaml


DEMO = Path(__file__).resolve().parents[1] / "examples" / "subsys_demo" / "peri_subsys_top.stitch.yaml"


def rpc(method, path, *, error=False, **params):
    response = _dispatch({
        "jsonrpc": "2.0", "id": 1, "method": f"project.{method}",
        "params": {"filePath": str(path), **params},
    })
    if error:
        assert response["error"]["code"] == -32602, response
        return response["error"]["message"]
    assert "error" not in response, response
    return response["result"]


def pins(state):
    return {
        pin["endpoint"]: pin
        for node in state["nodes"]
        for group in node["busGroups"]
        for pin in group["pins"]
    }


@pytest.fixture
def wiring_spec(tmp_path):
    (tmp_path / "source.sv").write_text(
        "module source(input logic enable, output logic [7:0] data, output logic flag);\n"
        "  assign data = {8{enable}};\n"
        "  assign flag = enable;\n"
        "endmodule\n"
    )
    (tmp_path / "sink.sv").write_text(
        "module sink(input logic enable, input logic [3:0] data, flag, output logic valid);\n"
        "  assign valid = enable && data == flag;\n"
        "endmodule\n"
    )
    spec = tmp_path / "widths.stitch.yaml"
    spec.write_text(
        "top: widths\nlanguage: sv\n"
        "ips:\n  u_src: {from: source.sv, top: source}\n  u_sink: {from: sink.sv, top: sink}\n"
        "top_ports:\n  - {name: enable, dir: INPUT}\n  - {name: valid, dir: OUTPUT}\n"
        "connect:\n"
        "  - pin: TOP:enable -> [u_src.enable, u_sink.enable]\n"
        "  - pin: u_sink.valid -> TOP:valid\n"
    )
    return spec


@pytest.fixture
def nc_spec(tmp_path):
    (tmp_path / "status_core.v").write_text(
        "module status_core(input wire enable, output wire diagnostic, detail);\n"
        "  assign diagnostic = enable;\n"
        "  assign detail = ~enable;\n"
        "endmodule\n"
    )
    spec = tmp_path / "nc.stitch.yaml"
    spec.write_text(
        "top: nc\nlanguage: verilog\nips:\n  u_status: {from: status_core.v, top: status_core}\n"
        "top_ports:\n  - {name: enable, dir: INPUT}\n"
        "connect:\n  - pin: TOP:enable -> u_status.enable\n"
        "waivers:\n  - {rule: FLOATING_OUTPUT, instance: u_status, port: detail, reason: Spare output}\n"
    )
    return spec


def test_tie_off_replaces_incoming_wire_and_can_be_cleared(wiring_spec):
    original = wiring_spec.read_text()
    tied = rpc("setTieOff", wiring_spec, endpoint="u_sink.enable", value=" 1'b0 ", bundleBuses=False)
    assert "- tie: u_sink.enable = 1'b0" in tied["yamlText"]
    assert re.search(r"\.enable\s+\(1'b0\)", tied["state"]["wrapperCode"])
    assert pins(tied["state"])["u_sink.enable"]["tieOff"] == "1'b0"
    assert pins(tied["state"])["u_src.enable"]["connected"]
    assert not pins(tied["state"])["u_sink.enable"]["connected"]

    for literal in ("4'hA", "'0", "10"):
        updated = rpc("setTieOff", wiring_spec, text=tied["yamlText"], endpoint="u_sink.data", value=literal)
        assert f"- tie: u_sink.data = {literal}" in updated["yamlText"]
        assert re.search(rf"\.data\s+\({re.escape(literal)}\)", updated["state"]["wrapperCode"])
        tied = updated
    cleared = rpc("setTieOff", wiring_spec, text=tied["yamlText"], endpoint="u_sink.data", value="")
    assert "tie: u_sink.data" not in cleared["yamlText"]
    assert pins(cleared["state"])["u_sink.data"]["tieOff"] == ""
    assert any(finding["ruleId"] == "UNCONNECTED_INPUT" and finding["endpoint"] == "u_sink.data"
               for finding in cleared["state"]["drcFindings"])
    assert wiring_spec.read_text() == original

    for endpoint, value in (("u_sink.data", "4'd1 + 1"), ("u_src.data", "1'b0"),
                            ("TOP:enable", ""), ("u_sink.missing", "0"), ("u_sink.data", 0)):
        rpc("setTieOff", wiring_spec, endpoint=endpoint, value=value, error=True)


def test_marking_and_unmarking_an_intentional_float(nc_spec):
    endpoint = "u_status.diagnostic"
    marked = rpc("setFloating", nc_spec, endpoint=endpoint, floating=True)
    assert "reason: Intentional NC" in marked["yamlText"]
    assert marked["state"]["stats"]["drcWarnings"] == 0
    pin = pins(marked["state"])[endpoint]
    assert pin["isFloating"] is True and pin["hasWarning"] is False and not pin["connected"]
    assert ".diagnostic () /* NC */" in marked["state"]["wrapperCode"]
    assert ".detail () /* NC */" in marked["state"]["wrapperCode"]
    assert pins(marked["state"])["u_status.enable"]["isFloating"] is False
    lint = rpc("runVerilator", nc_spec, text=marked["yamlText"])
    assert lint["available"] and lint["exitCode"] == 0 and "%Warning" not in lint["stderr"], lint

    repeated = rpc("setFloating", nc_spec, text=marked["yamlText"], endpoint=endpoint, floating=True)
    assert repeated["yamlText"] == marked["yamlText"]
    unmarked = rpc("setFloating", nc_spec, text=marked["yamlText"], endpoint=endpoint, floating=False)
    pin = pins(unmarked["state"])[endpoint]
    assert pin["isFloating"] is False and pin["hasWarning"] is True
    assert unmarked["state"]["stats"]["drcWarnings"] == 1
    assert any(finding["ruleId"] == "FLOATING_OUTPUT" and finding["endpoint"] == endpoint and not finding["waived"]
               for finding in unmarked["state"]["drcFindings"])
    assert ".diagnostic ()" in unmarked["state"]["wrapperCode"]
    assert ".diagnostic () /* NC */" not in unmarked["state"]["wrapperCode"]

    for endpoint, floating in (("u_status.enable", True), ("TOP:enable", True),
                               ("u_status.missing", False), ("u_status.diagnostic", "false")):
        rpc("setFloating", nc_spec, endpoint=endpoint, floating=floating, error=True)


@pytest.mark.parametrize("shorthand", [
    "float: [u_status.diagnostic, u_status.detail] # Spare outputs\n",
    "float:\n  - u_status.diagnostic # Allow this to be removed\n  - u_status.detail\n",
])
def test_yaml_float_shorthand_coexists_with_explicit_waivers(nc_spec, shorthand):
    endpoint = "u_status.diagnostic"
    original = nc_spec.read_text() + shorthand
    loaded = rpc("load", nc_spec, text=original)
    assert pins(loaded["state"])[endpoint]["isFloating"]
    assert loaded["state"]["stats"]["drcWarnings"] == 0
    tied = rpc("setTieOff", nc_spec, text=original, endpoint="u_status.enable", value="1'b0")
    assert shorthand in tied["yamlText"]
    unmarked = rpc("setFloating", nc_spec, text=original, endpoint=endpoint, floating=False)
    assert endpoint not in unmarked["yamlText"]
    assert pins(unmarked["state"])["u_status.detail"]["isFloating"]
    assert "reason: Spare output" in unmarked["yamlText"]
    detail_removed = rpc("setFloating", nc_spec, text=original, endpoint="u_status.detail", floating=False)
    assert "reason: Spare output" not in detail_removed["yamlText"]
    assert not pins(detail_removed["state"])["u_status.detail"]["isFloating"]
    assert pins(detail_removed["state"])[endpoint]["isFloating"]


def test_floating_disconnects_all_sinks_of_the_selected_output():
    endpoint = "u_clk_rst.sys_clk"
    text = DEMO.read_text() + f"\nfloat: [{endpoint}]\n"
    original = rpc("load", DEMO, text=text, bundleBuses=False)["state"]
    assert pins(original)[endpoint]["connected"] and not pins(original)[endpoint]["isFloating"]
    assert len([edge for edge in original["edges"] if edge["sourceEndpoint"] == endpoint]) == 5
    marked = rpc("setFloating", DEMO, text=text, endpoint=endpoint, floating=True, bundleBuses=False)["state"]
    assert pins(marked)[endpoint]["isFloating"] and not pins(marked)[endpoint]["connected"]
    assert {edge["id"] for edge in marked["edges"]} == {
        edge["id"] for edge in original["edges"] if edge["sourceEndpoint"] != endpoint
    }


@pytest.mark.parametrize("dry_run", [False, True])
def test_smart_connect_reports_width_mismatches_without_connecting(wiring_spec, dry_run):
    result = rpc("smartConnect", wiring_spec, mode="exact", dryRun=dry_run)
    assert result["applied"] == result["connectedCount"] == 0
    assert result["skipped"] >= 2
    assert result["yamlText"] == wiring_spec.read_text()
    assert result["widthMismatches"] == [
        {
            "source": "u_src.data", "target": "u_sink.data", "sourceWidth": 8, "targetWidth": 4,
            "allowedMappings": ["TRUNCATE", "PART_SELECT"], "rule": "Exact name match",
            "reason": "Full mapping requires equal widths (8 and 4)",
        },
        {
            "source": "u_src.flag", "target": "u_sink.flag", "sourceWidth": 1, "targetWidth": 4,
            "allowedMappings": ["EXTEND_ZERO", "EXTEND_SIGN", "EXTEND_CUSTOM"], "rule": "Exact name match",
            "reason": "Full mapping requires equal widths (1 and 4)",
        },
    ]
    assert not any(edge["targetEndpoint"] in ("u_sink.data", "u_sink.flag") for edge in result["state"]["edges"])


def test_replace_existing_updates_mapping_fields_and_keeps_the_wire(wiring_spec):
    def connect(source, target, **mapping):
        return rpc("connect", wiring_spec, source=source, target=target, replaceExisting=True, **mapping)

    linked = connect("u_src.data", "u_sink.data", widthMapping="TRUNCATE")
    updated = connect("u_src.data", "u_sink.data", text=linked["yamlText"], widthMapping="PART_SELECT", msb=5, lsb=2)
    first = next(edge for edge in linked["state"]["edges"] if edge["targetEndpoint"] == "u_sink.data")
    edge, = [edge for edge in updated["state"]["edges"] if edge["targetEndpoint"] == "u_sink.data"]
    assert (edge["id"], edge["connIds"], edge["netId"]) == (first["id"], first["connIds"], first["netId"])
    assert updated["state"]["stats"]["connections"] == linked["state"]["stats"]["connections"]
    assert (edge["widthMapping"], edge["mappingMsb"], edge["mappingLsb"], edge["mappingCustom"]) == (
        "PART_SELECT", 5, 2, "",
    )
    assert (edge["sourceWidth"], edge["targetWidth"], edge["allowedMappings"]) == (8, 4, ["TRUNCATE", "PART_SELECT"])
    assert updated["yamlText"].count("u_src.data -> u_sink.data") == 1
    assert "mapping: PART_SELECT\n    msb: 5\n    lsb: 2" in updated["yamlText"]
    assert f"{edge['netName']}[5:2]" in updated["state"]["wrapperCode"]
    custom = connect("u_src.flag", "u_sink.flag", text=updated["yamlText"], widthMapping="EXTEND_CUSTOM", customPad="110")
    flag = next(item for item in custom["state"]["edges"] if item["targetEndpoint"] == "u_sink.flag")
    assert flag["mappingCustom"] == "3'b110"
    extended = connect("u_src.flag", "u_sink.flag", text=custom["yamlText"], widthMapping="EXTEND_ZERO")
    flag_after = next(item for item in extended["state"]["edges"] if item["targetEndpoint"] == "u_sink.flag")
    assert flag_after["id"] == flag["id"] and flag_after["mappingCustom"] == ""


def test_demo_shows_all_three_features_and_passes_verilator():
    loaded = load_stitch_yaml(DEMO)
    assert loaded.project.tie_offs["u_sram.test_en"] == "1'b0"
    state = rpc("load", DEMO)["state"]
    assert pins(state)["u_uart.rx_overrun"]["isFloating"]
    assert ".rx_overrun () /* NC */" in state["wrapperCode"]
    edge = next(edge for edge in state["edges"] if edge["targetEndpoint"] == "u_dma.paddr")
    assert not edge["isBus"] and edge["widthMapping"] == "EXTEND_ZERO"
    assert (edge["sourceWidth"], edge["targetWidth"]) == (8, 16)
    assert state["stats"]["drcErrors"] == state["stats"]["drcWarnings"] == 0
    assert Path(state["wrapperPath"]).read_bytes() == state["wrapperCode"].encode("utf-8")
    lint = rpc("runVerilator", DEMO)
    assert lint["available"] and lint["passed"] and lint["exitCode"] == 0, lint
    assert lint["version"].startswith("Verilator 5.050"), lint["version"]
    assert "%Warning" not in lint["stderr"], lint
