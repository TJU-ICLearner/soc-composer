"""Exercise the v2 guided workflow through its MainWindow controls."""

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog

from rtl_studio.core.project import Project
from rtl_studio.generator.wrapper_gen import WrapperGenerator
from rtl_studio.gui import i18n, theme
from rtl_studio.gui.dialogs.instance_dialog import InstanceDialog
from rtl_studio.gui.guided.step1_ip_hierarchy import Step1IpHierarchyPage
from rtl_studio.gui.guided.step2_ip_connect import Step2IpConnectPage
from rtl_studio.gui.guided.welcome_view import WelcomeView
from rtl_studio.gui.main_window import MainWindow


ACCEPTANCE = Path(__file__).resolve().parents[1] / "examples" / "acceptance_example" / "acceptance_example.rtlis"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, monkeypatch):
    win = MainWindow(theme_mode="dark")
    monkeypatch.setattr(win, "_error", lambda title, error: pytest.fail(f"{title}: {error}"))
    win.show()
    win.activateWindow()
    app.processEvents()
    yield win
    win.project.dirty = False
    win.close()
    win.deleteLater()
    app.processEvents()


def test_welcome_and_expert_mode_round_trip(window):
    win = window
    assert win.workspace_mode == "guided"
    assert win.mode_button.text() == "Mode: Guided"
    assert win.workspace_stack.currentWidget() is win.guided_container
    assert win.guided_stack.currentWidget() is win.welcome_view
    assert isinstance(win.welcome_view, WelcomeView)
    assert not win.stepper_bar.isVisible()
    assert all(not widget.isVisible() for widget in (win.click_connect_button, win.schematic_button, win.toolbar))

    win.set_workspace_mode("expert")
    assert win.workspace_stack.currentWidget() is win.expert_container
    assert win.mode_button.text() == "Mode: Expert"
    assert all(panel.isVisible() for panel in win.signal_panels.values())
    assert all(widget.isVisible() for widget in (win.click_connect_button, win.schematic_button, win.toolbar))
    assert win.bottom_tabs.count() == 5

    QTest.keySequence(win, QKeySequence("Ctrl+Shift+M"))
    assert win.workspace_mode == "guided"
    assert win.guided_stack.currentWidget() is win.welcome_view
    win.mode_button.click()
    assert win.workspace_mode == "expert"
    win.mode_button.click()
    assert win.workspace_mode == "guided"

    assert win.open_project(ACCEPTANCE, show_errors=False)
    assert win.guided_stack.currentIndex() == 2
    guided_state = win.capture_gui_state()
    win.set_workspace_mode("expert")
    win.restore_gui_state(guided_state)
    assert win.toolbar.isVisible()
    win.set_workspace_mode("guided")
    win.new_project()
    assert win.guided_stack.currentWidget() is win.welcome_view
    assert not win.stepper_bar.isVisible()


def test_import_filelist_and_instantiate_only_the_ip_boundary(window, tmp_path, monkeypatch):
    win = window
    sources = {
        "dma_top.sv": """module dma_top(input logic [`DATA_W-1:0] data_i, output logic [`DATA_W-1:0] data_o);
            wire [`DATA_W-1:0] staged;
            dma_ctrl u_ctrl(.data_i(data_i), .data_o(staged));
            dma_fifo u_fifo(.data_i(staged), .data_o(data_o));
            endmodule""",
        "dma_ctrl.sv": """module dma_ctrl(input logic [`DATA_W-1:0] data_i, output logic [`DATA_W-1:0] data_o);
            assign data_o = data_i;
            endmodule""",
        "dma_fifo.sv": """module dma_fifo(input logic [`DATA_W-1:0] data_i, output logic [`DATA_W-1:0] data_o);
            assign data_o = data_i;
            endmodule""",
    }
    for name, code in sources.items():
        (tmp_path / name).write_text(code + "\n", encoding="utf-8")
    filelist = tmp_path / "dma.f"
    filelist.write_text("\n".join(["+define+DATA_W=64", *sources, ""]), encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(filelist), "IP Filelists (*.f)"))
    win.welcome_view.import_ip_button.click()

    page = win.guided_stack.currentWidget()
    assert isinstance(page, Step1IpHierarchyPage)
    assert win.stepper_bar.isVisible()
    assert [button.isChecked() for button in win.stepper_buttons] == [True, False, False, False]
    assert win.project.ip_packages["dma"].top_module == "dma_top"
    assert win.project.settings.defines == ["DATA_W=64"]
    assert page.catalog_tree.topLevelItem(0).text(0) == "dma"
    assert page.hierarchy_tree.topLevelItemCount() == 1
    root = page.hierarchy_tree.topLevelItem(0)
    assert root.text(1) == "dma_top"
    assert {root.child(index).text(1) for index in range(root.childCount())} == {"dma_ctrl", "dma_fifo"}
    assert all(root.child(index).childCount() == 0 for index in range(root.childCount()))

    def accept_ip_instance(dialog):
        assert isinstance(dialog, InstanceDialog)
        assert [dialog.module_combo.itemText(i) for i in range(dialog.module_combo.count())] == ["dma_top"]
        assert dialog.selected_module() == "dma_top"
        assert dialog.instance_name() == "u_dma_top"
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(win, "_show_dialog", accept_ip_instance)
    page.hierarchy_tree.setCurrentItem(root.child(0))
    page.add_to_wrapper_button.click()
    assert list(win.project.instances) == ["u_dma_top"]
    assert [port.width for port in win.project.instances["u_dma_top"].resolved_ports] == [64, 64]
    assert page.instances_tree.topLevelItemCount() == 1
    assert page.instances_tree.topLevelItem(0).text(0) == "u_dma_top : dma_top"
    page.next_button.click()
    assert win.guided_stack.currentWidget() is win.step2_page


def test_import_rtl_files_from_welcome_creates_an_ip(window, tmp_path, monkeypatch):
    top = tmp_path / "bridge.sv"
    child = tmp_path / "bridge_leaf.sv"
    top.write_text("module bridge; bridge_leaf u_leaf(); endmodule\n", encoding="utf-8")
    child.write_text("module bridge_leaf; endmodule\n", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *args: ([str(top), str(child)], ""))
    window.welcome_view.import_rtl_button.click()
    assert window.guided_stack.currentWidget() is window.step1_page
    assert window.project.ip_packages["bridge"].internal_modules == ["bridge_leaf"]
    assert window.step1_page.wrapper_modules() == {"bridge"}


def test_acceptance_ports_quick_fix_undo_and_real_verilator(window, app, tmp_path, monkeypatch):
    win = window
    assert win.open_project(ACCEPTANCE, show_errors=False)
    app.processEvents()
    page = win.guided_stack.currentWidget()
    assert isinstance(page, Step2IpConnectPage)
    preview = page.schematic_widget
    assert preview.isVisible() and preview.graph.bundle_mode
    assert len(preview.canvas.wire_items) == 23
    assert page.port_tree.isVisible() and page.port_tree.columnCount() == 4
    assert page.splitter.sizes()[1] / sum(page.splitter.sizes()) == pytest.approx(0.70, abs=0.07)
    assert not page.drawer.isVisible()
    page.ip_combo.setCurrentIndex(page.ip_combo.findData("u_fifo"))
    dout = page._items["u_fifo.dout"]
    page.port_tree.scrollToItem(dout)
    QTest.mouseClick(
        page.port_tree.viewport(), Qt.MouseButton.LeftButton, pos=page.port_tree.visualItemRect(dout).center(),
    )
    assert page.drawer.isVisible()
    assert preview.canvas.selected_endpoint == page.connection_detail.endpoint_label.text() == "u_fifo.dout"

    page.next_button.click()
    drc = win.step3_page
    assert win.guided_stack.currentWidget() is drc
    assert win.drc_report.error_count == 0
    assert drc.warnings_label.text() == "Warnings: 3"
    assert any(f.rule_id == "FLOATING_OUTPUT" and f.endpoint == "u_fifo.dout" for f in win.drc_report.findings)
    table = drc.drc_panel.table
    table.selectRow(next(
        row for row in range(table.rowCount())
        if table.item(row, 2).text() == "u_fifo" and table.item(row, 3).text() == "dout"
    ))
    assert drc.output_to_top_button.text() == "Export to Wrapper Output"
    assert drc.output_to_top_button.isEnabled()
    drc.output_to_top_button.click()
    assert drc.warnings_label.text() == "Warnings: 2"
    assert not any(f.endpoint == "u_fifo.dout" for f in win.drc_report.findings)
    connection, = [c for c in win.project.connections.values() if c.source == "u_fifo.dout"]
    assert win.project.get_endpoint(connection.destination).width == 32

    win.undo_action.trigger()
    assert drc.warnings_label.text() == "Warnings: 3"
    assert win.project.get_endpoint(connection.destination) is None
    assert win.project.undo_label is None
    win.redo_action.trigger()
    assert drc.warnings_label.text() == "Warnings: 2"
    assert win.project.get_endpoint(connection.destination) is not None

    drc.next_button.click()
    generate = win.step4_page
    assert win.guided_stack.currentWidget() is generate
    assert generate.wrapper_preview.preview_text == win.wrapper_preview.preview_text
    generate.verilator_button.click()
    result = generate.wrapper_preview._verilator_result
    assert result is win.wrapper_preview._verilator_result
    assert result.available and result.passed and result.exit_code == 0, result.stderr
    assert result.version.startswith("Verilator ") and "--lint-only" in result.command
    assert generate.verilator_status.text() == win.wrapper_preview.verilator_status.text() == "Verilator: PASSED"

    wrapper = tmp_path / "acceptance_top.v"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(wrapper), "RTL Wrapper (*.v)"))
    generate.save_as_button.click()
    assert wrapper.read_text(encoding="utf-8") == generate.wrapper_preview.preview_text

    for extension in ("svg", "png"):
        path = tmp_path / f"interconnect.{extension}"
        monkeypatch.setattr(
            QFileDialog, "getSaveFileName", lambda *args: (str(path), f"{extension.upper()} (*.{extension})"),
        )
        generate.export_schematic_button.click()
        assert path.stat().st_size > 0

    generate.top_module_edit.setText("test_wrapper")
    generate.output_combo.setCurrentIndex(1)
    generate.ansi_check.setChecked(False)
    generate.force_check.setChecked(True)
    assert win.wrapper_preview.top_module_edit.text() == "test_wrapper"
    assert win.wrapper_preview.language == "sv"
    assert win.wrapper_preview.force_check.isChecked()
    assert win.project.settings.ansi_style is False
    assert generate.wrapper_preview.preview_text == win.wrapper_preview.preview_text
    assert generate.verilator_status.text() == win.wrapper_preview.verilator_status.text() == "Verilator: not run"


def test_reverse_import_generated_acceptance_wrapper(window, tmp_path):
    win = window
    original = Project.load(ACCEPTANCE)
    wrapper = WrapperGenerator.save(original, tmp_path / "acceptance_top.v")
    report = win.reverse_import_from_sources([*original.ordered_rtl_files(), wrapper], "acceptance_top")

    assert win.guided_stack.currentWidget() is win.step2_page
    project = win.project
    assert len(project.top_ports) == report.imported_top_ports == 23
    assert len(project.instances) == report.imported_instances == 7
    assert len(project.connections) == report.imported_connections == 35
    assert len(project.tie_offs) == report.imported_tie_offs == 3
    assert project.tie_offs == original.tie_offs
    assert "acceptance_top" not in project.modules
    assert str(wrapper) not in project.ordered_rtl_files()
    assert "35 connections" in project.logs[-1][2]
    assert len(win.step2_page.schematic_widget.canvas.wire_items) == 23
    assert not report.unmapped_expressions


def test_live_language_and_theme_reach_every_guided_page(window):
    win = window
    assert win.open_project(ACCEPTANCE, show_errors=False)
    labels = (
        win.welcome_view.open_example_button,
        win.step1_page.catalog_title,
        win.step2_page.inspector_toggle,
        win.step3_page.locate_button,
        win.step4_page.ansi_check,
    )
    english = [label.text() for label in labels]
    for language, mode in (("zh", "light"), ("en", "dark")):
        win.toggle_language()
        win.toggle_theme()
        assert i18n.get_language() == language
        assert [label.text() for label in labels] == [
            i18n.tr(label, lang=language) for label in english
        ]
        assert win.mode_button.text() == ("模式: 引导" if language == "zh" else "Mode: Guided")
        assert win.stepper_buttons[0].text() == f"1. {i18n.tr('IP & Hierarchy')}"
        palette = theme.get_palette(mode)
        assert palette.bg_window in win.welcome_view.styleSheet()
        assert win.step1_page._palette is palette
        assert win.step2_page.schematic_widget.canvas._palette is palette
        assert win.step3_page._palette is palette
        assert palette.bg_input in win.step4_page.wrapper_preview.editor.styleSheet()
        for index in range(5):
            win.set_guided_step(index)
            assert win.guided_stack.currentIndex() == index
