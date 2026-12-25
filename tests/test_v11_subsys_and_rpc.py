"""Exercise Stitch v1.1 hierarchy, wrapper navigation, and editor mutations."""

import re
from collections import Counter
from pathlib import Path

import pytest

from rtl_studio.checker.drc import DrcChecker
from rtl_studio.server import protocol
from rtl_studio.server.rpc_server import _dispatch
from rtl_studio.server.yaml_spec import load_stitch_yaml


DEMO = Path(__file__).resolve().parents[1] / "examples" / "subsys_demo" / "peri_subsys_top.stitch.yaml"


def rpc(method, *, path=DEMO, error=False, **params):
    response = _dispatch({
        "jsonrpc": "2.0", "id": 1, "method": "project." + method,
        "params": {"filePath": str(path), **params},
    })
    assert response["jsonrpc"] == "2.0" and response["id"] == 1
    if error:
        assert response["error"]["code"] == -32602, response
        return response["error"]["message"]
    assert "error" not in response, response
    return response["result"]


def line_at(text, line):
    assert line > 0
    return text.splitlines()[line - 1].strip()


def assert_definition(node):
    source = Path(node["sourceFile"])
    assert source.is_absolute() and source.stem == node["module"]
    assert re.match(rf"module {node['module']}\b", line_at(source.read_text(), node["sourceLine"]))
    for child in node["children"]:
        assert_definition(child)


def test_subsystem_hierarchy_and_wrapper_locations(monkeypatch):
    calls = Counter()
    analyze = protocol.analyze_hierarchy

    def count_analysis(files, **kwargs):
        calls[tuple(kwargs["top_modules"])] += 1
        return analyze(files, **kwargs)

    monkeypatch.setattr(protocol, "analyze_hierarchy", count_analysis)
    loaded = load_stitch_yaml(DEMO)
    report = DrcChecker.run(loaded.project)
    assert (report.error_count, report.warning_count) == (0, 0)
    state = protocol.build_canvas_state(loaded, report)
    hierarchy = state["designHierarchy"]
    wrapper = Path(hierarchy["wrapperFile"])
    assert wrapper == DEMO.parent / "peri_subsys_top.sv"
    assert wrapper.read_text() == state["wrapperCode"]
    assert hierarchy["topModule"] == "peri_subsys_top"
    assert line_at(state["wrapperCode"], hierarchy["wrapperLine"]) == "module peri_subsys_top ("
    assert state["stats"]["connections"] == 59

    instances = {node["instance"]: node for node in hierarchy["instances"]}
    assert set(instances) == {"u_clk_rst", "u_apb_xbar", "u_dma", "u_uart", "u_spi", "u_sram"}
    expected_children = {
        "u_clk_rst": {"u_clk_div": "clk_div", "u_rst_sync": "rst_sync"},
        "u_apb_xbar": {"u_dec": "apb_addr_dec", "u_mux": "apb_rdata_mux"},
        "u_dma": {"u_ctrl": "dma_ctrl", "u_fifo": "dma_fifo"},
        "u_uart": {"u_tx": "uart_tx", "u_rx": "uart_rx"},
        "u_spi": {"u_shift": "spi_shift"},
        "u_sram": {"u_ctrl": "sram_ctrl_core", "u_array": "sram_array"},
    }
    for name, node in instances.items():
        assert_definition(node)
        assert {child["instance"]: child["module"] for child in node["children"]} == expected_children[name]
        package = loaded.project.ip_packages[node["ipPackage"]]
        assert Path(package.filelist_path).name == "filelist.f"
        assert package.top_module == node["module"]
        assert node["ports"] == len(loaded.project.instances[name].resolved_ports)
        assert line_at(state["wrapperCode"], node["wrapperLine"]).endswith(f" {name} (")
        assert line_at(DEMO.read_text(), node["yamlLine"]) == name + ":"
    assert instances["u_uart"]["params"] == {"CLKS_PER_BIT": "8"}
    fifo = next(child for child in instances["u_dma"]["children"] if child["instance"] == "u_fifo")
    assert [(child["instance"], child["module"]) for child in fifo["children"]] == [("u_mem", "dma_fifo_mem")]

    assert len(state["ipTree"]) == 7
    timer = next(item for item in state["ipTree"] if item["id"] == "ip:timer_ip")
    assert not timer["inCanvas"] and timer["instanceNames"] == []
    assert timer["hierarchy"][0]["instance"] == "u_cnt"
    assert calls == Counter({(item["topModule"],): 1 for item in state["ipTree"]})

    top_ports = {port["name"]: port for port in hierarchy["topPorts"]}
    assert {port["direction"] for port in top_ports.values()} == {"INPUT", "OUTPUT", "INOUT"}
    assert top_ports["paddr"]["range"] == "[15:0]" and top_ports["paddr"]["width"] == 16
    assert top_ports["gpio_io"]["range"] == "[3:0]"
    for name, port in top_ports.items():
        assert port["endpoint"] == f"TOP:{name}"
        assert port["verilogLine"] == loaded.verilog_line_map[f"port:TOP:{name}"]
        assert line_at(state["wrapperCode"], port["verilogLine"]).rstrip(",").endswith(" " + name)
        assert f"name: {name}," in line_at(DEMO.read_text(), port["yamlLine"])
    for ref, snippet in {"pin:u_dma.mem_addr": ".mem_addr", "net:mem_addr": "logic [11:0] mem_addr"}.items():
        assert line_at(state["wrapperCode"], loaded.verilog_line_map[ref]).startswith(snippet)


def test_subsystem_verilator_rpc():
    result = rpc("runVerilator")
    assert result["available"] and result["passed"], result
    assert result["exitCode"] == 0 and result["version"].startswith("Verilator ")
    assert "%Warning" not in result["stderr"], result["stderr"]


@pytest.fixture
def ports_project(tmp_path):
    (tmp_path / "device.sv").write_text(
        "module device(input wire signed [7:4] data, output wire [1:0] state, inout wire [3:0] pads);\n"
        "  assign state = data[5:4] ^ pads[1:0];\n"
        "endmodule\n"
    )
    path = tmp_path / "port_ops.stitch.yaml"
    path.write_text(
        "top: port_ops\nlanguage: sv\nansi: false\n"
        "ips:\n  u_device: {from: device.sv, top: device}\n"
        "top_ports:\n"
        "  - {name: data, dir: INPUT, width: 4}\n"
        "  - {name: u_device_data, dir: INPUT, width: 4}\n"
        "connect:\n  - tie: u_device.data = 4'b0000\n"
    )
    return path


def test_promote_rename_and_remove_top_ports(ports_project):
    path = ports_project
    initial = path.read_text()
    for endpoint in ("TOP:data", "u_device.missing", "data"):
        rpc("promoteToTop", path=path, endpoint=endpoint, error=True)
    rpc("promoteToTop", path=path, endpoint="u_device.state", portName="data", error=True)
    promoted = rpc("promoteToTop", path=path, endpoint="u_device.data", bundleBuses=False)
    assert promoted["topPortName"] == "u_device_data_2"
    project = load_stitch_yaml(path, text_override=promoted["yamlText"]).project
    port = project.top_ports["u_device_data_2"]
    assert (port.direction, port.width, port.effective_range, port.signed) == ("INPUT", 4, "[7:4]", True)
    assert not project.tie_offs
    assert [(conn.source, conn.destination) for conn in project.connections.values()] == [
        ("TOP:u_device_data_2", "u_device.data"),
    ]

    exported = rpc("promoteToTop", path=path, text=promoted["yamlText"], endpoint="u_device.state")
    assert exported["topPortName"] == "state"
    gpio = rpc("promoteToTop", path=path, text=exported["yamlText"], endpoint="u_device.pads", portName="io")
    project = load_stitch_yaml(path, text_override=gpio["yamlText"]).project
    assert project.top_ports["io"].effective_range == "[3:0]"
    assert project.top_ports["io"].direction == "INOUT"
    assert {(conn.source, conn.destination) for conn in project.connections.values()} >= {
        ("u_device.state", "TOP:state"), ("TOP:io", "u_device.pads"),
    }
    overlay = rpc("applyQuickFix", path=path, text=gpio["yamlText"], action="waive", ruleId="UNUSED_TOP_INPUT",
                  endpoint="TOP:u_device_data_2", reason="Keep the wiring waiver after renaming")

    for name in ("bad name", "state", "9invalid", "module"):
        rpc("renameTopPort", path=path, text=overlay["yamlText"], oldName="u_device_data_2", newName=name, error=True)
    rpc("renameTopPort", path=path, text=overlay["yamlText"], oldName="absent", newName="new_name", error=True)
    renamed = rpc("renameTopPort", path=path, text=overlay["yamlText"], oldName="u_device_data_2", newName="data$ext")
    loaded = load_stitch_yaml(path, text_override=renamed["yamlText"])
    assert list(loaded.project.top_ports) == ["data", "u_device_data", "data$ext", "state", "io"]
    assert "TOP:u_device_data_2" not in renamed["yamlText"]
    assert any(net.driver == "TOP:data$ext" for net in loaded.project.nets.values())
    assert next(iter(loaded.project.waivers.values())).port == "data$ext"
    assert line_at(loaded.wrapper_code, loaded.verilog_line_map["port:TOP:data$ext"]).endswith(" data$ext;")

    for name in ("io", "state", "data$ext"):
        renamed = rpc("removeTopPort", path=path, text=renamed["yamlText"], portName=name)
    project = load_stitch_yaml(path, text_override=renamed["yamlText"]).project
    assert set(project.top_ports) == {"data", "u_device_data"}
    assert not project.connections and not project.nets
    rpc("removeTopPort", path=path, portName="missing", error=True)
    assert path.read_text() == initial


def test_promoting_a_fanout_output_and_mapping_an_assign_line():
    promoted = rpc("promoteToTop", endpoint="u_clk_rst.sys_clk")
    assert promoted["topPortName"] == "sys_clk"
    assert promoted["state"]["stats"]["drcErrors"] == promoted["state"]["stats"]["drcWarnings"] == 0
    renamed = rpc("renameTopPort", text=promoted["yamlText"], oldName="sys_clk", newName="clock_monitor")
    loaded = load_stitch_yaml(DEMO, text_override=renamed["yamlText"])
    net = loaded.project.find_net_by_driver("u_clk_rst.sys_clk")
    assert net.net_name == "clock_monitor" and "TOP:clock_monitor" in net.sinks
    assert len(net.sinks) == 6

    exported = rpc("promoteToTop", text=renamed["yamlText"], endpoint="u_clk_rst.sys_clk", portName="second_clock")
    loaded = load_stitch_yaml(DEMO, text_override=exported["yamlText"])
    assignment = loaded.verilog_line_map["assignment:second_clock"]
    assert line_at(loaded.wrapper_code, assignment) == "assign second_clock = clock_monitor;"
    edge = next(edge for edge in exported["state"]["edges"] if edge["targetEndpoint"] == "TOP:second_clock")
    assert edge["verilogLine"] == assignment


def test_sync_round_trip_preserves_demo_catalog_and_waivers():
    original = DEMO.read_text()
    wrapper = (DEMO.parent / "peri_subsys_top.sv").read_text()
    overlay = original.replace("waivers: []", "waivers:\n"
                               "  - {rule: FLOATING_OUTPUT, instance: u_uart, port: uart_irq, reason: Demo waiver}")
    unchanged = rpc("syncFromWrapper", text=overlay, wrapperText=wrapper)
    assert unchanged["yamlText"] == overlay and unchanged["wrapperCode"] == wrapper

    updated = re.sub(r"(\.uart_rx\s*)\(uart_rx\)", r"\1(spi_miso)", wrapper)
    updated = re.sub(r"(\.spi_miso\s*)\(spi_miso\)", r"\1(uart_rx)", updated)
    updated = updated.replace("spi_top u_spi (", "spi_top u_spi_bridge (")
    result = rpc("syncFromWrapper", text=overlay, wrapperText=updated, bundleBuses=False)
    assert result["state"]["stats"]["drcErrors"] == result["state"]["stats"]["drcWarnings"] == 0
    assert result["wrapperCode"] == result["state"]["wrapperCode"]
    assert "spi_top u_spi_bridge (" in result["wrapperCode"]
    links = {(edge["sourceEndpoint"], edge["targetEndpoint"]) for edge in result["state"]["edges"]}
    assert ("TOP:spi_miso", "u_uart.uart_rx") in links
    assert ("TOP:uart_rx", "u_spi_bridge.spi_miso") in links
    assert ("TOP:uart_rx", "u_uart.uart_rx") not in links
    assert "from: ip/spi_ip/filelist.f" in result["yamlText"]
    assert "from: ip/timer_ip/filelist.f" in result["yamlText"]
    assert overlay.split("waivers:", 1)[1] == result["yamlText"].split("waivers:", 1)[1]
    assert DEMO.read_text() == original
    assert (DEMO.parent / "peri_subsys_top.sv").read_text() == wrapper


def test_sync_edits_ports_instances_and_tieoffs(ports_project):
    path = ports_project
    wrapper = (
        "module port_ops(output wire [1:0] result, input wire enable);\n"
        "  device u_replacement(.data(4'b1010), .state(result), .pads());\n"
        "endmodule\n"
    )
    result = rpc("syncFromWrapper", path=path, wrapperText=wrapper)
    loaded = load_stitch_yaml(path, text_override=result["yamlText"])
    assert list(loaded.project.top_ports) == ["result", "enable"]
    assert list(loaded.project.instances) == ["u_replacement"]
    assert loaded.project.tie_offs == {"u_replacement.data": "4'b1010"}
    assert "from: device.sv" in result["yamlText"]
    assert next(iter(loaded.project.connections.values())).destination == "TOP:result"

    reordered = wrapper.replace("output wire [1:0] result, input wire enable",
                                "input wire enable, output wire [1:0] result")
    changed = rpc("syncFromWrapper", path=path, text=result["yamlText"], wrapperText=reordered)
    assert [port["name"] for port in changed["state"]["designHierarchy"]["topPorts"]] == ["enable", "result"]


def test_sync_rejects_broken_or_unrepresentable_wrapper(ports_project):
    path = ports_project
    initial = path.read_bytes()
    invalid = "module port_ops(input wire foo); device u_device(.data(foo + )); endmodule\n"
    error = rpc("syncFromWrapper", path=path, wrapperText=invalid, error=True)
    assert "Cannot sync wrapper" in error and "error:" in error

    unrepresentable = "module port_ops(input wire foo); device u_device(.data({4{foo}})); endmodule\n"
    error = rpc("syncFromWrapper", path=path, wrapperText=unrepresentable, error=True)
    assert "Cannot sync wrapper" in error and "u_device.data" in error
    assert path.read_bytes() == initial
    assert not (path.parent / "port_ops.sv").exists()
