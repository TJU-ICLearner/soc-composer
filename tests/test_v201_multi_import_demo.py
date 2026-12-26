"""v2.0.1 tests: multi-file/filelist project.addIp, ping methods, and multi_ip_import_demo."""

from pathlib import Path
import shutil

import pytest

from rtl_studio.checker.drc import DrcChecker
from rtl_studio.generator.verilator import run_verilator_lint, verilator_version
from rtl_studio.server.rpc_server import _METHODS, _dispatch
from rtl_studio.server.yaml_spec import load_stitch_yaml


DEMO_DIR = Path(__file__).resolve().parents[1] / "examples" / "multi_ip_import_demo"


def _call(method, **params):
    response = _dispatch({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    assert response is not None
    assert "result" in response, f"RPC {method} failed: {response}"
    return response["result"]


def test_ping_exposes_supported_methods():
    info = _call("ping")
    assert info["ok"] is True
    assert info["methods"] == sorted(_METHODS.keys())
    for required in ("project.addIp", "project.clearLayout", "project.saveLayout"):
        assert required in info["methods"]


def test_multi_select_add_ip_imports_filelists_and_loose_rtl_into_empty_demo(tmp_path):
    demo = tmp_path / "multi_ip_import_demo"
    shutil.copytree(DEMO_DIR, demo)
    empty_spec = demo / "empty_soc.soc.yaml"

    selected = [
        str(demo / "ip_a_mac" / "filelist.f"),
        str(demo / "ip_b_sensor" / "filelist.f"),
        str(demo / "loose_rtl" / "pwm_core.v"),
        str(demo / "loose_rtl" / "pwm_top.sv"),
        str(demo / "loose_rtl" / "watchdog.v"),
    ]
    result = _call(
        "project.addIp",
        filePath=str(empty_spec),
        sourcePaths=selected,
        autoInstantiate=True,
    )
    state = result["state"]

    instances = {item["module"]: item for item in state["designHierarchy"]["instances"]}
    assert set(instances) == {"mac_top", "sensor_hub", "pwm_top", "watchdog"}
    assert [child["module"] for child in instances["mac_top"]["children"]] == ["mac_core"]
    assert "sensor_core" in [child["module"] for child in instances["sensor_hub"]["children"]]
    assert [child["module"] for child in instances["pwm_top"]["children"]] == ["pwm_core"]
    assert instances["watchdog"]["children"] == []

    # pwm_core is an internal submodule of pwm_top, not a top-level IP card or package.
    ip_tops = {entry["topModule"] for entry in state["ipTree"]}
    assert ip_tops == {"mac_top", "sensor_hub", "pwm_top", "watchdog"}
    assert all(entry["inCanvas"] for entry in state["ipTree"])

    # Generated YAML reloads cleanly without error.
    reloaded = load_stitch_yaml(empty_spec, text_override=result["yamlText"])
    assert set(inst.module_name for inst in reloaded.project.instances.values()) == {
        "mac_top", "sensor_hub", "pwm_top", "watchdog",
    }

    # Re-importing overlapping sources with autoInstantiate=True does not duplicate instances.
    second = _call(
        "project.addIp",
        filePath=str(empty_spec),
        text=result["yamlText"],
        sourcePaths=selected,
        autoInstantiate=True,
    )
    assert len(second["state"]["designHierarchy"]["instances"]) == 4


def test_single_source_path_backwards_compatible_and_loose_package_grouping(tmp_path):
    demo = tmp_path / "multi_ip_import_demo"
    shutil.copytree(DEMO_DIR, demo)
    empty_spec = demo / "empty_soc.soc.yaml"

    # Legacy single sourcePath without autoInstantiate keeps package in catalog only.
    catalog_only = _call(
        "project.addIp",
        filePath=str(empty_spec),
        sourcePath=str(demo / "ip_a_mac" / "filelist.f"),
    )
    assert catalog_only["state"]["stats"]["ips"] == 0
    assert any(ip["topModule"] == "mac_top" and not ip["inCanvas"] for ip in catalog_only["state"]["ipTree"])

    # Loose SV files sharing a standalone package file import cleanly together.
    rtl = tmp_path / "shared_loose"
    rtl.mkdir()
    pkg = rtl / "shared_pkg.sv"
    pkg.write_text("package shared_pkg; localparam int W = 8; endpackage\n", encoding="utf-8")
    mod_a = rtl / "alpha.sv"
    mod_a.write_text("module alpha import shared_pkg::*; (input logic [W-1:0] a, output logic [W-1:0] y); assign y = a; endmodule\n", encoding="utf-8")
    mod_b = rtl / "beta.sv"
    mod_b.write_text("module beta import shared_pkg::*; (input logic [W-1:0] b, output logic [W-1:0] z); assign z = b; endmodule\n", encoding="utf-8")

    grouped = _call(
        "project.addIp",
        filePath=str(empty_spec),
        sourcePaths=[str(mod_a), str(pkg), str(mod_b)],
        autoInstantiate=True,
    )
    modules = {item["module"] for item in grouped["state"]["designHierarchy"]["instances"]}
    assert modules == {"alpha", "beta"}


def test_reference_multi_ip_demo_passes_drc_drilldown_and_verilator():
    spec_path = DEMO_DIR / "multi_ip_top.soc.yaml"
    wrapper_path = DEMO_DIR / "multi_ip_top.sv"
    loaded = load_stitch_yaml(spec_path)
    drc = DrcChecker.run(loaded.project)

    assert drc.error_count == 0, [f.description for f in drc.findings]
    assert drc.warning_count == 0, [f.description for f in drc.findings]
    assert set(loaded.project.instances) == {"u_mac", "u_sensor", "u_pwm", "u_wdt"}
    assert wrapper_path.read_text(encoding="utf-8") == loaded.wrapper_code

    # Verify drill-down on every hierarchical IP in the reference demo.
    for instance_name, expected_child in (("u_mac", "u_core"), ("u_sensor", "u_core"), ("u_pwm", "u_pwm_core")):
        inspected = _call("project.inspectHierarchy", filePath=str(spec_path), instancePath=[instance_name])
        assert inspected["mode"] == "readonly_rtl"
        child_ids = {node["id"] for node in inspected["state"]["nodes"] if node["kind"] == "ip"}
        assert expected_child in child_ids

    version = verilator_version()
    if not version:
        pytest.skip("Verilator is unavailable")
    lint = run_verilator_lint(loaded.project, loaded.wrapper_code, language="sv")
    assert lint.available is True
    assert lint.exit_code == 0, lint.stderr
    assert lint.passed is True, lint.stderr
