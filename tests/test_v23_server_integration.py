"""Integration tests for SoC Composer v2.3.0 server RPCs, YAML round-trip, and CanvasState."""

from rtl_studio.server.rpc_server import _dispatch


def _rpc(method, params):
    response = _dispatch({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    assert "error" not in response, response
    return response["result"]


INTERFACE_RTL = """\
interface apb_if;
    logic [7:0] request, response;
    modport master (output request, input response);
    modport slave (input request, output response);
endinterface

module apb_master (
    input logic [7:0] stim,
    output logic [7:0] response,
    apb_if.master m_apb
);
    assign m_apb.request = stim;
    assign response = m_apb.response;
endmodule

module apb_slave (apb_if.slave s_apb);
    assign s_apb.response = s_apb.request + 8'd1;
endmodule
"""


def test_v23_sv_interface_rpc_yaml_roundtrip_and_protocol(tmp_path):
    rtl = tmp_path / "iface.sv"
    rtl.write_text(INTERFACE_RTL, encoding="utf-8")
    spec = tmp_path / "top.soc.yaml"
    spec.write_text(
        """\
top: iface_top
language: sv
ips:
  u_master: {from: iface.sv, top: apb_master}
  u_slave: {from: iface.sv, top: apb_slave}
top_ports:
  - {name: stim, dir: INPUT, width: 8}
  - {name: response, dir: OUTPUT, width: 8}
connect:
  - pin: TOP:stim -> u_master.stim
  - pin: u_master.response -> TOP:response
""",
        encoding="utf-8",
    )

    connected = _rpc("project.connectInterface", {
        "filePath": str(spec),
        "source": "u_master.m_apb",
        "destination": "u_slave.s_apb",
    })
    assert connected["binding"]["interfaceType"] == "apb_if"
    assert connected["binding"]["instanceName"] == "u_apb_if_0"
    assert "interfaces:" in connected["yamlText"]
    assert "apb_if u_apb_if_0 ();" in connected["state"]["wrapperCode"]

    iface_edges = [edge for edge in connected["state"]["edges"] if edge.get("signalKind") == "sv_interface"]
    assert len(iface_edges) == 1
    edge = iface_edges[0]
    assert edge["interfaceType"] == "apb_if"
    assert edge["label"] == "apb_if"
    assert edge["netId"] == connected["binding"]["bindingId"]

    reloaded = _rpc("project.load", {"filePath": str(spec), "text": connected["yamlText"]})
    assert any(item.get("signalKind") == "sv_interface" for item in reloaded["state"]["edges"])
    lint = _rpc("project.runVerilator", {"filePath": str(spec), "text": connected["yamlText"]})
    assert lint["available"] and lint["passed"] and lint["exitCode"] == 0, lint["stderr"]

    disconnected = _rpc("project.disconnect", {
        "filePath": str(spec),
        "text": connected["yamlText"],
        "connIds": [edge["netId"]],
    })
    assert not any(item.get("signalKind") == "sv_interface" for item in disconnected["state"]["edges"])
    assert "interfaces:" not in disconnected["yamlText"]

    auto_routed = _rpc("project.connect", {
        "filePath": str(spec),
        "text": disconnected["yamlText"],
        "source": "u_master.m_apb",
        "target": "u_slave.s_apb",
    })
    assert auto_routed["needsWidthMapping"] is False
    assert any(item.get("signalKind") == "sv_interface" for item in auto_routed["state"]["edges"])


CDC_RTL = """\
module dma_fast (input logic aclk, output logic data_o);
    assign data_o = aclk;
endmodule

module uart_slow (input logic sys_clk, input logic rx_i, output logic tx_o);
    assign tx_o = sys_clk ^ rx_i;
endmodule
"""


def test_v23_cdc_clock_domains_and_regions_layout_only(tmp_path):
    rtl = tmp_path / "cdc.sv"
    rtl.write_text(CDC_RTL, encoding="utf-8")
    spec = tmp_path / "cdc_top.soc.yaml"
    spec.write_text(
        """\
top: cdc_top
language: sv
ips:
  u_dma: {from: cdc.sv, top: dma_fast}
  u_uart: {from: cdc.sv, top: uart_slow}
top_ports:
  - {name: clk_fast, dir: INPUT, width: 1}
  - {name: clk_slow, dir: INPUT, width: 1}
  - {name: tx_o, dir: OUTPUT, width: 1}
connect:
  - clk: TOP:clk_fast -> u_dma.aclk
  - clk: TOP:clk_slow -> u_uart.sys_clk
  - pin: u_dma.data_o -> u_uart.rx_i
  - pin: u_uart.tx_o -> TOP:tx_o
""",
        encoding="utf-8",
    )

    loaded = _rpc("project.load", {"filePath": str(spec)})
    nodes = {node["id"]: node for node in loaded["state"]["nodes"]}
    assert nodes["u_dma"]["clockDomains"] == ["clk_fast"]
    assert nodes["u_uart"]["clockDomains"] == ["clk_slow"]
    cdc_edge = next(edge for edge in loaded["state"]["edges"] if edge["sourceEndpoint"] == "u_dma.data_o")
    assert cdc_edge["cdcCrossing"] == {
        "sourceDomain": "clk_fast",
        "targetDomain": "clk_slow",
        "suggestion": "Insert 2-FF synchronizer or Async FIFO",
    }

    regions = [{"id": "sub_io", "label": "IO Subsystem", "nodeIds": ["u_dma", "u_uart"]}]
    saved = _rpc("project.saveRegions", {
        "filePath": str(spec), "text": loaded["yamlText"], "regions": regions,
    })
    assert saved["state"]["wrapperCode"] == loaded["state"]["wrapperCode"]
    assert saved["state"]["regions"] == regions
    assert {n["id"]: n.get("regionId") for n in saved["state"]["nodes"] if n["kind"] == "ip"} == {
        "u_dma": "sub_io", "u_uart": "sub_io",
    }
    assert "regions:" in saved["yamlText"]

    reloaded = _rpc("project.load", {"filePath": str(spec), "text": saved["yamlText"]})
    assert reloaded["state"]["regions"] == regions
    assert next(n for n in reloaded["state"]["nodes"] if n["id"] == "u_dma")["regionId"] == "sub_io"

    cleared = _rpc("project.saveRegions", {
        "filePath": str(spec), "text": saved["yamlText"], "regions": [],
    })
    assert cleared["state"]["regions"] == []
    assert "regions:" not in cleared["yamlText"]


def test_v23_sync_diff_and_apply_migration_rpc(tmp_path):
    rtl = tmp_path / "uart_ip.sv"
    rtl.write_text(
        "module uart_ip(input logic [7:0] data, input logic retired, output logic tx_en);\n"
        "    assign tx_en = (^data) ^ retired;\n"
        "endmodule\n",
        encoding="utf-8",
    )
    spec = tmp_path / "sync_top.soc.yaml"
    spec.write_text(
        """\
top: sync_top
language: sv
ips:
  u_uart: {from: uart_ip.sv, top: uart_ip}
top_ports:
  - {name: data, dir: INPUT, width: 8}
  - {name: retired_in, dir: INPUT, width: 1}
  - {name: tx, dir: OUTPUT, width: 1}
connect:
  - pin: TOP:data -> u_uart.data
  - pin: TOP:retired_in -> u_uart.retired
  - pin: u_uart.tx_en -> TOP:tx
""",
        encoding="utf-8",
    )

    loaded = _rpc("project.load", {"filePath": str(spec)})
    rtl.write_text(
        "module uart_ip(input logic [15:0] data, input logic rx_ready, output logic tx_valid);\n"
        "    assign tx_valid = (^data) ^ rx_ready;\n"
        "endmodule\n",
        encoding="utf-8",
    )

    diff = _rpc("project.syncDiff", {"filePath": str(spec), "text": loaded["yamlText"]})
    assert diff["hasChanges"] is True
    assert diff["modules"][0]["module"] == "uart_ip"
    assert [p["portName"] for p in diff["modules"][0]["addedPorts"]] == ["rx_ready", "tx_valid"]
    assert [p["portName"] for p in diff["modules"][0]["removedPorts"]] == ["retired", "tx_en"]
    assert diff["modules"][0]["widthChangedPorts"][0]["newWidth"] == 16
    assert any(
        item["oldPort"] == "u_uart.tx_en" and item["newPort"] == "u_uart.tx_valid"
        for item in diff["suggestedRenames"]
    )
    assert any(item["source"] == "u_uart.tx_en" and item.get("netName") for item in diff["affectedConnections"])

    applied = _rpc("project.applySyncDiff", {
        "filePath": str(spec),
        "text": loaded["yamlText"],
        "acceptRenames": [["u_uart.tx_en", "u_uart.tx_valid"]],
    })
    assert applied["summary"]["renamed_connections"] == 1
    assert "u_uart.tx_valid -> TOP:tx" in applied["yamlText"]
    assert "u_uart.retired" not in applied["yamlText"]
    assert any(edge["sourceEndpoint"] == "u_uart.tx_valid" for edge in applied["state"]["edges"])

    after = _rpc("project.syncDiff", {"filePath": str(spec), "text": applied["yamlText"]})
    assert after["hasChanges"] is False


def test_v23_surgical_patch_rpc_preserves_comments(tmp_path):
    rtl = tmp_path / "leaf.sv"
    rtl.write_text(
        "module leaf #(parameter int W = 8)(input logic [W-1:0] din, output logic [W-1:0] dout);\n"
        "    assign dout = din;\n"
        "endmodule\n",
        encoding="utf-8",
    )
    spec = tmp_path / "patch_top.soc.yaml"
    old_yaml = """\
top: patch_top
language: sv
ips:
  u_leaf:
    from: leaf.sv
    top: leaf
    params:
      W: 8
top_ports:
  - {name: din, dir: INPUT, width: 8}
  - {name: dout, dir: OUTPUT, width: 8}
connect:
  - pin: TOP:din -> u_leaf.din
  - pin: u_leaf.dout -> TOP:dout
"""
    new_yaml = old_yaml.replace("  - pin: TOP:din -> u_leaf.din\n", "  - tie: u_leaf.din = 8'hA5\n")
    spec.write_text(new_yaml, encoding="utf-8")

    handwritten = (
        "// Copyright 2026 SoC Team - keep verbatim\n"
        "module patch_top (\n"
        "    input logic [7:0] din,\n"
        "    output logic [7:0] dout\n"
        ");\n"
        "    // Critical timing block comment\n"
        "    leaf #(.W(8)) u_leaf (\n"
        "        .din (din),\n"
        "        .dout (dout)\n"
        "    );\n"
        "endmodule\n"
    )

    with_old = _rpc("project.surgicalPatch", {
        "filePath": str(spec), "text": new_yaml, "oldText": old_yaml, "originalRtl": handwritten,
    })
    assert with_old["ok"] is True
    assert with_old["unpatchableReasons"] == []
    assert with_old["preservedCommentCount"] >= 2
    assert "// Copyright 2026 SoC Team - keep verbatim" in with_old["patchedText"]
    assert "// Critical timing block comment" in with_old["patchedText"]
    assert ".din (8'hA5)" in with_old["patchedText"]
    assert with_old["unifiedDiff"] and len(with_old["hunks"]) == 1

    without_old = _rpc("project.surgicalPatch", {
        "filePath": str(spec), "text": new_yaml, "originalRtl": handwritten,
    })
    assert without_old["ok"] is True
    assert ".din (8'hA5)" in without_old["patchedText"]
