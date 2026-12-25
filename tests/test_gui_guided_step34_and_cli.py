"""Verify guided DRC actions, wrapper preview, and the Wave 4A CLI commands."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from rtl_studio.checker.drc import DrcChecker, DrcSeverity
from rtl_studio.core.project import Project
from rtl_studio.generator.verilator import VerilatorResult
from rtl_studio.generator.wrapper_gen import WrapperGenerator
from rtl_studio.gui.guided.step3_drc_fix import Step3DrcFixPage
from rtl_studio.gui.guided.step4_generate_verify import Step4GenerateVerifyPage
from rtl_studio.gui.i18n import get_language, set_language
from rtl_studio.gui.theme import LIGHT_PALETTE


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "acceptance_example"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def project():
    return Project.load(EXAMPLE / "acceptance_example.rtlis")


@pytest.fixture
def english_ui():
    previous = get_language()
    set_language("en")
    yield
    set_language(previous)


def _select_finding(page, instance, port):
    table = page.drc_panel.table
    row = next(
        row for row in range(table.rowCount())
        if table.item(row, 2).text() == instance and table.item(row, 3).text() == port
    )
    table.selectRow(row)
    return row


def test_step3_selects_and_fixes_floating_output(app, project, english_ui):
    page = Step3DrcFixPage()
    report = DrcChecker.run(project)
    page.refresh(project, report)
    assert page.errors_label.text() == "Errors: 0"
    assert page.warnings_label.text() == "Warnings: 3"
    assert page.waived_label.text() == "Waived: 0"
    assert page.drc_panel.table.columnCount() == 8
    assert page.drc_panel.table.rowCount() == 3
    assert {finding.rule_id for finding in report.findings} == {"FLOATING_OUTPUT"}
    assert not page.output_to_top_button.isEnabled()

    row = _select_finding(page, "u_fifo", "dout")
    export = QSignalSpy(page.quick_output_to_top_requested)
    locate = QSignalSpy(page.locate_in_step2_requested)
    waive = QSignalSpy(page.waive_finding_requested)
    source = QSignalSpy(page.view_source_requested)
    assert page.output_to_top_button.text() == "Export to Wrapper Output"
    assert page.output_to_top_button.isEnabled()
    assert not page.tie_off_button.isEnabled()
    page.output_to_top_button.click()
    page.waive_button.click()
    page.locate_button.click()
    page.view_source_button.click()
    page.drc_panel.table.cellClicked.emit(row, 0)
    assert export.at(0) == ["u_fifo.dout"]
    assert waive.at(0) == [next(finding for finding in report.findings if finding.endpoint == "u_fifo.dout")]
    assert [locate.at(0), locate.at(1)] == [["u_fifo.dout"], ["u_fifo.dout"]]
    assert Path(source.at(0)[0]).name == "fifo.sv"
    assert source.at(0)[1] > 0

    # Rebuilding the rows preserves quick fixes for a finding that stays selected.
    page.drc_panel.filter_buttons[DrcSeverity.INFO].click()
    assert page.output_to_top_button.isEnabled()
    page.refresh(project, DrcChecker.run(project))
    assert page.output_to_top_button.isEnabled()
    page.drc_panel.filter_buttons[DrcSeverity.WARNING].click()
    assert not page.output_to_top_button.isEnabled()

    for button, signal in (
        (page.run_button, page.run_drc_requested),
        (page.manage_waivers_button, page.manage_waivers_requested),
        (page.next_button, page.next_step_requested),
    ):
        requested = QSignalSpy(signal)
        button.click()
        assert requested.count() == 1


@pytest.mark.parametrize(("port", "literal"), [("wr_en", "1'b0"), ("din", "32'b0")])
def test_step3_unconnected_input_quick_fixes(app, project, english_ui, port, literal):
    endpoint = f"u_fifo.{port}"
    project.connection_engine.clear_tie_off(endpoint)
    page = Step3DrcFixPage()
    page.refresh(project, DrcChecker.run(project))
    _select_finding(page, "u_fifo", port)
    assert page.errors_label.text() == "Errors: 1"
    assert page.tie_off_button.text() == "Tie-off 0"
    assert page.input_from_top_button.text() == "Pull to Wrapper Input"
    assert page.tie_off_button.isEnabled()
    assert page.input_from_top_button.isEnabled()
    assert not page.output_to_top_button.isEnabled()

    tie_off = QSignalSpy(page.quick_tie_off_requested)
    pull_up = QSignalSpy(page.quick_input_from_top_requested)
    page.tie_off_button.click()
    page.input_from_top_button.click()
    assert tie_off.at(0) == [endpoint, literal]
    assert pull_up.at(0) == [endpoint]


def test_step4_settings_preview_actions_and_status(app, project, english_ui, tmp_path):
    page = Step4GenerateVerifyPage()
    report = DrcChecker.run(project)
    page.refresh(project, report)
    preview = page.wrapper_preview
    assert page.top_module_edit.text() == "acceptance_top"
    assert page.ansi_check.isChecked()
    assert page.output_combo.currentData() == "verilog"
    assert "input wire [31:0] pwdata" in " ".join(preview.editor.toPlainText().split())
    assert "3 warning(s)" in page.drc_summary.text()

    page.top_module_edit.setText("custom_top")
    page.output_combo.setCurrentIndex(1)
    assert project.settings.top_module_name == "custom_top"
    assert project.settings.wrapper_language == preview.language == "sv"
    assert "module custom_top (" in preview.editor.toPlainText()
    assert "input logic [31:0] pwdata" in " ".join(preview.editor.toPlainText().split())
    page.ansi_check.click()
    assert not project.settings.ansi_style
    assert "); input logic " in " ".join(preview.editor.toPlainText().split())
    page.refresh(project, report)
    assert page.top_module_edit.text() == "custom_top"
    assert page.output_combo.currentData() == "sv"
    assert not page.ansi_check.isChecked()

    project.connection_engine.clear_tie_off("u_fifo.wr_en")
    page.refresh(project, DrcChecker.run(project))
    assert not page.save_output_button.isEnabled()
    assert not page.save_as_button.isEnabled()
    force = QSignalSpy(page.force_toggled)
    page.force_check.click()
    assert preview.force_check.isChecked()
    assert force.at(0) == [True]
    assert page.save_output_button.isEnabled()
    assert page.save_as_button.isEnabled()

    save = QSignalSpy(page.save_requested)
    page.save_output_button.click()
    page.save_as_button.click()
    assert [save.at(0), save.at(1)] == [[False], [True]]
    for button, signal in (
        (page.verilator_button, page.verilator_requested),
        (page.export_table_button, page.export_table_requested),
        (page.export_schematic_button, page.export_schematic_requested),
    ):
        requested = QSignalSpy(signal)
        button.click()
        assert requested.count() == 1

    saved = tmp_path / "saved.sv"
    saved.write_text("module old_wrapper (); endmodule\n", encoding="utf-8")
    page.set_saved_path(saved)
    preview.diff_button.click()
    assert preview.editor.toPlainText().startswith("--- saved.sv\n+++ saved.sv (preview)")
    preview.copy_button.click()
    assert app.clipboard().text() == preview.preview_text

    result = VerilatorResult(True, True, 0, message="Verilator lint passed")
    page.set_verilator_result(result)
    assert page.verilator_status.text() == "Verilator: PASSED"
    assert page.verilator_status.toolTip() == result.message
    page.ansi_check.click()
    assert page.verilator_status.text() == "Verilator: not run"


def test_guided_pages_retranslate_and_apply_theme(app, project, english_ui):
    drc = Step3DrcFixPage()
    generate = Step4GenerateVerifyPage()
    report = DrcChecker.run(project)
    for page in (drc, generate):
        page.refresh(project, report)
        page.apply_theme(LIGHT_PALETTE)
    _select_finding(drc, "u_fifo", "dout")

    set_language("zh")
    drc.retranslate_ui()
    generate.retranslate_ui()
    assert drc.warnings_label.text() == "警告：3"
    assert LIGHT_PALETTE.status_warning in drc.warnings_label.styleSheet()
    assert drc.output_to_top_button.text() == "导出为 Wrapper 输出"
    assert drc.output_to_top_button.isEnabled()
    assert generate.output_card.title() == "Wrapper 输出与导出"
    assert generate.top_module_edit.text() == "acceptance_top"
    assert LIGHT_PALETTE.status_warning in generate.drc_summary.styleSheet()


@pytest.fixture
def dma_filelist(tmp_path):
    sources = {
        "dma_top.sv": (
            '`include "dma_width.svh"\n'
            "module dma_top(input logic [`DMA_WIDTH-1:0] data); dma_ctrl u_ctrl(); endmodule\n"
        ),
        "dma_ctrl.sv": "module dma_ctrl; dma_fifo u_fifo(); endmodule\n",
        "dma_fifo.sv": "module dma_fifo; endmodule\n",
    }
    for name, rtl in sources.items():
        (tmp_path / name).write_text(rtl, encoding="utf-8")
    include = tmp_path / "include"
    include.mkdir()
    (include / "dma_width.svh").write_text("`define DMA_WIDTH `DATA_W\n", encoding="utf-8")
    path = tmp_path / "dma.f"
    path.write_text("+incdir+include +define+DATA_W=64\n" + "\n".join(sources) + "\n", encoding="utf-8")
    return path


def _cli(*args, expected_code=0):
    entry_point = Path(sys.executable).with_name("rtl-studio")
    result = subprocess.run([entry_point, *map(str, args)], capture_output=True, text=True, timeout=120)
    assert result.returncode == expected_code, result.stdout + result.stderr
    return result


def test_cli_import_ip_creates_a_project_and_instantiates_only_its_top(dma_filelist, tmp_path):
    path = tmp_path / "p.rtlis"
    imported = _cli("import-ip", dma_filelist, "--project", path, "--instantiate", "--save", "--json")
    assert json.loads(imported.stdout) == {
        "name": "dma", "top_module": "dma_top", "candidate_tops": ["dma_top"],
        "internal_modules": ["dma_ctrl", "dma_fifo"], "file_count": 3,
    }
    project = Project.load(path)
    assert project.ip_packages["dma"].top_module == "dma_top"
    assert [instance.module_name for instance in project.instances.values()] == ["dma_top"]
    assert project.get_endpoint("u_dma_top.data").width == 64
    assert json.loads(_cli("hierarchy", path, "--json").stdout)["max_depth"] == 3

    before = path.read_bytes()
    preview = _cli("import-ip", dma_filelist, "--project", path, "--name", "dma_clone", "--top", "dma_top")
    assert "dma_clone — top module dma_top (3 RTL file(s))" in preview.stdout
    assert path.read_bytes() == before
    assert "--save requires --project" in _cli("import-ip", dma_filelist, "--save", expected_code=2).stderr


def test_cli_hierarchy_reports_the_filelist_tree_and_json(dma_filelist):
    tree = _cli("hierarchy", dma_filelist)
    assert tree.stdout.splitlines() == [
        "dma_top (1 port)", "└── u_ctrl: dma_ctrl [0 ports]", "    └── u_fifo: dma_fifo [0 ports]",
    ]
    report = json.loads(_cli("hierarchy", dma_filelist, "--json").stdout)
    assert report["top_candidates"] == ["dma_top"]
    assert report["max_depth"] == 3
    assert report["roots"][0]["children"][0]["children"][0]["module_name"] == "dma_fifo"
    assert not report["diagnostics"]
    rtl = dma_filelist.with_name("dma_fifo.sv")
    assert _cli("hierarchy", rtl, "--top", "dma_fifo").stdout.strip() == "dma_fifo (0 ports)"
    assert _cli("hierarchy", dma_filelist.parent, "--top", "dma_fifo").stdout.strip() == "dma_fifo (0 ports)"


@pytest.mark.parametrize("filelist", [False, True])
def test_cli_import_top_round_trip_passes_drc_and_real_verilator(project, tmp_path, filelist):
    wrapper = WrapperGenerator.save(project, tmp_path / "acceptance_top.v")
    path = tmp_path / "rebuilt.rtlis"
    sources = project.ordered_rtl_files()
    if filelist:
        filelist_path = tmp_path / "example.f"
        filelist_path.write_text("\n".join(sources) + "\n", encoding="utf-8")
        sources = [filelist_path]
    imported = _cli("import-top", *sources, wrapper, "--top", "acceptance_top", "-o", path, "--json")
    report = json.loads(imported.stdout)
    assert report["top_module"] == "acceptance_top"
    assert report["imported_instances"] == len(project.instances)
    assert report["imported_connections"] == len(project.connections)
    assert report["unmapped_expressions"] == []
    assert report["warnings"] == []

    drc = _cli("drc", path)
    assert "DRC PASSED: 0 error(s), 3 warning(s)" in drc.stdout
    assert drc.stdout.count("FLOATING_OUTPUT") == 3
    lint = _cli("lint", path)
    assert "Verilator lint passed" in lint.stdout
