"""Exercise semantic canvas signals and recursive hierarchy RPCs."""

from pathlib import Path
from shutil import copytree

import pytest

from rtl_studio.server.rpc_server import _dispatch


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
DEMO = EXAMPLES / "subsys_demo" / "peri_subsys_top.stitch.yaml"
ACCEPTANCE = EXAMPLES / "acceptance_example" / "soc_top.stitch.yaml"
SIGNAL_KINDS = {"clock", "reset", "bus_ctrl", "bus_data", "irq", "inout", "signal"}


def rpc(method, *, path=DEMO, error=False, **params):
    response = _dispatch({
        "jsonrpc": "2.0", "id": 1, "method": "project." + method,
        "params": {"filePath": str(path), **params},
    })
    if error:
        assert response["error"]["code"] == -32602, response
        return response["error"]["message"]
    assert "error" not in response, response
    return response["result"]


def nodes_by_id(state):
    return {node["id"]: node for node in state["nodes"]}


def line_at(text, line):
    assert line > 0
    return text.splitlines()[line - 1].strip()


@pytest.fixture
def demo_copy(tmp_path):
    return copytree(DEMO.parent, tmp_path / "subsys_demo") / DEMO.name


@pytest.mark.parametrize("bundled", [True, False])
def test_signal_classes_and_separate_clock_and_reset_groups(bundled):
    state = rpc("load", bundleBuses=bundled)["state"]
    assert {edge["signalKind"] for edge in state["edges"]} == SIGNAL_KINDS
    nodes = nodes_by_id(state)
    u_dma = {group["protocol"]: group for group in nodes["u_dma"]["busGroups"]
             if group["protocol"] in ("clock", "reset")}
    for kind, label, pin in (("clock", "CLK", "sys_clk"), ("reset", "RST", "sys_rst_n")):
        group = u_dma[kind]
        assert group["label"] == label
        assert [(item["portName"], item["signalKind"]) for item in group["pins"]] == [(pin, kind)]
        edge = next(edge for edge in state["edges"] if edge["targetEndpoint"] == f"u_dma.{pin}")
        assert edge["signalKind"] == kind and edge["busCount"] == 1
        assert edge["targetHandle"] == group["id"]
    assert u_dma["clock"]["id"] != u_dma["reset"]["id"]
    assert all(pin["signalKind"] in SIGNAL_KINDS for node in nodes.values()
               for group in node["busGroups"] for pin in group["pins"])
    if bundled:
        assert {edge["signalKind"] for edge in state["edges"] if edge["isBus"]} == {"bus_ctrl", "bus_data"}
    else:
        assert all(not edge["isBus"] for edge in state["edges"])
        assert next(edge for edge in state["edges"] if edge["targetEndpoint"] == "TOP:pslverr")["signalKind"] == "irq"


def test_ip_child_counts_and_root_hierarchy_context():
    state = rpc("load")["state"]
    nodes = nodes_by_id(state)
    expected = {"u_dma": 2, "u_clk_rst": 2, "u_apb_xbar": 2, "u_uart": 2, "u_spi": 1, "u_sram": 2}
    assert {name: node["childCount"] for name, node in nodes.items() if node["kind"] == "ip"} == expected
    assert all(node["hasChildren"] == (name in expected) and node["subSpecPath"] == "" for name, node in nodes.items())
    assert all(not node["hasChildren"] and node["childCount"] == 0
               for node in rpc("load", path=ACCEPTANCE)["state"]["nodes"])

    result = rpc("inspectHierarchy", instancePath=[])
    context = state["hierarchyContext"]
    assert result["state"] == state
    assert context == {
        "mode": "editable", "canPromoteEditable": False, "rtlFile": state["wrapperPath"], "specPath": str(DEMO),
        "breadcrumb": [{"instance": "peri_subsys_top", "module": "peri_subsys_top",
                        "sourceFile": state["wrapperPath"], "specPath": str(DEMO)}],
    }
    assert result["breadcrumb"] == context["breadcrumb"]


def test_connecting_a_clock_group_leaves_the_reset_group_independent():
    text = DEMO.read_text().replace(", u_dma.sys_clk", "").replace(", u_dma.sys_rst_n", "")
    nodes = nodes_by_id(rpc("load", text=text)["state"])
    source = next(group["id"] for group in nodes["u_clk_rst"]["busGroups"]
                  if group["protocol"] == "clock" and group["side"] == "right")
    target = next(group["id"] for group in nodes["u_dma"]["busGroups"] if group["protocol"] == "clock")
    result = rpc("connect", text=text, source=source, target=target, isBus=True)
    edges = {edge["targetEndpoint"]: edge for edge in result["state"]["edges"]}
    assert edges["u_dma.sys_clk"]["signalKind"] == "clock"
    assert "u_dma.sys_rst_n" not in edges


def test_inspect_dma_uses_original_rtl_and_binding_lines():
    result = rpc("inspectHierarchy", instancePath=["u_dma"], bundleBuses=False)
    state = result["state"]
    assert result["mode"] == "readonly_rtl"
    assert [entry["instance"] for entry in result["breadcrumb"]] == ["peri_subsys_top", "u_dma"]
    source = Path(result["rtlFile"])
    assert source.is_absolute() and source.name == "dma_top.sv"
    assert state["wrapperPath"] == state["designHierarchy"]["wrapperFile"] == str(source)
    assert state["wrapperCode"] == source.read_text()
    assert state["hierarchyContext"] == {
        "mode": "readonly_rtl", "canPromoteEditable": True, "rtlFile": str(source), "specPath": "",
        "breadcrumb": result["breadcrumb"],
    }

    nodes = nodes_by_id(state)
    assert {name: node["subtitle"] for name, node in nodes.items() if node["kind"] == "ip"} == {
        "u_ctrl": "dma_ctrl", "u_fifo": "dma_fifo",
    }
    assert nodes["u_fifo"]["hasChildren"] and nodes["u_fifo"]["childCount"] == 1
    code = state["wrapperCode"]
    hierarchy = state["designHierarchy"]
    assert line_at(code, hierarchy["wrapperLine"]) == "module dma_top ("
    assert line_at(code, nodes["u_fifo"]["verilogLine"]) == "dma_fifo u_fifo ("
    ports = {port["name"]: port for port in hierarchy["topPorts"]}
    assert ports["sys_clk"]["verilogLine"] == ports["sys_rst_n"]["verilogLine"]
    assert "sys_clk, sys_rst_n" in line_at(code, ports["sys_rst_n"]["verilogLine"])
    pins = {pin["portName"]: pin for group in nodes["u_ctrl"]["busGroups"] for pin in group["pins"]}
    assert ".rst_n(sys_rst_n)" in line_at(code, pins["rst_n"]["verilogLine"])
    assert ".start(write_ok" in line_at(code, pins["start"]["verilogLine"])
    assert state["edges"] and all(edge["signalKind"] in SIGNAL_KINDS and not edge["isBus"] for edge in state["edges"])
    edge = next(item for item in state["edges"] if item["targetEndpoint"] == "u_ctrl.rst_n")
    assert edge["verilogLine"] == pins["rst_n"]["verilogLine"]
    assert edge["id"] in state["lineIndex"]["verilog"][str(edge["verilogLine"])]


def test_inspect_fifo_and_leaf_at_arbitrary_depth():
    result = rpc("inspectHierarchy", instancePath=["u_dma", "u_fifo"])
    assert result["mode"] == "readonly_rtl"
    assert [entry["module"] for entry in result["breadcrumb"]] == ["peri_subsys_top", "dma_top", "dma_fifo"]
    assert Path(result["rtlFile"]).name == "dma_fifo.sv"
    memory = nodes_by_id(result["state"])["u_mem"]
    assert memory["subtitle"] == "dma_fifo_mem"
    assert not memory["hasChildren"] and memory["childCount"] == 0
    leaf = rpc("inspectHierarchy", instancePath=["u_dma", "u_fifo", "u_mem"])
    assert len(leaf["breadcrumb"]) == 4 and Path(leaf["rtlFile"]).name == "dma_fifo_mem.sv"
    assert all(node["kind"] != "ip" for node in leaf["state"]["nodes"])


def test_rtl_navigation_with_filelist_defines_and_positional_bindings(tmp_path):
    source = tmp_path / "boundary.v"
    code = """module leaf(input a, input unused, output b);
    assign b = a;
endmodule

module boundary(src, dst);
    input src;
    output dst;
    wire dst;
`ifdef INCLUDE_CHILD
    leaf u_leaf (
        src,
        ,
        dst
    );
`endif
endmodule
"""
    source.write_text(code)
    (tmp_path / "filelist.f").write_text("+define+INCLUDE_CHILD\nboundary.v\n")
    spec = tmp_path / "root.soc.yaml"
    spec.write_text("top: root\nips:\n  u_boundary:\n    from: filelist.f\n    top: boundary\n")

    state = rpc("inspectHierarchy", path=spec, instancePath=["u_boundary"])["state"]
    hierarchy = state["designHierarchy"]
    assert line_at(code, hierarchy["wrapperLine"]) == "module boundary(src, dst);"
    output = next(port for port in hierarchy["topPorts"] if port["name"] == "dst")
    assert line_at(code, output["verilogLine"]) == "output dst;"
    leaf = nodes_by_id(state)["u_leaf"]
    pins = {pin["portName"]: pin for group in leaf["busGroups"] for pin in group["pins"]}
    assert line_at(code, pins["a"]["verilogLine"]) == "src,"
    assert line_at(code, pins["b"]["verilogLine"]) == "dst"


def test_promote_dma_keeps_original_rtl_and_enables_editing(demo_copy):
    files = {path: path.read_bytes() for path in demo_copy.parent.rglob("*.sv")}
    result = rpc("promoteSubProject", path=demo_copy, instancePath=["u_dma"])
    path = demo_copy.parent / "ip" / "dma_engine" / "dma_top.soc.yaml"
    assert result["mode"] == "editable" and result["subSpecPath"] == str(path)
    assert result["yamlText"] == path.read_text()
    assert "from: dma_ctrl.sv" in result["yamlText"]
    assert "output: dma_top.generated.sv" in result["yamlText"]
    assert all(path.read_bytes() == original for path, original in files.items())
    assert set(demo_copy.parent.rglob("*.sv")) == files.keys()
    assert result["breadcrumb"][-1]["specPath"] == str(path)
    assert result["state"]["hierarchyContext"]["canPromoteEditable"] is False

    inspected = rpc("inspectHierarchy", path=demo_copy, instancePath=["u_dma"])
    assert inspected == {key: result[key] for key in inspected}
    assert nodes_by_id(rpc("load", path=demo_copy)["state"])["u_dma"]["subSpecPath"] == str(path)
    assert rpc("inspectHierarchy", path=demo_copy, instancePath=["u_dma", "u_fifo"])["mode"] == "readonly_rtl"
    assert rpc("promoteSubProject", path=demo_copy, instancePath=["u_dma"]) == result


def test_discovery_requires_matching_top_and_promotion_preserves_conflicting_spec(demo_copy):
    ip_dir = demo_copy.parent / "ip" / "dma_engine"
    mismatch = ip_dir / "dma_top.soc.yaml"
    mismatch.write_text("top: another_module\n")
    assert rpc("inspectHierarchy", path=demo_copy, instancePath=["u_dma"])["mode"] == "readonly_rtl"
    rpc("promoteSubProject", path=demo_copy, instancePath=["u_dma"], error=True)
    assert mismatch.read_text() == "top: another_module\n"

    leaf_spec = ip_dir / "dma_ctrl.composer.yaml"
    leaf_spec.write_text("top: dma_ctrl\n")
    parent = rpc("inspectHierarchy", path=demo_copy, instancePath=["u_dma"])
    ctrl = nodes_by_id(parent["state"])["u_ctrl"]
    assert ctrl["hasChildren"] and ctrl["childCount"] == 0 and ctrl["subSpecPath"] == str(leaf_spec)
    assert rpc("inspectHierarchy", path=demo_copy, instancePath=["u_dma", "u_ctrl"])["mode"] == "editable"


def test_promoted_wrapper_output_avoids_an_existing_rtl_path(demo_copy):
    existing = demo_copy.parent / "ip" / "dma_engine" / "dma_top.generated.sv"
    existing.write_text("module independent; endmodule\n")
    result = rpc("promoteSubProject", path=demo_copy, instancePath=["u_dma"])
    assert Path(result["rtlFile"]).name == "dma_top.generated.2.sv"
    assert existing.read_text() == "module independent; endmodule\n"


def test_invalid_hierarchy_paths_and_unsaved_root_text():
    assert "list" in rpc("inspectHierarchy", instancePath="u_dma", error=True)
    assert "Unknown instance" in rpc("inspectHierarchy", instancePath=["u_dma", "missing"], error=True)
    assert "select a sub-project" in rpc("promoteSubProject", instancePath=[], error=True)
    text = DEMO.read_text().replace("u_dma", "my_dma")
    inspected = rpc("inspectHierarchy", text=text, instancePath=["my_dma"])
    assert inspected["breadcrumb"][-1]["instance"] == "my_dma"
    assert inspected["state"]["topModule"] == "dma_top"
