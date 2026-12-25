"""Exercise the declarative project and the headless editor's stdio protocol."""

import json
import select
import subprocess
import sys
from pathlib import Path

import pytest

from rtl_studio.checker.drc import DrcChecker
from rtl_studio.generator.verilator import run_verilator_lint, verilator_version
from rtl_studio.server.protocol import build_canvas_state
from rtl_studio.server.yaml_spec import dump_stitch_yaml, load_stitch_yaml

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "acceptance_example"
ACCEPTANCE = EXAMPLE / "soc_top.stitch.yaml"


@pytest.fixture
def rpc():
    with subprocess.Popen(
        [sys.executable, "-m", "rtl_studio.server.rpc_server"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ) as server:
        counter = 0

        def exchange(payload, *, encoded=False):
            server.stdin.write((payload if encoded else json.dumps(payload)) + "\n")
            server.stdin.flush()
            assert select.select([server.stdout], [], [], 30)[0], "JSON-RPC server did not flush a response"
            return json.loads(server.stdout.readline())

        def call(method, *, error=None, **params):
            nonlocal counter
            counter += 1
            reply = exchange({"jsonrpc": "2.0", "id": counter, "method": method, "params": params})
            assert reply["jsonrpc"] == "2.0"
            assert reply["id"] == counter
            if error is not None:
                assert reply["error"]["code"] == error, reply
                return reply["error"]
            assert "error" not in reply, reply
            return reply["result"]

        call.exchange = exchange
        try:
            yield call
        finally:
            server.stdin.close()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=10)
            assert not server.stdout.read(), "Unexpected output on the JSON-RPC stream"
            assert server.returncode == 0, server.stderr.read()


def _line(text, token):
    return next(number for number, line in enumerate(text.splitlines(), 1) if token in line)


def _ports(state, node_id):
    node = next(node for node in state["nodes"] if node["id"] == node_id)
    return {pin["portName"]: pin for group in node["busGroups"] for pin in group["pins"]}


def test_acceptance_yaml_and_canvas():
    text = ACCEPTANCE.read_text()
    loaded = load_stitch_yaml(ACCEPTANCE)
    project = loaded.project
    report = DrcChecker.run(project)
    assert len(project.tie_offs) == 3
    assert [finding.rule_id for finding in report.findings] == ["FLOATING_OUTPUT"] * 3
    assert project.instances["u_fifo64"].parameter_overrides == {"DATA_WIDTH": "64", "ADDR_WIDTH": "6"}
    assert project.get_endpoint("u_fifo64.din").width == 64
    assert dump_stitch_yaml(project) == text

    expected = {
        "ip:u_fifo64": "u_fifo64:",
        "conn:u_clk_gen.clk_out->u_apb.pclk": "- clk: u_clk_gen.clk_out",
        "net:clk_out": "- clk: u_clk_gen.clk_out",
        "tie:u_fifo.din": "- tie: u_fifo.din",
    }
    for mark, snippet in expected.items():
        assert text.splitlines()[loaded.line_map[mark] - 1].strip().startswith(snippet)
    assert text.splitlines()[loaded.line_map["top_port:gpio"] - 1].strip() == "- name: gpio"
    wrapper = loaded.wrapper_code
    assert loaded.verilog_line_map["ip:u_fifo64"] == _line(wrapper, ") u_fifo64 (")
    assert loaded.verilog_line_map["port:u_apb.pclk"] == _line(wrapper, ".pclk ")
    assert loaded.verilog_line_map["top_port:gpio"] == _line(wrapper, "inout")
    assert loaded.verilog_line_map["net:clk_out"] == _line(wrapper, "wire clk_out;")

    state = build_canvas_state(loaded, report, bundle_buses=False)
    assert state["protocolVersion"] == 2
    assert state["stats"] == {
        "ips": 7, "modules": 6, "connections": 35, "topPorts": 23, "drcErrors": 0, "drcWarnings": 3,
    }
    assert len(state["ipTree"]) == 6
    assert len(state["edges"]) == 35
    edge = next(edge for edge in state["edges"] if edge["targetEndpoint"] == "u_apb.pclk")
    assert edge["targetHandle"] == "u_apb::bus:clk_rst"
    assert edge["yamlLine"] == loaded.line_map[f"conn:{edge['connIds'][0]}"]
    assert edge["verilogLine"] == loaded.verilog_line_map["port:u_apb.pclk"]
    assert set(state["lineIndex"]["yaml"][str(edge["yamlLine"])]) >= {edge["id"], "u_clk_gen", "u_apb"}
    assert set(state["lineIndex"]["verilog"][str(edge["verilogLine"])]) >= {edge["id"], "u_apb"}
    assert next(node["kind"] for node in state["nodes"] if node["id"] == "u_apb") == "ip"
    assert _ports(state, "u_fifo")["din"]["tieOff"] == "32'b0"
    assert _ports(state, "u_fifo64")["din"]["range"] == "[63:0]"
    finding = next(finding for finding in state["drcFindings"] if finding["endpoint"] == "u_fifo.dout")
    assert finding["rtlFile"].endswith("/fifo.sv")
    assert finding["rtlLine"] > 0
    assert {fix["action"] for fix in finding["quickFixes"]} == {"export_to_top", "waive"}


def test_acceptance_real_verilator():
    version = verilator_version()
    if not version:
        pytest.skip("Verilator is unavailable")
    loaded = load_stitch_yaml(ACCEPTANCE)
    result = run_verilator_lint(loaded.project, loaded.wrapper_code)
    assert result.available and result.passed, result.stderr
    assert result.version == version


def test_rpc_stdio_protocol_and_acceptance(rpc):
    ping = rpc("ping")
    assert ping["ok"] and ping["version"] == "0.1.0" and ping["pyslang"]
    scanned = rpc("workspace.scan", workspaceRoot=str(EXAMPLE))
    assert set(scanned["projects"]) == {str(ACCEPTANCE), str(EXAMPLE / "acceptance_example.rtlis")}
    result = rpc("project.load", filePath=str(ACCEPTANCE))
    original = result["yamlText"]
    assert result["state"]["wrapperPath"] == str(EXAMPLE / "acceptance_top.v")
    assert result["state"]["stats"]["connections"] == 35
    update = rpc("project.updateText", filePath=str(ACCEPTANCE), text="# editor overlay\n" + original)
    assert update["state"]["stats"] == result["state"]["stats"]
    assert update["state"]["nodes"][0]["yamlLine"] == result["state"]["nodes"][0]["yamlLine"] + 1
    assert ACCEPTANCE.read_text() == original
    rpc("project.load", filePath=str(ACCEPTANCE), text="ips:\n  broken", error=-32602)
    assert rpc.exchange("{", encoded=True)["error"]["code"] == -32700
    assert rpc.exchange([])["error"]["code"] == -32600
    assert rpc.exchange([
        {"jsonrpc": "2.0", "method": "ping"},
        {"jsonrpc": "2.0", "method": "no-such-method", "id": "unknown"},
        {"jsonrpc": "2.0", "method": "ping", "params": [], "id": None},
    ]) == [
        {"jsonrpc": "2.0", "id": "unknown", "error": {"code": -32601, "message": "Method not found"}},
        {"jsonrpc": "2.0", "id": None, "result": ping},
    ]
    lint = rpc("project.runVerilator", filePath=str(ACCEPTANCE))
    assert lint["available"] == bool(ping["verilator"])
    if lint["available"]:
        assert lint["passed"], lint["stderr"]
        assert lint["version"] == ping["verilator"]
    assert lint["walltimeMs"] >= 0


def test_rpc_hierarchical_filelist_and_canvas_edits(rpc, tmp_path):
    rtl = tmp_path / "rtl"
    rtl.mkdir()
    (rtl / "leaf.sv").write_text("module leaf(output wire [1:0] q); assign q = 2'b11; endmodule\n")
    (rtl / "producer.sv").write_text(
        "module producer(output wire [1:0] q2, output wire diagnostic);\n"
        "  leaf u_leaf(.q(q2)); assign diagnostic = q2[0];\nendmodule\n"
    )
    (rtl / "filelist.f").write_text("leaf.sv\nproducer.sv\n")
    (rtl / "consumer.sv").write_text(
        "module consumer(input wire [3:0] d4, input wire en, input wire clk, input wire enable, "
        "output wire q); assign q = en & d4[0]; endmodule\n"
    )
    file_path = tmp_path / "interconnect.stitch.yaml"
    file = str(file_path)
    original = (
        "# Keep this project comment\r\n"
        "top: fabric_top  # Scope\r\n"
        "language: verilog\r\n"
        "ips:\r\n"
        "  u_consumer: {from: rtl/consumer.sv, top: consumer} # Keep this inline IP\r\n"
        "top_ports:\r\n"
        "  - {name: clk, dir: INPUT, width: 1} # Keep this inline port\r\n"
        "connect: []\r\n"
        "waivers: []\r\n"
    )
    file_path.write_bytes(original.encode())
    assert str(rtl / "filelist.f") in rpc("workspace.scan", workspaceRoot=str(tmp_path))["filelists"]
    catalog = rpc("project.addIp", filePath=file, sourcePath="rtl/filelist.f", ipName="producer_ip")
    assert catalog["state"]["stats"]["ips"] == 1
    package = next(ip for ip in catalog["state"]["ipTree"] if ip["id"] == "ip:producer_ip")
    assert package["topModule"] == "producer" and package["instanceNames"] == []
    assert package["label"] == "filelist.f"
    assert package["hierarchy"][0]["instance"] == "u_leaf"
    assert package["hierarchy"][0]["module"] == "leaf"
    assert package["hierarchy"][0]["ports"] == 1
    rpc("project.instantiateIp", filePath=file, text=catalog["yamlText"], moduleName="leaf", error=-32602)
    placed = rpc(
        "project.instantiateIp", filePath=file, text=catalog["yamlText"], moduleName="producer", instanceName="u_src",
    )
    assert placed["state"]["stats"]["ips"] == 2
    assert "producer u_src (" in placed["state"]["wrapperCode"]
    assert "leaf u_leaf (" not in placed["state"]["wrapperCode"]
    for line in original.splitlines(keepends=True)[:7]:
        assert line in placed["yamlText"]
    assert "\r\n" in placed["yamlText"].replace("\r\n", "CRLF", 1)
    assert "\n" not in placed["yamlText"].replace("\r\n", "")

    src, dst = "u_src.q2", "u_consumer.d4"
    need = rpc("project.connect", filePath=file, text=placed["yamlText"], source=src, target=dst)
    assert need == {
        "needsWidthMapping": True, "source": src, "target": dst, "sourceWidth": 2, "targetWidth": 4,
        "allowedMappings": ["EXTEND_ZERO", "EXTEND_SIGN", "EXTEND_CUSTOM"],
    }
    linked = rpc(
        "project.connect", filePath=file, text=placed["yamlText"], source=src, target=dst,
        widthMapping="EXTEND_CUSTOM", customPad="2'b10",
    )
    assert linked["needsWidthMapping"] is False
    assert "{2'b10, q2}" in linked["state"]["wrapperCode"]
    assert "mapping: EXTEND_CUSTOM\r\n    pad: 2'b10" in linked["yamlText"]
    state = linked["state"]
    conn = next(edge for edge in state["edges"] if edge["targetEndpoint"] == dst)
    detached = rpc("project.disconnect", filePath=file, text=linked["yamlText"], connIds=conn["connIds"])
    assert detached["state"]["stats"]["connections"] == 0
    assert "EXTEND_CUSTOM" not in detached["yamlText"]

    tied = rpc("project.applyQuickFix", filePath=file, text=linked["yamlText"], action="tie_off_0", endpoint="u_consumer.en")
    imported = rpc(
        "project.applyQuickFix", filePath=file, text=tied["yamlText"],
        action="import_from_top", endpoint="u_consumer.enable",
    )
    exported = rpc(
        "project.applyQuickFix", filePath=file, text=imported["yamlText"], action="export_to_top", endpoint="u_consumer.q",
    )
    waived = rpc(
        "project.applyQuickFix", filePath=file, text=exported["yamlText"], action="waive", endpoint="u_src.diagnostic",
        ruleId="FLOATING_OUTPUT", reason="Diagnostic # intentionally unused",
    )
    assert 'reason: "Diagnostic # intentionally unused"' in waived["yamlText"]
    assert any(finding["waived"] for finding in waived["state"]["drcFindings"])
    preview = rpc("project.smartConnect", filePath=file, text=waived["yamlText"], mode="auto", dryRun=True)
    assert preview["connectedCount"] == 1 and preview["yamlText"] == waived["yamlText"]
    smart = rpc("project.smartConnect", filePath=file, text=waived["yamlText"], mode="auto")
    assert smart["connectedCount"] == 1
    assert smart["state"]["stats"]["drcErrors"] == smart["state"]["stats"]["drcWarnings"] == 0
    generated = rpc("project.generateWrapper", filePath=file, text=smart["yamlText"], language="sv", ansiStyle=False)
    assert Path(generated["outputPath"]) == tmp_path / "fabric_top.sv"
    assert Path(generated["outputPath"]).read_text() == generated["wrapperCode"]
    assert "module fabric_top (\n    clk," in generated["wrapperCode"]
    rpc("project.generateWrapper", filePath=file, text=smart["yamlText"], language="sv",
        outputPath="rtl/consumer.sv", error=-32602)
    assert file_path.read_bytes() == original.encode()

    restored_path = tmp_path / "recovered.stitch.yaml"
    restored = rpc(
        "project.reverseImport", sources=[generated["outputPath"], str(rtl / "filelist.f"), str(rtl / "consumer.sv")],
        topModule="fabric_top", outputYamlPath=str(restored_path),
    )
    assert restored_path.read_text() == restored["yamlText"]
    assert restored["report"]["imported_instances"] == 2
    assert restored["report"]["imported_tie_offs"] == 1
    assert restored["report"]["imported_connections"] == smart["state"]["stats"]["connections"]
    assert restored["state"]["wrapperPath"] == str(tmp_path / "fabric_top.generated.sv")
    assert "{2'b10, q2}" in restored["state"]["wrapperCode"]


def test_bus_rules_and_handles_preserve_unrelated_rules(rpc, tmp_path):
    module = tmp_path / "target.sv"
    module.write_text(
        "module target(input wire [7:0] paddr, input wire pwrite, input wire [7:0] pwdata, input wire other, "
        "output wire [7:0] prdata); assign prdata = pwrite ? pwdata : paddr; endmodule\n"
    )
    path = str(tmp_path / "soc_top.yaml")
    text = """\
top: fabric
ips:
  u_bus: {from: [target.sv], top: target}
top_ports:
  - {name: cpu_paddr, dir: INPUT, width: 8}
  - {name: cpu_pwrite, dir: INPUT, width: 1}
  - {name: cpu_pwdata, dir: INPUT, width: 8}
  - {name: cpu_prdata, dir: OUTPUT, width: 8}
  - {name: other, dir: INPUT, width: 1}
connect:
  # Wiring comment
  - bus: TOP:apb:cpu <-> u_bus.apb # preserve this declaration
"""
    original = rpc("project.load", filePath=path, text=text)
    stats = original["state"]["stats"]
    assert stats["connections"] == 4
    assert stats["drcErrors"] == 1
    bundle = next(edge for edge in original["state"]["edges"] if edge["isBus"])
    assert bundle["busCount"] == 3 and len(bundle["connIds"]) == 3
    edit = rpc("project.connect", filePath=path, text=text, source="TOP:other", target="u_bus.other")
    assert "# preserve this declaration" in edit["yamlText"]
    assert edit["state"]["stats"]["connections"] == 5
    disconnected = rpc(
        "project.disconnect", filePath=path, text=text, endpoint="u_bus.pwrite", bundleBuses=False,
    )
    assert disconnected["state"]["stats"]["connections"] == 3
    assert "# Wiring comment" in disconnected["yamlText"]
    assert "# preserve this declaration" in disconnected["yamlText"]
    assert "pwrite ->" not in disconnected["yamlText"]
    wired = rpc(
        "project.connect", filePath=path, text=text.split("connect:")[0] + "connect: []\n",
        source="TOP_INPUTS::bus:apb:cpu", target="u_bus::bus:apb",
    )
    assert wired["state"]["stats"]["connections"] == 4
    assert wired["state"]["stats"]["drcErrors"] == 1


@pytest.mark.parametrize("suffix", [".rtlis", ".ldrit"])
def test_legacy_project_and_editor_overlay(suffix, tmp_path):
    original = EXAMPLE / "acceptance_example.rtlis"
    if suffix == ".rtlis":
        path = original
        text = None
    else:
        path = tmp_path / ("acceptance" + suffix)
        project = load_stitch_yaml(original).project
        project.save(path)
        text = path.read_text()
    loaded = load_stitch_yaml(path, text_override=text)
    assert len(loaded.project.instances) == 7
    overlay = dump_stitch_yaml(loaded.project)
    reparsed = load_stitch_yaml(path, text_override=overlay)
    assert len(reparsed.project.connections) == 35
    assert DrcChecker.run(reparsed.project).warning_count == 3


def test_legacy_rpc_mutation_keeps_project_format(rpc):
    path = EXAMPLE / "acceptance_example.rtlis"
    result = rpc("project.applyQuickFix", filePath=str(path), action="export_to_top", endpoint="u_fifo.dout")
    assert json.loads(result["yamlText"])["format"] == "RTL Integration Studio Project"
    assert result["state"]["stats"]["connections"] == 36
    assert len(load_stitch_yaml(path).project.connections) == 35


def test_update_text_keeps_stale_width_mapping_visible(rpc, tmp_path):
    rtl = tmp_path / "rtl"
    rtl.mkdir()
    (rtl / "consumer.v").write_text("module consumer(input [3:0] data); endmodule\n")
    path = str(tmp_path / "soc_top.yaml")
    text = """\
top: fabric
output: rtl/fabric.v
ips:
  consumer0:
    from: rtl
    top: consumer
top_ports:
- name: data
  dir: INPUT
  width: 4
connect:
- pin: TOP:data -> consumer0.data
waivers: []
"""
    loaded = rpc("project.load", filePath=path, text=text)
    assert loaded["state"]["stats"]["drcErrors"] == 0
    result = rpc("project.generateWrapper", filePath=path, text=text)
    assert result["outputPath"] == str(rtl / "fabric.v")
    assert rpc("project.load", filePath=path, text=text)["state"]["stats"]["modules"] == 1
    edited = rpc("project.updateText", filePath=path, text=text.replace("width: 4", "width: 3"))
    assert edited["state"]["stats"]["connections"] == 1
    assert edited["state"]["edges"][0]["isStale"]
    assert _ports(edited["state"], "consumer0")["data"]["stale"]
    assert any(finding["ruleId"] == "WIDTH_MISMATCH" for finding in edited["state"]["drcFindings"])
