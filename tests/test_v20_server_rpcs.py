"""Exercise v2 project edits through the JSON-RPC server and YAML reloads."""

import json
import re
from pathlib import Path
from shutil import copytree

import pytest

from test_rpc_server_and_yaml import rpc


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PROJECTS = {
    "subsys_demo": "peri_subsys_top.stitch.yaml",
    "acceptance_example": "soc_top.stitch.yaml",
}


@pytest.fixture
def project_rpc(rpc, tmp_path):
    def use(example):
        directory = tmp_path / example
        copytree(EXAMPLES / example, directory)
        file = directory / PROJECTS[example]

        def call(method, **params):
            return rpc(f"project.{method}", filePath=str(file), **params)

        return file, call

    return use


def _instance(result, name):
    return next(item for item in result["state"]["designHierarchy"]["instances"] if item["instance"] == name)


def _pins(result, name):
    node = next(item for item in result["state"]["nodes"] if item["id"] == name)
    return {pin["portName"]: pin for group in node["busGroups"] for pin in group["pins"]}


def _signals(result):
    return {signal for edge in result["state"]["edges"] for signal in edge["signals"]}


def test_update_instance_elaborates_parameters(project_rpc):
    _, call = project_rpc("acceptance_example")
    original = call("load")
    assert _pins(original, "u_fifo64")["din"]["width"] == 64
    updated = call("updateInstance", instanceName="u_fifo64", params={"DATA_WIDTH": "48", "ADDR_WIDTH": "6"})
    assert _instance(updated, "u_fifo64")["params"] == {"DATA_WIDTH": "48", "ADDR_WIDTH": "6"}
    assert _pins(updated, "u_fifo64")["din"]["range"] == "[47:0]"
    assert _pins(updated, "u_fifo64")["dout"]["width"] == 48
    assert _pins(updated, "u_fifo64")["din"]["stale"]
    assert _signals(updated) == _signals(original)
    assert re.search(r"\.DATA_WIDTH\s*\(48\)", updated["state"]["wrapperCode"])
    cleared = call("updateInstance", text=updated["yamlText"], instanceName="u_fifo64", params={})
    assert _instance(cleared, "u_fifo64")["params"] == {}
    assert _pins(cleared, "u_fifo64")["dout"]["width"] == 32


def test_update_instance_preserves_bus_bindings_after_width_change(project_rpc):
    _, call = project_rpc("acceptance_example")
    original = call("load")
    lines = original["yamlText"].splitlines()
    start = lines.index("  - pin: TOP:fifo64_wr_en -> u_fifo64.wr_en")
    lines = [line for line in lines if not (line.startswith("  - pin:") and "u_fifo64." in line)]
    lines.insert(start, "  - bus: TOP:fifo64 <-> u_fifo64.fifo")
    text = "\n".join(lines) + "\n"
    assert _signals(call("load", text=text)) == _signals(original)

    changed = call("updateInstance", text=text, instanceName="u_fifo64", params={"DATA_WIDTH": "48"})
    assert _signals(changed) == _signals(original)
    assert _pins(changed, "u_fifo64")["din"]["stale"]
    assert _pins(changed, "u_fifo64")["dout"]["stale"]
    assert "bus: TOP:fifo64" not in changed["yamlText"]


def test_rename_and_remove_instance_rewrite_references(project_rpc):
    _, call = project_rpc("subsys_demo")
    placed = call("saveLayout", positions={"u_uart": {"x": 100, "y": 20}, "u_sram": {"x": 760, "y": 120}})
    for name in ("u_dma", "module", "with spaces", ""):
        call("updateInstance", text=placed["yamlText"], instanceName="u_uart", newName=name, error=-32602)
    uart = call("updateInstance", text=placed["yamlText"], instanceName="u_uart", newName="u_console")
    assert _instance(uart, "u_console")["params"] == {"CLKS_PER_BIT": "8"}
    assert _instance(uart, "u_console")["ipPackage"] == _instance(placed, "u_uart")["ipPackage"]
    assert _pins(uart, "u_console")["rx_overrun"]["isFloating"]
    assert "u_console.uart_tx -> TOP:uart_tx" in _signals(uart)
    assert uart["state"]["savedPositions"] == {"u_console": {"x": 100, "y": 20}, "u_sram": {"x": 760, "y": 120}}
    assert "u_uart." not in uart["yamlText"]

    ram = call("updateInstance", text=uart["yamlText"], instanceName="u_sram", newName="u_ram")
    assert _pins(ram, "u_ram")["test_en"]["tieOff"] == "1'b0"
    removed = call("removeInstance", text=ram["yamlText"], instanceName="u_ram")
    assert "u_ram" not in {node["id"] for node in removed["state"]["nodes"]}
    assert "u_ram." not in removed["yamlText"]
    assert _signals(removed) == {signal for signal in _signals(ram) if "u_ram." not in signal}
    assert removed["state"]["savedPositions"] == {"u_console": {"x": 100, "y": 20}}
    assert ".test_en" not in removed["state"]["wrapperCode"]

    removed = call("removeInstance", text=removed["yamlText"], instanceName="u_console")
    assert all(item["instance"] != "u_console" for item in removed["state"]["drcFindings"])
    assert "u_console" not in removed["yamlText"]
    assert removed["state"]["savedPositions"] == {}
    assert "uart_ip" in {entry["id"].removeprefix("ip:") for entry in removed["state"]["ipTree"]}
    call("removeInstance", text=removed["yamlText"], instanceName="u_console", error=-32602)


def test_duplicate_instance_copies_package_and_explicit_parameters(project_rpc):
    _, call = project_rpc("subsys_demo")
    original = call("load")
    duplicate = call("duplicateInstance", instanceName="u_uart")
    assert duplicate["instanceName"] == "u_uart_1"
    assert _instance(duplicate, "u_uart_1")["module"] == "uart_top"
    assert _instance(duplicate, "u_uart_1")["ipPackage"] == _instance(original, "u_uart")["ipPackage"]
    assert _instance(duplicate, "u_uart_1")["params"] == {"CLKS_PER_BIT": "8"}
    assert all(not pin["connected"] and not pin["tieOff"] and not pin["isFloating"]
               for pin in _pins(duplicate, "u_uart_1").values())
    assert _signals(original) == _signals(duplicate)
    second = call("duplicateInstance", text=duplicate["yamlText"], instanceName="u_uart")
    assert second["instanceName"] == "u_uart_2"
    explicit = call("duplicateInstance", text=second["yamlText"], instanceName="u_uart", newName="u_debug")
    assert explicit["instanceName"] == "u_debug"
    call("duplicateInstance", text=explicit["yamlText"], instanceName="u_uart", newName="u_debug", error=-32602)


@pytest.mark.parametrize(
    ("example", "source", "name", "declaration"),
    [
        ("subsys_demo", "u_clk_rst.sys_clk", "fabric__clk$local", "logic"),
        ("acceptance_example", "u_clk_gen.clk_out", "fabric_clock", "wire"),
    ],
)
def test_rename_net_preserves_fanout_and_real_wrapper(project_rpc, example, source, name, declaration):
    file, call = project_rpc(example)
    original = call("load", bundleBuses=False)
    net_id = next(edge["netId"] for edge in original["state"]["edges"] if edge["sourceEndpoint"] == source)
    for bad_name in ("bad-name", "wire", "clk_in", "arst_n"):
        call("renameNet", netId=net_id, newName=bad_name, error=-32602)
    result = call("renameNet", netId=net_id, newName=name, bundleBuses=False)
    assert f"net: {name}" in result["yamlText"]
    file.write_text(result["yamlText"], encoding="utf-8")
    reloaded = call("load", bundleBuses=False)
    assert _signals(reloaded) == _signals(original)
    fanout = [edge for edge in reloaded["state"]["edges"] if edge["netId"] == net_id]
    assert len(fanout) > 1 and {edge["netName"] for edge in fanout} == {name}
    generated = call("generateWrapper")
    assert f"{declaration} {name};" in generated["wrapperCode"]
    assert f"({name})" in generated["wrapperCode"]
    assert Path(generated["outputPath"]).read_text() == reloaded["state"]["wrapperCode"]

    wire = fanout[0]
    disconnected = call("disconnect", connIds=wire["connIds"], bundleBuses=False)
    assert _signals(disconnected) == _signals(reloaded) - set(wire["signals"])
    assert {edge["netName"] for edge in disconnected["state"]["edges"] if edge["netId"] == net_id} == {name}


def test_layout_save_merge_clear(project_rpc):
    file, call = project_rpc("subsys_demo")
    original = call("load")
    assert original["state"]["savedPositions"] == {}
    saved = call("saveLayout", positions={"u_dma": {"x": 420, "y": 120}, "u_sram": {"x": 760, "y": 120}})
    assert saved["yamlText"].startswith(original["yamlText"])
    assert saved["state"]["wrapperCode"] == original["state"]["wrapperCode"]
    updated = call("saveLayout", text=saved["yamlText"], positions={
        "u_dma": {"x": -8.5, "y": 0}, "TOP_INPUTS": {"x": 10, "y": 20},
    })
    assert updated["state"]["savedPositions"] == {
        "u_dma": {"x": -8.5, "y": 0}, "u_sram": {"x": 760, "y": 120}, "TOP_INPUTS": {"x": 10, "y": 20},
    }
    file.write_text(updated["yamlText"], encoding="utf-8")
    assert call("load")["state"]["savedPositions"] == updated["state"]["savedPositions"]
    call("saveLayout", positions={"u_dma": {"x": True, "y": 0}}, error=-32602)
    call("saveLayout", positions={"u_dma": {"x": "12", "y": 0}}, error=-32602)
    cleared = call("clearLayout")
    assert "layout:" not in cleared["yamlText"]
    assert cleared["yamlText"].strip() == original["yamlText"].strip()
    assert cleared["state"]["savedPositions"] == {}
    assert cleared["state"]["wrapperCode"] == original["state"]["wrapperCode"]
    assert "layout:" not in call("clearLayout", text=cleared["yamlText"] + "layout: {}\n")["yamlText"]


@pytest.mark.parametrize(("endpoint", "name", "link"), [
    ("TOP:clk_in", "board_clk", "assign board_clk = clk_in;"),
    ("TOP:gpio", "gpio_pad", "tran (gpio_pad[0], gpio[0]);"),
])
def test_rename_net_with_top_port_alias(project_rpc, endpoint, name, link):
    _, call = project_rpc("acceptance_example")
    original = call("load", bundleBuses=False)
    net = next(edge for edge in original["state"]["edges"] if edge["sourceEndpoint"] == endpoint)
    renamed = call("renameNet", netId=net["netId"], newName=name)
    code = renamed["state"]["wrapperCode"]
    assert re.search(rf"wire (?:\[7:0\] )?{name};", code)
    assert link in code and f"({name})" in code
    assert _signals(renamed) == _signals(original)
    generated = call("generateWrapper", text=renamed["yamlText"])
    assert generated["wrapperCode"] == code


@pytest.mark.parametrize(
    ("source", "target", "applied", "width_mismatches"),
    [
        ("u_apb_xbar::bus:apb:m0:out", "u_dma::bus:apb", 7, [("u_apb_xbar.m0_paddr", "u_dma.paddr", 8, 16)]),
        ("u_dma::bus:sram:mem:out", "u_sram::bus:sram:mem", 6, []),
        ("TOP_INPUTS::bus:apb", "u_apb_xbar::bus:apb", 8, []),
    ],
)
def test_connect_bus_restores_both_directions(project_rpc, source, target, applied, width_mismatches):
    _, call = project_rpc("subsys_demo")
    original = call("load")
    selected = next(edge for edge in original["state"]["edges"]
                    if edge["sourceHandle"] == source and edge["targetHandle"] == target)
    assert selected["isBus"]
    first_cut = call("disconnect", connIds=selected["connIds"])
    assert _signals(first_cut) == _signals(original) - set(selected["signals"])

    source_node, target_node = selected["sourceNode"], selected["targetNode"]
    if source_node == "TOP_INPUTS":
        source_node = "TOP_OUTPUTS"
    returning = next(edge for edge in first_cut["state"]["edges"]
                     if edge["sourceNode"] == target_node and edge["targetNode"] == source_node and edge["isBus"])
    cut = call("disconnect", text=first_cut["yamlText"], connIds=returning["connIds"])
    wired = call("connectBus", text=cut["yamlText"], sourceGroup=source, targetGroup=target, bundleBuses=False)
    assert wired["applied"] == applied
    assert wired["skipped"] == len(width_mismatches)
    assert [(item["source"], item["target"], item["sourceWidth"], item["targetWidth"])
            for item in wired["widthMismatches"]] == width_mismatches
    assert _signals(wired) == _signals(original)
    repeated = call("connectBus", text=wired["yamlText"], sourceGroup=source, targetGroup=target)
    assert repeated["applied"] == 0 and repeated["skipped"] == applied + len(width_mismatches)
    call("connectBus", sourceGroup="invalid::bus:apb", targetGroup=target, error=-32602)


def test_connect_bus_can_replace_existing_tie_off(project_rpc):
    _, call = project_rpc("subsys_demo")
    original = call("load")
    tied = call("setTieOff", endpoint="u_sram.mem_req", value="1'b0")
    source = "u_dma::bus:sram:mem:out"
    target = "u_sram::bus:sram:mem"
    retained = call("connectBus", text=tied["yamlText"], sourceGroup=source, targetGroup=target)
    assert retained["applied"] == 0
    assert _pins(retained, "u_sram")["mem_req"]["tieOff"] == "1'b0"
    wired = call("connectBus", text=tied["yamlText"], sourceGroup=source, targetGroup=target, replaceExisting=True)
    assert wired["applied"] == 1
    assert _signals(wired) == _signals(original)
    assert not _pins(wired, "u_sram")["mem_req"]["tieOff"]


@pytest.mark.parametrize("example", PROJECTS)
@pytest.mark.parametrize("format", ["csv", "json", "yaml"])
def test_connection_table_round_trip(project_rpc, example, format):
    file, call = project_rpc(example)
    original = call("load", bundleBuses=False)
    output = f"connections.{format}"
    exported = call("exportTable", outputPath=output, **({"format": format} if format == "yaml" else {}))
    assert exported == {
        "ok": True, "outputPath": str(file.with_name(output)),
        "rows": sum(original["state"]["stats"][key] for key in ("topPorts", "connections"))
        + (1 if example == "subsys_demo" else 3),
    }
    empty = original["yamlText"].split("top_ports:")[0] + "top_ports: []\nconnect: []\n"
    imported = call("importTable", tablePath=output, text=empty, bundleBuses=False)
    assert imported["imported"] == exported["rows"]
    assert imported["errors"] == []
    assert _signals(imported) == _signals(original)
    assert [(edge["sourceEndpoint"], edge["targetEndpoint"], edge["netName"], edge["widthMapping"])
            for edge in sorted(imported["state"]["edges"], key=lambda edge: edge["id"])] == [
                (edge["sourceEndpoint"], edge["targetEndpoint"], edge["netName"], edge["widthMapping"])
                for edge in sorted(original["state"]["edges"], key=lambda edge: edge["id"])
            ]
    assert imported["state"]["designHierarchy"]["topPorts"]
    tie_node, pin = ("u_sram", "test_en") if example == "subsys_demo" else ("u_fifo", "din")
    assert _pins(imported, tie_node)[pin]["tieOff"] == _pins(original, tie_node)[pin]["tieOff"]

    file.write_text(imported["yamlText"], encoding="utf-8")
    assert call("load")["state"]["wrapperCode"] == imported["state"]["wrapperCode"]
    again = call("importTable", tablePath=output)
    assert again["imported"] == 0 and again["skipped"] == exported["rows"] and again["errors"] == []


def test_import_table_replace_existing_tie(project_rpc):
    file, call = project_rpc("acceptance_example")
    table = file.with_name("tie.json")
    table.write_text(json.dumps([{"kind": "TIE_OFF", "destination": "u_fifo.din", "tie_off": "32'hFE"}]))
    unchanged = call("importTable", tablePath=str(table))
    assert unchanged["imported"] == 0 and len(unchanged["errors"]) == 1
    applied = call("importTable", tablePath=str(table), replaceExisting=True)
    assert applied["imported"] == 1 and applied["errors"] == []
    assert "32'hFE" in applied["yamlText"] and "32'hFE" in applied["state"]["wrapperCode"]
