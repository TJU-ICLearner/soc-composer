from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QItemSelectionModel, QPoint, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLineEdit, QMessageBox

from rtl_studio.core.models import InstanceDefinition, InstanceStatus, ModuleDefinition, ParameterInfo, PortInfo
from rtl_studio.core.project import Project
from rtl_studio.gui import theme
from rtl_studio.gui.dialogs.instance_dialog import InstanceDialog
from rtl_studio.gui.dialogs.settings_dialog import ProjectSettingsDialog
from rtl_studio.gui.widgets import project_explorer
from rtl_studio.gui.widgets.project_explorer import ProjectExplorerWidget


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    theme.apply_theme(application)
    yield application
    theme.apply_theme(application)


@pytest.fixture
def project(tmp_path):
    alpha = tmp_path / "alpha.sv"
    beta = tmp_path / "beta.v"
    alpha.write_text("module alpha; endmodule")
    beta.write_text("module beta; endmodule")
    project = Project()
    project.settings.rtl_files = [str(beta), str(alpha)]
    project.modules = {
        "beta": ModuleDefinition("beta", str(beta)),
        "alpha": ModuleDefinition(
            "alpha",
            str(alpha),
            parameters=[ParameterInfo("WIDTH", "32"), ParameterInfo("LANES", "2")],
            ports=[PortInfo("clk", "INPUT"), PortInfo("out", "OUTPUT"), PortInfo("pad", "INOUT")],
        ),
    }
    project.instances = {
        "z_alpha": InstanceDefinition("z_alpha", "alpha", {"WIDTH": "8*2"}, status=InstanceStatus.ERROR),
        "a_beta": InstanceDefinition("a_beta", "beta"),
    }
    return project


def test_switch_theme_and_build_stylesheet(app):
    for mode, expected in (("light", theme.LIGHT_PALETTE), ("dark", theme.DARK_PALETTE), ("invalid", theme.DARK_PALETTE)):
        assert theme.get_palette(mode) is expected
        assert theme.apply_theme(app, mode) is expected
        assert theme.current_palette() is expected
        assert app.palette().color(QPalette.ColorRole.Window) == QColor(expected.bg_window)
        assert app.styleSheet() == theme.build_stylesheet(expected)
        for selector in (
            "QTreeWidget", "QTableWidget", "QTabWidget", "QLineEdit", "QComboBox", "QSplitter",
            "#primaryButton", "#dangerButton", "#clickConnectOn", "#drcBadgePass", "#drcBadgeWarn",
            "#drcBadgeError", "#bannerOk", "#bannerWarn", "#bannerError",
        ):
            assert selector in app.styleSheet()
    assert theme.get_palette() is theme.DARK_PALETTE
    assert theme.build_stylesheet(theme.DARK_PALETTE) != theme.build_stylesheet(theme.LIGHT_PALETTE)
    app.setStyleSheet("")
    fusion_style = app.style().objectName()
    theme.apply_theme(app)
    assert fusion_style == "fusion"


def test_saved_theme_round_trip(isolated_theme_settings):
    store = isolated_theme_settings
    assert not store.contains("appearance/theme")
    assert theme.load_saved_theme() == "dark"
    theme.save_theme("light")
    assert store.value("appearance/theme") == "light"
    assert theme.load_saved_theme() == "light"
    theme.save_theme("dark")
    assert theme.load_saved_theme() == "dark"
    store.setValue("appearance/theme", "unknown")
    store.sync()
    assert theme.load_saved_theme() == "dark"


def test_explorer_rows_buttons_and_double_click(app, project):
    explorer = ProjectExplorerWidget()
    tree = explorer.tree
    assert [tree.topLevelItem(i).child(0).text(0) for i in range(3)] == [
        "(no RTL imported)", "(no modules parsed)", "(no instances)",
    ]
    assert not explorer.add_button.isEnabled()
    assert not explorer.remove_button.isEnabled()

    explorer.refresh(project)
    explorer.resize(420, 420)
    explorer.show()
    app.processEvents()
    files, modules, instances = [tree.topLevelItem(i) for i in range(3)]
    assert [section.text(0) for section in (files, modules, instances)] == [
        "RTL FILES (2)", "MODULES (2)", "INSTANCES (2)",
    ]
    assert explorer.instance_count_label.text() == "2 inst"
    assert [files.child(i).text(0) for i in range(2)] == ["beta.v", "alpha.sv"]
    assert files.child(0).text(1) == "1 mod"
    assert files.child(0).toolTip(0) == project.settings.rtl_files[0]
    assert [modules.child(i).text(0) for i in range(2)] == ["alpha", "beta"]
    module = modules.child(0)
    assert module.text(1) == "3p / 2par"
    assert [instances.child(i).text(0) for i in range(2)] == ["z_alpha", "a_beta"]
    instance = instances.child(0)
    assert instance.text(1) == "alpha #(1) · ERROR"
    assert instances.child(1).text(1) == "beta"
    assert instance.foreground(1).color() == QColor(theme.DARK_PALETTE.status_error)
    explorer.apply_theme(theme.LIGHT_PALETTE)
    assert instance.foreground(1).color() == QColor(theme.LIGHT_PALETTE.status_error)
    assert explorer.add_button.isEnabled()
    assert not explorer.remove_button.isEnabled()

    add = QSignalSpy(explorer.add_instance_requested)
    instantiate = QSignalSpy(explorer.instantiate_module_requested)
    locate = QSignalSpy(explorer.locate_instance_requested)
    remove = QSignalSpy(explorer.remove_instance_requested)
    settings = QSignalSpy(explorer.settings_requested)
    explorer.add_button.click()
    assert add.at(0) == [""]
    for item in (module, instance):
        position = tree.visualItemRect(item).center()
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=position)
        QTest.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=position)
        if item is module:
            explorer.add_button.click()
            assert add.at(1) == ["alpha"]
            assert not explorer.remove_button.isEnabled()
    assert instantiate.at(0) == ["alpha"]
    assert locate.at(0) == ["z_alpha"]
    assert explorer.remove_button.isEnabled()
    explorer.remove_button.click()
    explorer.settings_button.click()
    assert remove.at(0) == ["z_alpha"]
    assert settings.count() == 1
    explorer.close()


def test_explorer_context_commands(app, project, monkeypatch):
    explorer = ProjectExplorerWidget()
    explorer.refresh(project)
    explorer.resize(420, 420)
    explorer.show()
    app.processEvents()
    tree = explorer.tree
    file, module, instance = [tree.topLevelItem(i).child(0) for i in range(3)]

    def trigger(item, action_text):
        position = tree.visualItemRect(item).center() if item else QPoint(5, tree.viewport().height() - 1)
        menu = explorer._build_context_menu(position)
        action = next(action for action in menu.actions() if action.text() == action_text)
        assert action.isEnabled()
        action.trigger()
        menu.deleteLater()

    copied = []
    clipboard = SimpleNamespace(setText=copied.append)
    monkeypatch.setattr(project_explorer, "QApplication", SimpleNamespace(clipboard=lambda: clipboard))
    trigger(file, "Copy File Path")
    trigger(module, "Copy Module Name")
    assert copied == [project.settings.rtl_files[0], "alpha"]
    for item, action, signal, args in (
        (file, "Remove File From Project", explorer.remove_rtl_file_requested, [project.settings.rtl_files[0]]),
        (module, "Instantiate Module...", explorer.instantiate_module_requested, ["alpha"]),
        (instance, "Locate in Signals", explorer.locate_instance_requested, ["z_alpha"]),
        (instance, "Rename Instance...", explorer.rename_instance_requested, ["z_alpha"]),
        (instance, "Edit Parameters...", explorer.edit_instance_requested, ["z_alpha"]),
        (instance, "Remove Instance", explorer.remove_instance_requested, ["z_alpha"]),
        (None, "Add Instance...", explorer.add_instance_requested, [""]),
        (None, "Project Settings...", explorer.settings_requested, []),
    ):
        spy = QSignalSpy(signal)
        trigger(item, action)
        assert spy.count() == 1
        assert spy.at(0) == args
    explorer.close()


def test_explorer_refresh_preserves_selection_and_both_scrollbars(app, project):
    for index in range(60):
        name = f"u_{index:02d}_" + "long_instance_name_" * 8
        project.instances[name] = InstanceDefinition(name, "alpha")
    explorer = ProjectExplorerWidget()
    explorer.refresh(project)
    explorer.resize(370, 240)
    explorer.show()
    app.processEvents()
    tree = explorer.tree
    tree.topLevelItem(0).setExpanded(False)
    section = tree.topLevelItem(2)
    current = section.child(18)
    other = section.child(20)
    role = Qt.ItemDataRole.UserRole
    current_key = current.data(0, role)
    selected_keys = {current_key, other.data(0, role)}
    tree.setCurrentItem(current, 1, QItemSelectionModel.SelectionFlag.Select)
    other.setSelected(True)
    vertical, horizontal = tree.verticalScrollBar(), tree.horizontalScrollBar()
    assert vertical.maximum() > 150
    assert horizontal.maximum() > 75
    vertical.setValue(150)
    horizontal.setValue(75)
    changed = QSignalSpy(tree.itemSelectionChanged)
    explorer.refresh(project)
    app.processEvents()
    assert tree.currentItem().data(0, role) == current_key
    assert tree.currentColumn() == 1
    assert {item.data(0, role) for item in tree.selectedItems()} == selected_keys
    assert (vertical.value(), horizontal.value()) == (150, 75)
    assert not tree.topLevelItem(0).isExpanded()
    assert changed.count() == 0
    assert explorer.remove_button.isEnabled()

    project.instances.clear()
    explorer.refresh(project)
    app.processEvents()
    assert not tree.selectedItems()
    assert not explorer.remove_button.isEnabled()
    assert vertical.value() == vertical.maximum() == 0
    assert horizontal.value() == horizontal.maximum() == 0
    explorer.close()


def test_add_instance_suggestions_validation_and_cleaning(app, project, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[1:]))
    dialog = InstanceDialog(project, initial_module="beta")
    dialog.show()
    assert dialog.windowTitle() == "Add Instance"
    assert dialog.module_combo.itemText(0) == "alpha"
    assert dialog.instance_name() == "u_beta"
    dialog.module_combo.setCurrentText("alpha")
    assert dialog.instance_name() == "u_alpha"
    assert dialog.summary_label.text() == "3 ports · 1 input · 1 output · 1 inout · 2 parameters"
    assert dialog.params_table.item(0, 1).text() == "32"
    assert not dialog.params_table.item(0, 0).flags() & Qt.ItemFlag.ItemIsEditable
    assert not dialog.params_table.item(0, 1).flags() & Qt.ItemFlag.ItemIsEditable
    assert dialog.params_table.item(0, 2).flags() & Qt.ItemFlag.ItemIsEditable

    dialog.instance_name_edit.selectAll()
    QTest.keyClicks(dialog.instance_name_edit, "custom")
    dialog.module_combo.setCurrentText("beta")
    assert dialog.instance_name() == "custom"
    dialog.module_combo.setCurrentText("alpha")
    for name in ("2bad", "wire", "a_beta"):
        dialog.instance_name_edit.setText(name)
        dialog.accept_button.click()
        assert dialog.result() == QDialog.DialogCode.Rejected
        assert dialog.isVisible()
    assert len(warnings) == 3

    dialog.instance_name_edit.setText("  u_new   ")
    dialog.params_table.item(0, 2).setText(" 8*2 ")
    dialog.params_table.item(1, 2).setText("   ")
    dialog.accept_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert (dialog.selected_module(), dialog.instance_name(), dialog.parameter_overrides()) == (
        "alpha", "u_new", {"WIDTH": "8*2"},
    )


def test_edit_instance_locks_identity_and_preserves_overrides(app, project):
    instance = project.instances["z_alpha"]
    instance.parameter_overrides["OLD_PARAMETER"] = "4"
    dialog = InstanceDialog(project, mode="edit", instance="z_alpha")
    assert dialog.windowTitle() == "Edit Instance Parameters"
    assert not dialog.module_combo.isEnabled()
    assert not dialog.instance_name_edit.isEnabled()
    assert dialog.selected_module() == "alpha"
    assert dialog.instance_name() == "z_alpha"
    assert dialog.params_table.item(0, 2).text() == "8*2"
    assert dialog.parameter_overrides() == instance.parameter_overrides
    dialog.params_table.item(1, 2).setText("64")
    dialog.accept_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.parameter_overrides() == {"WIDTH": "8*2", "LANES": "64", "OLD_PARAMETER": "4"}
    assert instance.parameter_overrides == {"WIDTH": "8*2", "OLD_PARAMETER": "4"}


def test_settings_validates_name_and_updates_wrapper_options(app, project, monkeypatch, tmp_path):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[1:]))
    dialog = ProjectSettingsDialog(project)
    dialog.show()
    assert dialog.tabs.count() == 3
    for invalid in ("module", "TOP"):
        dialog.top_module_name_edit.setText(invalid)
        dialog.accept()
        assert dialog.isVisible()
        assert dialog.result() == QDialog.DialogCode.Rejected
        with pytest.raises(ValueError):
            dialog.apply_to_project(project)
    assert len(warnings) == 2
    assert project.settings.top_module_name == "top_wrapper"

    language = dialog.wrapper_language_combo
    assert language.currentText() == "Verilog-2001 (.v)"
    assert language.currentData() == "verilog"
    language.setCurrentIndex(language.findData("systemverilog"))
    assert language.currentText() == "SystemVerilog (.sv)"
    dialog.top_module_name_edit.setText(" wrapper ")
    dialog.output_dir_edit.setText(str(tmp_path))
    dialog.ansi_style_check.setChecked(False)
    dialog.emit_header_check.setChecked(False)
    dialog.include_drc_status_check.setChecked(False)
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert not dialog.rtl_config_changed
    assert not dialog.apply_to_project(project)
    assert project.dirty
    assert project.settings.top_module_name == "wrapper"
    assert project.settings.output_dir == str(tmp_path)
    assert project.settings.wrapper_language == "systemverilog"
    assert not project.settings.ansi_style
    assert project.settings.generator_options == {"emit_header": False, "include_drc_status": False}
    assert project.settings.file_order == []
    reopened = ProjectSettingsDialog(project)
    assert reopened.wrapper_language_combo.currentText() == "SystemVerilog (.sv)"
    reopened.wrapper_language_combo.setCurrentIndex(reopened.wrapper_language_combo.findData("verilog"))
    assert not reopened.apply_to_project(project)
    assert project.settings.wrapper_language == "verilog"
    project.settings.wrapper_language = "sv"
    project.settings.generator_options = {"custom": True}
    project.dirty = False
    legacy = ProjectSettingsDialog(project)
    assert legacy.wrapper_language_combo.currentText() == "SystemVerilog (.sv)"
    assert not legacy.apply_to_project(project)
    assert project.settings.wrapper_language == "sv"
    assert project.settings.generator_options == {"custom": True}
    assert not project.dirty


def test_settings_preprocessor_edits_and_file_order(app, project, monkeypatch, tmp_path):
    directory = tmp_path / "includes"
    directory.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(directory))
    dialog = ProjectSettingsDialog(project)
    assert not dialog.apply_to_project(project)
    assert not project.dirty
    dialog.show()
    dialog.tabs.setCurrentIndex(1)
    for _ in range(2):
        dialog.add_directory_button.click()
    assert dialog.include_paths_list.count() == 1
    assert dialog.rtl_config_changed

    for value in ("WIDTH=32", " WIDTH=32 "):
        dialog.add_define_button.click()
        app.processEvents()
        editor = next(editor for editor in dialog.defines_list.findChildren(QLineEdit) if editor.isVisible())
        QTest.keyClicks(editor, value)
        QTest.keyClick(editor, Qt.Key.Key_Return)
        app.processEvents()
    assert dialog.defines_list.count() == 1
    assert dialog.rtl_config_changed

    dialog.tabs.setCurrentIndex(2)
    dialog.file_order_list.setCurrentRow(1)
    assert dialog.move_up_button.isEnabled()
    assert not dialog.move_down_button.isEnabled()
    dialog.move_up_button.click()
    assert dialog.file_order_list.item(0).text() == f"alpha.sv — {project.settings.rtl_files[1]}"
    assert not dialog.move_up_button.isEnabled()
    assert dialog.move_down_button.isEnabled()
    dialog.move_down_button.click()
    assert dialog.settings_values()["file_order"] == []
    dialog.move_up_button.click()
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.apply_to_project(project)
    assert project.settings.include_paths == [str(directory)]
    assert project.settings.defines == ["WIDTH=32"]
    assert project.settings.file_order == list(reversed(project.settings.rtl_files))
    assert project.ordered_rtl_files() == project.settings.file_order

    reopened = ProjectSettingsDialog(project)
    assert not reopened.rtl_config_changed
    reopened.tabs.setCurrentIndex(1)
    assert reopened.include_paths_list.count() == reopened.defines_list.count() == 1
    reopened.include_paths_list.setCurrentRow(0)
    reopened.remove_directory_button.click()
    reopened.defines_list.setCurrentRow(0)
    reopened.remove_define_button.click()
    assert reopened.apply_to_project(project)
    assert project.settings.include_paths == project.settings.defines == []
