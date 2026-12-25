from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from rtl_studio.core.project import Project
from rtl_studio.gui import i18n, theme
from rtl_studio.gui.guided import i18n_guided
from rtl_studio.gui.guided.step1_ip_hierarchy import Step1IpHierarchyPage
from rtl_studio.gui.guided.welcome_view import WelcomeView


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def dma_project(tmp_path):
    sources = {
        "dma_top.sv": (
            "module dma_top #(parameter WIDTH = 8)(input logic clk);"
            " dma_ctrl u_ctrl(.clk(clk)); dma_fifo #(.WIDTH(WIDTH)) u_fifo(.clk(clk)); endmodule"
        ),
        "dma_ctrl.sv": "module dma_ctrl(input logic clk); endmodule",
        "dma_fifo.sv": "module dma_fifo #(parameter WIDTH = 16)(input logic clk); endmodule",
    }
    for name, source in sources.items():
        (tmp_path / name).write_text(source, encoding="utf-8")
    filelist = tmp_path / "filelist.f"
    filelist.write_text("\n".join(sources) + "\n", encoding="utf-8")
    project = Project()
    ip = project.import_ip(filelist, ip_name="dma")
    return project, ip


def test_welcome_actions_and_live_language(app):
    welcome = WelcomeView()
    actions = (
        (welcome.import_ip_button, welcome.import_ip_filelist_requested, "Import IP Filelist (.f)..."),
        (welcome.reverse_import_button, welcome.reverse_import_requested, "Reverse-Import Existing Wrapper"),
        (welcome.open_project_button, welcome.open_project_requested, "Open Project (.rtlis / .ldrit)"),
        (welcome.open_example_button, welcome.open_example_requested, "Load Acceptance Example"),
    )
    assert welcome.title_label.text() == "RTL Integration Studio"
    for button, signal, label in actions:
        spy = QSignalSpy(signal)
        assert button.text() == label
        button.click()
        assert spy.count() == 1

    i18n.set_language("zh")
    assert i18n_guided.get_language() == "zh"
    welcome.retranslate_ui()
    for button, _, label in actions:
        assert button.text() == i18n.tr(label)
        assert button.text() != label
    assert all(term in welcome.subtitle_label.text() for term in ("filelist.f", "RTL", "Hierarchy", "Bus", "Schematic", "Wrapper"))
    i18n_guided.set_language("en")
    assert i18n.get_language() == "en"
    welcome.retranslate_ui()
    assert [button.text() for button, _, _ in actions] == [label for _, _, label in actions]
    welcome.apply_theme(theme.LIGHT_PALETTE)
    assert theme.LIGHT_PALETTE.bg_panel in welcome.styleSheet()


def test_real_filelist_hierarchy_and_wrapper_actions(app, dma_project):
    project, ip = dma_project
    assert ip.top_module == "dma_top"
    page = Step1IpHierarchyPage()
    page.refresh(project)

    package = page.catalog_tree.topLevelItem(0)
    assert [package.text(col) for col in range(3)] == ["dma", "dma_top", "3 / 2"]
    assert page.top_module_combo.currentText() == "dma_top"
    assert page.hierarchy_summary_label.text() == "1 top(s) · 3 node(s) · depth 2"
    root = page.hierarchy_tree.topLevelItem(0)
    page.hierarchy_tree.expandItem(root)
    assert root.isExpanded()
    assert root.text(1) == "dma_top"
    assert {root.child(i).text(1) for i in range(root.childCount())} == {"dma_ctrl", "dma_fifo"}
    assert root.text(2) == "WIDTH=8"
    assert root.text(3) == "1"
    assert page.instances_tree.topLevelItemCount() == 0

    add = QSignalSpy(page.instantiate_module_requested)
    page.hierarchy_tree.setCurrentItem(root.child(0))
    page.add_to_wrapper_button.click()
    assert add.at(0) == ["dma_top"]
    assert not project.instances

    reverse = QSignalSpy(page.reverse_import_top_requested)
    page.hierarchy_tree.setCurrentItem(root)
    page.reverse_import_top_button.click()
    assert reverse.at(0) == ["dma_top"]

    project.add_instance("dma_top", "u_dma", {"WIDTH": "32"})
    page.refresh(project)
    assert page.instances_title.text() == "WRAPPER IP INSTANCES (1)"
    instance = page.instances_tree.topLevelItem(0)
    assert instance.text(0) == "u_dma : dma_top"
    assert instance.text(1) == "1 override(s)"
    assert instance.toolTip(1) == "WIDTH=32"
    assert page.hierarchy_tree.currentItem().text(1) == "dma_top"

    assert not page.edit_instance_button.isEnabled()
    page.instances_tree.setCurrentItem(instance)
    for button, signal, args in (
        (page.edit_instance_button, page.edit_instance_requested, ["u_dma"]),
        (page.remove_instance_button, page.remove_instance_requested, ["u_dma"]),
        (page.remove_ip_button, page.remove_ip_requested, ["dma"]),
        (page.next_button, page.next_step_requested, []),
        (page.import_filelist_button, page.import_ip_filelist_requested, []),
        (page.import_folder_button, page.import_ip_folder_requested, []),
        (page.import_rtl_button, page.import_rtl_files_requested, []),
    ):
        spy = QSignalSpy(signal)
        button.click()
        assert spy.count() == 1
        assert spy.at(0) == args

    i18n_guided.set_language("zh")
    page.retranslate_ui()
    assert page.catalog_title.text() == "IP 库"
    assert {"IP", "Instance", "Wrapper"} <= set(page.instances_title.text().split("（")[0].split())
    assert page.import_filelist_button.text() == "+ 导入 filelist.f..."
    assert page.hierarchy_tree.headerItem().text(0) == "Hierarchy"
    assert "Top Module" in page.hierarchy_summary_label.text()
    assert page.instances_tree.currentItem().text(1) == "1 项参数覆写"
    i18n.set_language("en")
    page.retranslate_ui()
    assert page.hierarchy_tree.headerItem().text(3) == "Ports"
    assert page.instances_title.text() == "WRAPPER IP INSTANCES (1)"


def test_scope_top_changes_and_blackbox(app, dma_project, tmp_path):
    project, _ = dma_project
    extra = tmp_path / "extra.sv"
    extra.write_text("module a_top; unknown u_unknown(); endmodule module b_top; endmodule", encoding="utf-8")
    ip = project.import_ip([extra], ip_name="extra")
    page = Step1IpHierarchyPage()
    page.refresh(project)
    assert page.hierarchy_tree.topLevelItemCount() == 1
    page.scope_combo.setCurrentIndex(1)
    assert {page.hierarchy_tree.topLevelItem(i).text(1) for i in range(3)} == {"dma_top", "a_top", "b_top"}
    page.catalog_tree.setCurrentItem(page.catalog_tree.topLevelItem(1))
    page.scope_combo.setCurrentIndex(0)
    root = page.hierarchy_tree.topLevelItem(0)
    assert root.text(1) == "a_top"
    blackbox = root.child(0)
    assert blackbox.text(1) == "unknown [blackbox]"
    page.apply_theme(theme.LIGHT_PALETTE)
    assert blackbox.foreground(1).color() == QColor(theme.LIGHT_PALETTE.status_warning)
    page.hierarchy_tree.setCurrentItem(blackbox)
    assert not page.reverse_import_top_button.isEnabled()

    change = QSignalSpy(page.ip_top_changed)
    page.top_module_combo.setCurrentText("b_top")
    assert change.count() == 1
    assert change.at(0) == [ip.ip_name, "b_top"]
    project.set_ip_top_module(*change.at(0))
    page.refresh(project)
    assert page.hierarchy_tree.topLevelItem(0).text(1) == "b_top"
    assert change.count() == 1
    add = QSignalSpy(page.instantiate_module_requested)
    page.add_to_wrapper_button.click()
    assert add.at(0) == ["b_top"]


def test_legacy_acceptance_project(app):
    example = Path(__file__).resolve().parents[1] / "examples/acceptance_example/acceptance_example.rtlis"
    project = Project.load(example)
    assert not project.ip_packages
    page = Step1IpHierarchyPage()
    page.refresh(project)
    group = page.catalog_tree.topLevelItem(0)
    assert group.text(0) == "Loaded Modules (Legacy / Direct RTL)"
    assert group.childCount() == 6
    assert {group.child(i).text(0) for i in range(6)} == set(project.modules)
    assert page.instances_tree.topLevelItemCount() == 7
    assert page.instances_title.text() == "WRAPPER IP INSTANCES (7)"
    assert page.hierarchy_tree.topLevelItemCount() == 6

    module = group.child(0)
    page.catalog_tree.setCurrentItem(module)
    assert not page.remove_ip_button.isEnabled()
    spy = QSignalSpy(page.instantiate_module_requested)
    page.add_to_wrapper_button.click()
    assert spy.at(0) == [module.text(0)]


@pytest.mark.parametrize(("view_class", "suffixes"), [
    (WelcomeView, (".f", ".sv", ".v", ".rtlis")),
    (Step1IpHierarchyPage, (".f", ".sv", ".v")),
])
def test_drop_filters_local_supported_files(app, tmp_path, view_class, suffixes):
    view = view_class()
    drop = QSignalSpy(view.files_dropped)
    paths = [str(tmp_path / f"source{suffix}") for suffix in suffixes]
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(path) for path in paths] + [
        QUrl.fromLocalFile(paths[0]), QUrl.fromLocalFile(str(tmp_path / "ignore.txt")), QUrl("https://example.com/source.sv"),
    ])
    action = Qt.DropAction.CopyAction
    button = Qt.MouseButton.LeftButton
    modifiers = Qt.KeyboardModifier.NoModifier
    enter = QDragEnterEvent(QPointF(10, 10), action, mime, button, modifiers)
    move = QDragMoveEvent(QPointF(30, 30), action, mime, button, modifiers)
    event = QDropEvent(QPointF(30, 30), action, mime, button, modifiers)
    QApplication.sendEvent(view, enter)
    QApplication.sendEvent(view, move)
    QApplication.sendEvent(view, event)
    assert enter.isAccepted() and move.isAccepted() and event.isAccepted()
    assert drop.at(0) == [paths]

    mime.setUrls([QUrl.fromLocalFile(str(tmp_path / "ignore.txt"))])
    unsupported = QDragEnterEvent(QPointF(10, 10), action, mime, button, modifiers)
    QApplication.sendEvent(view, unsupported)
    assert not unsupported.isAccepted()
    assert drop.count() == 1
