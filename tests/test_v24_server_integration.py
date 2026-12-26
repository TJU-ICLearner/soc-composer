"""End-to-end server & project integration tests for SoC Composer v2.4.0."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from rtl_studio.core.bus_templates import (
    BusMemberTemplate,
    BusProtocolTemplate,
    NamingConvention,
)
from rtl_studio.core.project import Project
from rtl_studio.server.rpc_server import _dispatch
from rtl_studio.server.yaml_spec import dump_stitch_yaml, load_stitch_yaml

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _rpc(method: str, params: dict | None = None) -> dict:
    req = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        req["params"] = params
    resp = _dispatch(req)
    assert resp is not None
    assert "error" not in resp, f"RPC {method} failed: {resp.get('error')}"
    return resp["result"]


def _rpc_error(method: str, params: dict | None = None) -> dict:
    req = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    resp = _dispatch(req)
    assert resp is not None
    assert "error" in resp, f"Expected RPC error for {method}, got {resp}"
    return resp["error"]


def _sample_template_dict() -> dict:
    return {
        "name": "DMA_CMD",
        "display_name": "DMA Command Bus",
        "signal_class": "bus_ctrl",
        "color_hex": "#14B8A6",
        "master_prefixes": ["m_dma_"],
        "slave_prefixes": ["s_dma_"],
        "min_match_members": 2,
        "members": [
            {
                "role": "cmd_valid",
                "aliases": ["valid"],
                "direction_from_master": "out",
                "required": True,
                "width_hint": 1,
            },
            {
                "role": "cmd_ready",
                "aliases": ["ready"],
                "direction_from_master": "in",
                "required": True,
                "width_hint": 1,
            },
            {
                "role": "cmd_addr",
                "aliases": ["addr"],
                "direction_from_master": "out",
                "required": True,
                "width_hint": 32,
            },
        ],
    }


def _sample_naming_dict() -> dict:
    return {
        "net_template": "{bus}_{role}",
        "header_template": (
            "Copyright (c) 2026 {company}\n"
            "Author: {author}\n"
            "Module: {top_name} ({hdl_lang})"
        ),
        "author": "SoC Integration Team",
        "company": "Acme Silicon",
        "indent_spaces": 2,
        "port_align": True,
        "signal_prefix": "w_",
    }


def _create_custom_bus_project(tmp_path: Path) -> Path:
    (tmp_path / "dma_src.sv").write_text(
        """\
module dma_src (
    input  logic        clk,
    input  logic        rst_n,
    output logic        m_dma_cmd_valid,
    input  logic        m_dma_cmd_ready,
    output logic [31:0] m_dma_cmd_addr
);
    assign m_dma_cmd_valid = clk & rst_n;
    assign m_dma_cmd_addr  = 32'h0;
    wire _unused_ready = m_dma_cmd_ready;
endmodule
""",
        encoding="utf-8",
    )
    (tmp_path / "dma_dst.sv").write_text(
        """\
module dma_dst (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        s_dma_cmd_valid,
    output logic        s_dma_cmd_ready,
    input  logic [31:0] s_dma_cmd_addr,
    output logic        done
);
    assign s_dma_cmd_ready = clk & rst_n;
    assign done = s_dma_cmd_valid ^ (^s_dma_cmd_addr);
endmodule
""",
        encoding="utf-8",
    )
    spec_path = tmp_path / "dma_subsys.soc.yaml"
    spec_path.write_text(
        """\
top: dma_subsys
language: sv
output: dma_subsys.sv

ips:
  u_src:
    from: dma_src.sv
    top: dma_src
  u_dst:
    from: dma_dst.sv
    top: dma_dst

top_ports:
  - {name: clk, dir: INPUT, width: 1}
  - {name: rst_n, dir: INPUT, width: 1}
  - {name: done, dir: OUTPUT, width: 1}

connect:
  - clk: TOP:clk -> [u_src.clk, u_dst.clk]
  - rst: TOP:rst_n -> [u_src.rst_n, u_dst.rst_n]
  - pin: u_src.m_dma_cmd_valid -> u_dst.s_dma_cmd_valid
  - pin: u_dst.s_dma_cmd_ready -> u_src.m_dma_cmd_ready
  - pin: u_src.m_dma_cmd_addr -> u_dst.s_dma_cmd_addr
  - pin: u_dst.done -> TOP:done
""",
        encoding="utf-8",
    )
    return spec_path


def test_project_team_conventions_undo_redo_and_serialization() -> None:
    project = Project("conventions_demo")
    assert project.bus_templates == []
    assert project.naming_convention is None

    tpl = BusProtocolTemplate.from_dict(_sample_template_dict())
    naming = NamingConvention.from_dict(_sample_naming_dict())

    with project.transaction("Set team conventions"):
        project.bus_templates = [tpl]
        project.naming_convention = naming

    assert len(project.bus_templates) == 1
    assert project.naming_convention == naming

    serialized = json.loads(json.dumps(project.to_dict()))
    restored = Project.from_dict(serialized)
    assert restored.bus_templates == [tpl]
    assert restored.naming_convention == naming

    assert project.undo() == "Set team conventions"
    assert project.bus_templates == []
    assert project.naming_convention is None

    assert project.redo() == "Set team conventions"
    assert project.bus_templates == [tpl]
    assert project.naming_convention == naming


def test_rpc_capabilities_advertise_all_v24_methods() -> None:
    expected = {
        "project.getTeamConventions",
        "project.saveTeamConventions",
        "project.importIpxact",
        "project.exportIpxact",
        "project.exportReviewPack",
    }
    ping = _rpc("ping")
    caps = _rpc("backend.capabilities")
    assert expected.issubset(set(ping["methods"]))
    assert expected.issubset(set(caps["methods"]))


def test_yaml_round_trip_and_save_team_conventions_with_verilator(tmp_path: Path) -> None:
    spec_path = _create_custom_bus_project(tmp_path)

    # Backwards-compatible when bus_templates and naming are absent.
    initial = _rpc("project.getTeamConventions", {"filePath": str(spec_path)})
    assert initial == {"busTemplates": [], "naming": None}
    loaded_initial = load_stitch_yaml(spec_path)
    dumped_initial = dump_stitch_yaml(loaded_initial.project)
    assert "bus_templates:" not in dumped_initial
    assert "naming:" not in dumped_initial

    # Validation rejects malformed templates / placeholders.
    err = _rpc_error(
        "project.saveTeamConventions",
        {
            "filePath": str(spec_path),
            "busTemplates": [{"name": "", "members": []}],
            "naming": {"net_template": "{bad_placeholder}"},
        },
    )
    assert err["code"] == -32602

    # Valid save persists .soc.yaml, updates CanvasState, and regenerates wrapper with custom header.
    saved = _rpc(
        "project.saveTeamConventions",
        {
            "filePath": str(spec_path),
            "busTemplates": [_sample_template_dict()],
            "naming": _sample_naming_dict(),
        },
    )
    assert saved["teamConventions"]["busTemplates"][0]["name"] == "DMA_CMD"
    assert saved["teamConventions"]["naming"]["company"] == "Acme Silicon"
    assert saved["state"]["teamConventions"] == saved["teamConventions"]
    assert saved["canvasState"] == saved["state"]

    # Custom private bus protocol must show cleanly as bundled bus groups on Canvas!
    src_node = next(node for node in saved["state"]["nodes"] if node["id"] == "u_src")
    dma_groups = [group for group in src_node["busGroups"] if group["protocol"] == "DMA_CMD"]
    assert dma_groups
    assert sum(group["count"] for group in dma_groups) == 3
    assert all(group.get("interfaceId") for group in dma_groups)
    assert all(pin["signalKind"] == "bus_ctrl" for group in dma_groups for pin in group["pins"])

    # Verify .soc.yaml persisted on disk and reloads cleanly!
    yaml_text = spec_path.read_text(encoding="utf-8")
    assert "bus_templates:" in yaml_text
    assert "DMA_CMD" in yaml_text
    assert "naming:" in yaml_text
    reloaded = _rpc("project.getTeamConventions", {"filePath": str(spec_path)})
    assert reloaded == saved["teamConventions"]

    # Verify wrapper was regenerated with custom team header and passes real Verilator lint!
    wrapper_file = tmp_path / "dma_subsys.sv"
    assert wrapper_file.is_file()
    wrapper_text = wrapper_file.read_text(encoding="utf-8")
    assert "Copyright (c) 2026 Acme Silicon" in wrapper_text
    assert "Author: SoC Integration Team" in wrapper_text

    if shutil.which("verilator"):
        lint = _rpc("project.runVerilator", {"filePath": str(spec_path)})
        assert lint["available"] is True
        assert lint["passed"] is True, f"Verilator lint failed: {lint['stderr']}"


@pytest.mark.parametrize("schema_version", ["1685-2014", "1685-2009"])
def test_ipxact_export_and_reimport_round_trip_via_rpc(tmp_path: Path, schema_version: str) -> None:
    # Copy subsys_demo into tmp_path to guarantee zero repo pollution.
    demo_dir = tmp_path / "subsys_demo"
    shutil.copytree(EXAMPLES / "subsys_demo", demo_dir)
    spec_path = demo_dir / "peri_subsys_top.stitch.yaml"

    exported = _rpc(
        "project.exportIpxact",
        {
            "filePath": str(spec_path),
            "vendor": "acme.semi",
            "library": "subsys",
            "version": "2.4",
            "schemaVersion": schema_version,
        },
    )
    xml_path = Path(exported["xmlPath"])
    assert xml_path.is_file()
    assert xml_path.name == "peri_subsys_top.ipxact.xml"
    assert exported["vlnv"] == "acme.semi:subsys:peri_subsys_top:2.4"
    assert exported["schemaVersion"] == schema_version
    assert exported["portCount"] == 19
    assert exported["busInterfaceCount"] >= 1

    # Create a fresh consumer project and import the exported IP-XACT XML (place=True).
    consumer_dir = tmp_path / "consumer"
    consumer_dir.mkdir()
    consumer_spec = consumer_dir / "soc_top.soc.yaml"
    consumer_spec.write_text("top: soc_top\nlanguage: sv\n", encoding="utf-8")

    imported = _rpc(
        "project.importIpxact",
        {
            "filePath": str(consumer_spec),
            "xmlPath": str(xml_path),
            "place": True,
        },
    )
    assert imported["vlnv"] == "acme.semi:subsys:peri_subsys_top:2.4"
    assert imported["moduleName"] == "peri_subsys_top"
    assert imported["portCount"] == 19
    assert imported["busInterfaceCount"] == exported["busInterfaceCount"]
    assert imported["warnings"] == []
    assert any(node["subtitle"] == "peri_subsys_top" for node in imported["canvasState"]["nodes"])

    # Verify persisted consumer YAML reloads cleanly via project.load!
    reloaded = _rpc("project.load", {"filePath": str(consumer_spec)})
    assert any(node["subtitle"] == "peri_subsys_top" for node in reloaded["state"]["nodes"])


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_export_review_pack_via_rpc_en_and_zh(tmp_path: Path, lang: str) -> None:
    spec_path = EXAMPLES / "subsys_demo" / "peri_subsys_top.stitch.yaml"
    out_dir = tmp_path / f"review_{lang}"
    custom_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200" viewBox="0 0 400 200">'
        '<rect width="400" height="200" fill="#ffffff"/>'
        '<path d="M20 100 L380 100" stroke="#0284c7" stroke-width="2" fill="none"/>'
        "</svg>"
    )
    result = _rpc(
        "project.exportReviewPack",
        {
            "filePath": str(spec_path),
            "outputDir": str(out_dir),
            "lang": lang,
            "canvasSvg": custom_svg,
            "author": "QA Engineer",
            "revision": "v2.4.0",
        },
    )
    assert Path(result["outputDir"]) == out_dir.resolve()
    md_path = Path(result["markdownPath"])
    html_path = Path(result["htmlPath"])
    svg_path = Path(result["svgPath"])
    assert md_path.is_file()
    assert html_path.is_file()
    assert svg_path.is_file()
    assert result["summary"]["top_module"] == "peri_subsys_top"
    assert result["summary"]["signoff_status"] == "PASS"

    md_text = md_path.read_text(encoding="utf-8")
    html_text = html_path.read_text(encoding="utf-8")
    svg_text = svg_path.read_text(encoding="utf-8")
    assert "stroke-dasharray" not in svg_text
    assert "stroke-dasharray" not in html_text
    assert 'd="M20 100 L380 100"' in svg_text
    assert 'd="M20 100 L380 100"' in html_text
    if lang == "zh":
        assert "Tie 值" in md_text
        assert "Tie 值" in html_text
        assert "绑值" not in md_text
        assert "绑值" not in html_text
    else:
        assert "Tie Value" in md_text
        assert "Tie Value" in html_text
