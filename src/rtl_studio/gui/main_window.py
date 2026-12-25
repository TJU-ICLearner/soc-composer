"""Main workbench and controllers for RTL Integration Studio."""

from dataclasses import replace
from datetime import datetime
from importlib.metadata import version
from pathlib import Path

from PySide6.QtCore import QByteArray, QSignalBlocker, QTimer, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QButtonGroup, QComboBox, QDialog, QFileDialog,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QSizePolicy, QSplitter, QStackedWidget, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from rtl_studio import __version__
from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.connection_engine import ConnectionValidationError
from rtl_studio.core.models import PortDirection, make_top_ref
from rtl_studio.core.project import Project
from rtl_studio.core.smart_wiring import apply_wiring_plan
from rtl_studio.core.table_io import export_connection_table, import_connection_table
from rtl_studio.generator.verilator import run_verilator_lint
from rtl_studio.generator.wrapper_gen import GenerationOptions, WrapperGenerator, normalize_output_path
from rtl_studio.gui import theme
from rtl_studio.gui.dialogs.confirm_dialogs import (
    build_already_connected_dialog, build_tie_off_dialog, confirm_replace_connection_message,
)
from rtl_studio.gui.dialogs.instance_dialog import InstanceDialog
from rtl_studio.gui.dialogs.settings_dialog import ProjectSettingsDialog
from rtl_studio.gui.dialogs.smart_wiring_dialog import SmartWiringDialog
from rtl_studio.gui.dialogs.top_port_dialog import TopPortDialog
from rtl_studio.gui.dialogs.waiver_dialog import WaiveFindingDialog, WaiversManagerDialog
from rtl_studio.gui.dialogs.width_mapping_dialog import WidthMappingDialog
from rtl_studio.gui.guided.step1_ip_hierarchy import Step1IpHierarchyPage
from rtl_studio.gui.guided.step2_ip_connect import Step2IpConnectPage
from rtl_studio.gui.guided.step3_drc_fix import Step3DrcFixPage
from rtl_studio.gui.guided.step4_generate_verify import Step4GenerateVerifyPage
from rtl_studio.gui.guided.welcome_view import WelcomeView
from rtl_studio.gui.i18n import get_language, load_saved_language, save_language, set_language, tr
from rtl_studio.gui.schematic.dialog import SchematicDialog
from rtl_studio.gui.widgets.connection_detail import ConnectionDetailWidget
from rtl_studio.gui.widgets.drc_panel import DrcPanelWidget
from rtl_studio.gui.widgets.message_log import MessageLogWidget
from rtl_studio.gui.widgets.project_explorer import ProjectExplorerWidget
from rtl_studio.gui.widgets.signal_panel import SignalPanelWidget
from rtl_studio.gui.widgets.top_port_manager import TopPortManagerWidget
from rtl_studio.gui.widgets.wrapper_preview import RtlSourceViewerDialog, WrapperPreviewWidget
from rtl_studio.parser.dependency import collect_rtl_files, collect_source_inputs
from rtl_studio.parser.reverse_import import reverse_import_top
from rtl_studio.parser.slang_parser import parse_files
from rtl_studio.parser.sync import apply_source_changes, detect_source_changes


_PROJECT_FILTER = "RTL Studio Projects (*.rtlis *.ldrit)"
_RTL_FILTER = "RTL Sources (*.v *.sv *.vh *.svh *.h)"
_FILELIST_FILTER = "IP Filelists (*.f);;All Files (*)"
_GUIDED_STEPS = ("IP & Hierarchy", "IP Interconnect", "DRC & Fix", "Generate & Verify")
_TABLE_FORMATS = {"CSV (*.csv)": ".csv", "JSON (*.json)": ".json", "YAML (*.yaml *.yml)": ".yaml"}
_WINDOW_SIZE = (1580, 980)
_SPLITTER_SIZES = {
    "main_splitter": (315, 630, 630),
    "right_splitter": (410, 215),
    "top_splitter": (625, 255),
}


class MainWindow(QMainWindow):
    def __init__(self, *, theme_mode: str | None = None):
        super().__init__()
        set_language(load_saved_language())
        self.project = Project()
        self.workspace_mode = "guided"
        self.drc_report = None
        self.active_source = None
        self.active_inout = None
        self.inspected_endpoint = None
        self._schematic_dialog = None
        self.theme_mode = theme_mode or theme.load_saved_theme()
        self.slang_version = version("pyslang")

        self.resize(*_WINDOW_SIZE)
        self._build_workspace()
        self._build_actions()
        self._wire_widgets()
        self._wire_guided_widgets()
        self._status_label = QLabel()
        self._status_label.setTextFormat(Qt.TextFormat.PlainText)
        self._status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.setInterval(4500)
        self._status_timer.timeout.connect(self._restore_status_summary)
        self.tool_status = QLabel()
        self.statusBar().addWidget(self._status_label, 1)
        self.statusBar().addPermanentWidget(self.tool_status)
        self._apply_theme()
        self.set_click_connect(False)
        self.set_workspace_mode("guided")
        self.refresh_all()
        self.retranslate_ui()

    def _build_workspace(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        bar.addWidget(QLabel("<b>RTL Integration Studio</b>"))
        self.project_badge = QLabel()
        self.stats_badge = QLabel()
        self.drc_badge = QLabel()
        for label in (self.project_badge, self.stats_badge, self.drc_badge):
            label.setTextFormat(Qt.TextFormat.PlainText)
            bar.addWidget(label)
        bar.addStretch()
        self.click_connect_button = QPushButton()
        self.click_connect_button.setCheckable(True)
        self.theme_button = QPushButton()
        self.language_button = QPushButton()
        self.schematic_button = QPushButton()
        self.mode_button = QPushButton()
        self.undo_button = QPushButton()
        self.redo_button = QPushButton()
        for button in (
            self.click_connect_button, self.schematic_button, self.theme_button,
            self.language_button, self.undo_button, self.redo_button, self.mode_button,
        ):
            bar.addWidget(button)

        self.project_explorer = ProjectExplorerWidget()
        self.output_panel = SignalPanelWidget("output")
        self.input_panel = SignalPanelWidget("input")
        self.inout_panel = SignalPanelWidget("inout")
        self.signal_panels = {"output": self.output_panel, "input": self.input_panel, "inout": self.inout_panel}
        self.right_splitter = QSplitter(Qt.Orientation.Vertical)
        self.right_splitter.addWidget(self.input_panel)
        self.right_splitter.addWidget(self.inout_panel)
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        for widget in (self.project_explorer, self.output_panel, self.right_splitter):
            self.main_splitter.addWidget(widget)

        self.connection_detail = ConnectionDetailWidget()
        self.top_port_manager = TopPortManagerWidget()
        self.drc_panel = DrcPanelWidget()
        self.wrapper_preview = WrapperPreviewWidget()
        self.message_log = MessageLogWidget()
        self.bottom_tabs = QTabWidget()
        for widget in (
            self.connection_detail, self.top_port_manager, self.drc_panel,
            self.wrapper_preview, self.message_log,
        ):
            self.bottom_tabs.addTab(widget, "")

        self.top_splitter = QSplitter(Qt.Orientation.Vertical)
        self.top_splitter.addWidget(self.main_splitter)
        self.top_splitter.addWidget(self.bottom_tabs)
        for name, sizes in _SPLITTER_SIZES.items():
            splitter = getattr(self, name)
            splitter.setChildrenCollapsible(False)
            splitter.setSizes(sizes)
        self.expert_container = QWidget()
        expert_layout = QVBoxLayout(self.expert_container)
        expert_layout.setContentsMargins(0, 0, 0, 0)
        expert_layout.addWidget(self.top_splitter)

        self.guided_container = QWidget()
        guided_layout = QVBoxLayout(self.guided_container)
        guided_layout.setContentsMargins(0, 0, 0, 0)
        self.stepper_bar = QWidget()
        stepper_layout = QHBoxLayout(self.stepper_bar)
        stepper_layout.setContentsMargins(0, 0, 0, 0)
        self.stepper_buttons = []
        step_group = QButtonGroup(self.stepper_bar)
        for step in range(1, len(_GUIDED_STEPS) + 1):
            button = QPushButton(checkable=True)
            button.setObjectName("guidedStep")
            stepper_layout.addWidget(button, 1)
            step_group.addButton(button, step)
            self.stepper_buttons.append(button)
        step_group.idClicked.connect(self.set_guided_step)
        guided_layout.addWidget(self.stepper_bar)

        self.guided_stack = QStackedWidget()
        self.welcome_view = WelcomeView(self)
        self.step1_page = Step1IpHierarchyPage(self)
        self.step2_page = Step2IpConnectPage(parent=self)
        self.step3_page = Step3DrcFixPage(self)
        self.step4_page = Step4GenerateVerifyPage(self)
        self._guided_views = (
            self.welcome_view, self.step1_page, self.step2_page, self.step3_page, self.step4_page,
        )
        for view in self._guided_views:
            self.guided_stack.addWidget(view)
        guided_layout.addWidget(self.guided_stack, 1)

        self.workspace_stack = QStackedWidget()
        self.workspace_stack.addWidget(self.guided_container)
        self.workspace_stack.addWidget(self.expert_container)
        layout.addWidget(self.workspace_stack, 1)

    def _has_guided_content(self):
        project = self.project
        return bool(project.ip_packages or project.modules or project.instances or project.top_ports)

    def set_guided_step(self, step: int):
        if not 0 <= step < len(self._guided_views):
            raise ValueError(f"Unknown guided step: {step}")
        self._select_guided_step(step)
        if step == 1:
            self.step1_page.refresh(self.project)
        elif step == 2:
            self.step2_page.refresh(self.project)
        elif step == 3:
            self.run_drc(show=False)
        elif step == 4:
            self.refresh_preview()

    def _select_guided_step(self, step):
        self.guided_stack.setCurrentIndex(step)
        group = self.stepper_buttons[0].group()
        group.setExclusive(False)
        for index, button in enumerate(self.stepper_buttons, 1):
            button.setChecked(index == step)
        group.setExclusive(True)
        self.stepper_bar.setVisible(step != 0 and self._has_guided_content())

    def set_workspace_mode(self, mode: str):
        if mode not in ("guided", "expert"):
            raise ValueError(f"Unknown workspace mode: {mode}")
        self.workspace_mode = mode
        expert = mode == "expert"
        self.workspace_stack.setCurrentWidget(self.expert_container if expert else self.guided_container)
        for control in (self.click_connect_button, self.schematic_button, self.stats_badge, self.toolbar):
            control.setVisible(expert)
        self._update_mode_button()

    def toggle_workspace_mode(self):
        self.set_workspace_mode("expert" if self.workspace_mode == "guided" else "guided")

    def _update_mode_button(self):
        label = tr("Mode: Guided" if self.workspace_mode == "guided" else "Mode: Expert")
        self.mode_button.setText(label)
        self.mode_action.setText(tr("Switch workspace mode"))
        self.mode_button.setToolTip(f"{self.mode_action.text()} ({self.mode_action.shortcut().toString()})")

    def _menu(self, label):
        menu = self.menuBar().addMenu(label)
        self._menu_labels[menu] = label
        return menu

    def _action(self, menu, label, callback, shortcut=None, *, toolbar_label=None, translated_label=None):
        action = QAction(self)
        self._action_labels[action] = (label, toolbar_label, translated_label)
        action.triggered.connect(lambda: callback())
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        menu.addAction(action)
        if toolbar_label:
            self.toolbar.addAction(action)
        return action

    def _build_actions(self):
        self._menu_labels = {}
        self._action_labels = {}
        self.theme_action = QAction("Toggle Theme", self)
        self.theme_action.setShortcut(QKeySequence("Ctrl+Shift+T"))
        self.theme_action.triggered.connect(self.toggle_theme)
        self.addAction(self.theme_action)
        self.language_action = QAction(self)
        self.language_action.setShortcut(QKeySequence("Ctrl+Shift+L"))
        self.language_action.triggered.connect(self.toggle_language)
        self.addAction(self.language_action)
        self.mode_action = QAction(self)
        self.mode_action.setShortcut(QKeySequence("Ctrl+Shift+M"))
        self.mode_action.triggered.connect(self.toggle_workspace_mode)
        self.addAction(self.mode_action)
        self.toolbar = self.addToolBar("Workbench")
        self.toolbar.setObjectName("workbenchToolbar")
        menu = self._menu("File")
        self._action(menu, "New", self.new_project, "Ctrl+N", toolbar_label="New", translated_label="New Project")
        self._action(menu, "Open...", self.open_project, "Ctrl+O", toolbar_label="Open")
        self._action(menu, "Save", self.save_project, "Ctrl+S", toolbar_label="Save", translated_label="Save Project")
        self._action(menu, "Save As...", self.save_project_as, "Ctrl+Shift+S")
        menu.addSeparator()
        self._action(menu, "Export Connection Table...", self.export_table)
        self._action(menu, "Import Connection Table...", self.import_table)
        menu.addSeparator()
        self._action(menu, "Exit", self.close, "Ctrl+Q")

        menu = self._menu("Project")
        self.add_instance_action = self._action(
            menu, "Add Instance...", self.add_instance, "Ctrl+I", toolbar_label="Add Instance",
        )
        self._action(menu, "Project Settings...", self.edit_settings)
        self._action(menu, "Smart Batch Connect...", self.open_smart_wiring_dialog, "Ctrl+Shift+W")
        menu.addSeparator()
        self.undo_action = self._action(menu, "Undo", self.undo, "Ctrl+Z")
        self.redo_action = self._action(menu, "Redo", self.redo, "Ctrl+Y")

        menu = self._menu("Import RTL")
        self._action(menu, "Import IP Filelist (.f)...", self.import_ip_filelist, "Ctrl+Shift+F")
        self._action(menu, "Reverse-Import Existing Top...", self.choose_reverse_import_sources)
        self._action(menu, "Import RTL Files...", self.import_rtl_files)
        self._action(menu, "Import RTL Folder...", self.import_rtl_folder)
        self._action(menu, "Re-parse RTL", self.reparse_rtl, "F5")
        self._action(menu, "Check Source Changes", self.check_source_changes)

        menu = self._menu("Generate")
        self._action(menu, "Generate Wrapper", self.generate_wrapper, "Ctrl+G", toolbar_label="Generate Wrapper")
        self._action(menu, "Refresh Preview", lambda: self.refresh_preview(show=True))
        self._action(menu, "Open Schematic Preview", self.open_schematic_preview, "Ctrl+Shift+P")
        self._action(menu, "Run Verilator Check", self.run_verilator_check)

        menu = self._menu("DRC")
        self._action(menu, "Run DRC", self.run_drc, "F7", toolbar_label="Run DRC")
        self._action(menu, "Waivers...", self.manage_waivers)

        menu = self._menu("Help")
        self._action(menu, "Open Example Project", self.open_example)
        self._action(menu, "Quick Guide", self.show_quick_guide, "F1")
        self._action(menu, "About", self.show_about)

    def set_language_mode(self, lang: str):
        language = set_language(lang)
        save_language(language)
        self.retranslate_ui()
        self.set_status(tr("Language switched to English"))

    def toggle_language(self):
        self.set_language_mode("zh" if get_language() == "en" else "en")

    def retranslate_ui(self):
        chinese = get_language() == "zh"
        for menu, label in self._menu_labels.items():
            menu.setTitle(tr(label))
        for action, (label, toolbar_label, translated_label) in self._action_labels.items():
            action.setText(tr(translated_label if chinese and translated_label else label))
            if toolbar_label:
                action.setIconText(tr(toolbar_label))
        self.toolbar.setWindowTitle(tr("Workbench"))
        self.theme_action.setText(tr("Toggle Theme"))
        self.language_action.setText(tr("Switch UI language (Ctrl+Shift+L)"))
        self.language_button.setText(tr("Lang: EN"))
        self.language_button.setToolTip(self.language_action.text())
        self.schematic_button.setText(tr("Schematic"))
        self._update_mode_button()
        for step, (button, label) in enumerate(zip(self.stepper_buttons, _GUIDED_STEPS, strict=True), 1):
            button.setText(f"{step}. {tr(label)}")
        self._update_theme_button()
        self._update_history_actions()
        for index, label in enumerate((
            "Connection Detail", "Top Port Manager", "DRC Check" if chinese else "DRC",
            "Wrapper Preview", "Message Log",
        )):
            self.bottom_tabs.setTabText(index, tr(label))

        for widget in (
            self.project_explorer, *self.signal_panels.values(), self.connection_detail,
            self.top_port_manager, self.drc_panel, self.wrapper_preview,
            self.message_log, self._schematic_dialog, *self._guided_views,
        ):
            if hasattr(widget, "retranslate_ui"):
                widget.retranslate_ui()
        self._update_badges()

    def _wire_widgets(self):
        self.mode_button.clicked.connect(self.toggle_workspace_mode)
        self.click_connect_button.toggled.connect(self.set_click_connect)
        self.theme_button.clicked.connect(self.toggle_theme)
        self.language_button.clicked.connect(self.toggle_language)
        self.undo_button.clicked.connect(self.undo)
        self.redo_button.clicked.connect(self.redo)
        explorer = self.project_explorer
        explorer.add_instance_requested.connect(self.add_instance)
        explorer.instantiate_module_requested.connect(self.add_instance)
        explorer.edit_instance_requested.connect(self.edit_instance)
        explorer.rename_instance_requested.connect(self.rename_instance)
        explorer.remove_instance_requested.connect(self.remove_instance)
        explorer.locate_instance_requested.connect(self.locate_instance)
        explorer.remove_rtl_file_requested.connect(self.remove_rtl_file)
        explorer.settings_requested.connect(self.edit_settings)

        for panel in self.signal_panels.values():
            panel.endpoint_clicked.connect(self.click_endpoint)
            panel.view_details_requested.connect(self.inspect_endpoint)
            panel.disconnect_requested.connect(self.disconnect_endpoints)
            panel.rename_net_requested.connect(self.rename_net)
        self.output_panel.output_to_top_requested.connect(self.output_to_top_port)
        self.input_panel.input_from_top_requested.connect(self.input_from_top_port)
        self.input_panel.connect_with_mapping_requested.connect(self.connect_with_mapping)
        self.input_panel.set_tie_off_requested.connect(self.set_tie_off)
        self.input_panel.clear_tie_off_requested.connect(self.clear_tie_off)
        self.inout_panel.select_inout_source_requested.connect(self.select_inout_source)
        self.inout_panel.add_top_inout_requested.connect(lambda: self.add_top_port("INOUT"))

        detail = self.connection_detail
        detail.rename_net_requested.connect(self.rename_net)
        detail.apply_mapping_requested.connect(self.update_connection_mapping)
        detail.disconnect_requested.connect(self.disconnect_connection)
        ports = self.top_port_manager
        ports.add_port_requested.connect(self.add_top_port)
        ports.edit_port_requested.connect(self.edit_top_port)
        ports.remove_port_requested.connect(self.remove_top_port)
        ports.move_port_requested.connect(self.move_top_port)
        self.drc_panel.run_drc_requested.connect(self.run_drc)
        self.drc_panel.locate_requested.connect(self.locate_endpoint)
        self.drc_panel.view_source_requested.connect(self.view_rtl_source)
        self.drc_panel.waive_finding_requested.connect(self.waive_finding)
        self.drc_panel.manage_waivers_requested.connect(self.manage_waivers)
        preview = self.wrapper_preview
        preview.refresh_requested.connect(self.refresh_preview)
        preview.schematic_requested.connect(self.open_schematic_preview)
        self.schematic_button.clicked.connect(self.open_schematic_preview)
        preview.save_requested.connect(self.save_preview)
        preview.verilator_requested.connect(self.run_verilator_check)
        preview.top_module_changed.connect(lambda value: self._set_preview_setting("top_module_name", value))
        preview.language_changed.connect(lambda value: self._set_preview_setting("wrapper_language", value))
        preview.force_toggled.connect(self._preview_force_changed)

    def _wire_guided_widgets(self):
        welcome = self.welcome_view
        step1 = self.step1_page
        for view in (welcome, step1):
            view.import_ip_filelist_requested.connect(self.import_ip_filelist)
            view.import_ip_folder_requested.connect(self.import_ip_folder)
            view.import_rtl_files_requested.connect(lambda: self.import_rtl_files(as_ip=True))
            view.files_dropped.connect(self._open_dropped_sources)
        welcome.open_project_requested.connect(self.open_project)
        welcome.open_example_requested.connect(self.open_example)
        welcome.reverse_import_requested.connect(self.choose_reverse_import_sources)
        step1.ip_top_changed.connect(self._change_ip_top)
        step1.instantiate_module_requested.connect(
            lambda module: self.open_add_instance_dialog(initial_module=module),
        )
        step1.remove_ip_requested.connect(self._remove_ip)
        step1.reverse_import_top_requested.connect(self._reverse_import_catalog_top)
        step1.edit_instance_requested.connect(self.edit_instance)
        step1.remove_instance_requested.connect(self.remove_instance)
        step1.next_step_requested.connect(lambda: self.set_guided_step(2))

        step2 = self.step2_page
        step2.smart_connect_requested.connect(self.open_smart_wiring_dialog)
        step2.add_top_port_requested.connect(self.add_top_port)
        step2.connect_pins_requested.connect(self.handle_schematic_connect)
        step2.export_to_top_requested.connect(self.output_to_top_port)
        step2.import_from_top_requested.connect(self.input_from_top_port)
        step2.tie_off_requested.connect(self.set_tie_off)
        step2.clear_tie_off_requested.connect(self.clear_tie_off)
        step2.disconnect_requested.connect(lambda ref: self.disconnect_endpoints([ref]))
        step2.disconnect_connection_requested.connect(self.disconnect_connection)
        step2.rename_net_requested.connect(self.rename_net)
        step2.apply_mapping_requested.connect(self.update_connection_mapping)
        step2.next_step_requested.connect(lambda: self.set_guided_step(3))

        step3 = self.step3_page
        step3.run_drc_requested.connect(lambda: self.run_drc(show=False))
        step3.quick_tie_off_requested.connect(self.set_tie_off)
        step3.quick_input_from_top_requested.connect(self.input_from_top_port)
        step3.quick_output_to_top_requested.connect(self.output_to_top_port)
        step3.locate_in_step2_requested.connect(self._locate_in_step2)
        step3.view_source_requested.connect(self.view_rtl_source)
        step3.waive_finding_requested.connect(self.waive_finding)
        step3.manage_waivers_requested.connect(self.manage_waivers)
        step3.next_step_requested.connect(lambda: self.set_guided_step(4))

        step4 = self.step4_page
        step4.save_requested.connect(self.save_preview)
        step4.verilator_requested.connect(self.run_verilator_check)
        step4.export_table_requested.connect(self.export_table)
        step4.export_schematic_requested.connect(self.export_guided_schematic)
        step4.top_module_changed.connect(lambda value: self._set_preview_setting("top_module_name", value, guided=True))
        step4.language_changed.connect(lambda value: self._set_preview_setting("wrapper_language", value, guided=True))
        step4.ansi_style_changed.connect(lambda value: self._set_preview_setting("ansi_style", value, guided=True))
        step4.force_toggled.connect(lambda enabled: self._preview_force_changed(enabled, guided=True))

    def _locate_in_step2(self, ref):
        self.set_guided_step(2)
        self.step2_page.select_endpoint(ref)

    def _apply_theme(self):
        self.palette_tokens = theme.apply_theme(QApplication.instance(), self.theme_mode)
        self._update_theme_button()
        p = self.palette_tokens
        self.stepper_bar.setStyleSheet(
            f"QPushButton#guidedStep:checked {{ background: {p.bg_source_active}; "
            f"border-color: {p.accent}; font-weight: bold; }}"
        )
        for view in self._guided_views:
            view.apply_theme(p)
        for widget in self.findChildren(QWidget):
            if self.guided_container.isAncestorOf(widget):
                continue
            apply = getattr(widget, "apply_theme", None)
            if apply and (self._schematic_dialog is None or not self._schematic_dialog.isAncestorOf(widget)):
                apply(self.palette_tokens)
        if self._schematic_dialog is not None and self._schematic_dialog.isVisible():
            self._schematic_dialog.reapply_theme(self.palette_tokens)
        self._update_badges()

    def _update_theme_button(self):
        self.theme_button.setText(tr("Theme: Dark" if self.theme_mode == "dark" else "Theme: Light"))

    def toggle_theme(self):
        self.theme_mode = "light" if self.theme_mode == "dark" else "dark"
        self._apply_theme()
        theme.save_theme(self.theme_mode)
        self._log(tr("Theme set to Dark" if self.theme_mode == "dark" else "Theme set to Light"))

    def _update_badges(self):
        project = self.project
        name = project.project_name
        if project.path and project.path.name != name:
            name = f"{name} · {project.path.name}"
        self.project_badge.setText(name)
        mods, insts, conns, ports = map(len, (project.modules, project.instances, project.connections, project.top_ports))
        stats = tr(
            "{modules} mod · {instances} inst · {connections} conn", modules=mods, instances=insts, connections=conns,
        )
        self.stats_badge.setText(tr("{stats} · {ports} top", stats=stats, ports=ports))

        palette = self.palette_tokens
        report = self.drc_report
        if report is None:
            badge, color = "DRC: -", palette.text_secondary
        elif report.error_count:
            label = "DRC: {count} ERROR" if report.error_count == 1 else "DRC: {count} ERRORS"
            badge, color = tr(label, count=report.error_count), palette.status_error
        elif report.warning_count:
            badge, color = tr("DRC: {count} WARN", count=report.warning_count), palette.status_warning
        else:
            badge, color = tr("DRC: PASS"), palette.status_connected
        self.drc_badge.setText(badge)
        for label, foreground in (
            (self.project_badge, palette.text_primary),
            (self.stats_badge, palette.text_secondary),
            (self.drc_badge, color),
        ):
            label.setStyleSheet(
                f"color: {foreground}; background: {palette.bg_group}; border-radius: 8px; padding: 4px 8px;"
            )
        self._style_click_connect()
        if not self._status_timer.isActive():
            self._restore_status_summary()
        self.tool_status.setText(f"Slang ({self.slang_version}) · {stats} · {self.wrapper_preview.verilator_status.text()}")
        self.setWindowTitle(f"{name}[*] — RTL Integration Studio")
        self.setWindowModified(project.dirty)

    def refresh_all(self, *, check_drc=False):
        project = self.project
        if check_drc or self.drc_report is not None:
            self.drc_report = DrcChecker.run(project)
        if self.active_source and project.get_endpoint(self.active_source) is None:
            self.active_source = None
        if self.active_inout and project.get_endpoint(self.active_inout) is None:
            self.active_inout = None
        if self.inspected_endpoint and project.get_endpoint(self.inspected_endpoint) is None:
            self.inspected_endpoint = None
        self.project_explorer.refresh(project)
        self.add_instance_action.setEnabled(bool(project.modules))
        for panel in self.signal_panels.values():
            panel.refresh(project)
        self._highlight_sources()
        self.connection_detail.inspect_endpoint(project, self.inspected_endpoint)
        self.top_port_manager.refresh(project)
        self.drc_panel.refresh(project, self.drc_report)
        self.refresh_preview()
        step = self.guided_stack.currentIndex()
        self._select_guided_step(max(step, 1) if self._has_guided_content() else 0)
        self.step1_page.refresh(project)
        self.step2_page.refresh(project)
        self.step3_page.refresh(project, self.drc_report)
        self.message_log.refresh(project)
        self._update_badges()
        self._update_history_actions()
        if self._schematic_dialog is not None and self._schematic_dialog.isVisible():
            self._schematic_dialog.set_project(project)

    def _restore_status_summary(self):
        self._status_label.setText(self.drc_badge.text())

    def set_status(self, message):
        self._status_label.setText(message)
        self._status_timer.start()

    def _log(self, message, level="INFO"):
        self.project.logs.append((datetime.now(), level, message))
        self.message_log.refresh(self.project)
        self.set_status(message)

    def _error(self, title, error):
        self._log(str(error), "ERROR")
        QMessageBox.critical(self, tr(title), str(error))

    def _edit(self, message, operation, *args, **kwargs):
        try:
            result = operation(*args, **kwargs)
        except ConnectionValidationError as error:
            self._error(error.result.title, error.result.message)
            return None
        except (OSError, KeyError, ValueError, RuntimeError) as error:
            self._error("Operation Failed", error)
            return None
        self._set_verilator_result(None)
        self._log(message)
        self.refresh_all()
        return result

    def _update_history_actions(self):
        for label, button, action, available_label in (
            ("Undo", self.undo_button, self.undo_action, self.project.undo_label),
            ("Redo", self.redo_button, self.redo_action, self.project.redo_label),
        ):
            text = f"{tr(label)}: {tr(available_label)}" if available_label else tr(label)
            for control in (button, action):
                control.setText(text)
                control.setEnabled(available_label is not None)

    def undo(self):
        if label := self.project.undo_label:
            self._edit(f"{tr('Undo')}: {tr(label)}", self.project.undo)

    def redo(self):
        if label := self.project.redo_label:
            self._edit(f"{tr('Redo')}: {tr(label)}", self.project.redo)

    @staticmethod
    def _exec_dialog(dialog):
        result = dialog.exec()
        dialog.deleteLater()
        return result

    def _show_dialog(self, dialog):
        apply = getattr(dialog, "apply_theme", None)
        if apply:
            apply(self.palette_tokens)
        return self._exec_dialog(dialog)

    def _confirm(self, title, message):
        buttons = QMessageBox.StandardButton
        return QMessageBox.question(self, tr(title), message, buttons.Yes | buttons.No, buttons.No) == buttons.Yes

    def _ok_to_discard(self):
        if not self.project.dirty:
            return True
        buttons = QMessageBox.StandardButton
        choice = QMessageBox.warning(
            self, tr("Unsaved Changes"), tr("Save your changes before continuing?"),
            buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save,
        )
        return choice == buttons.Discard or (choice == buttons.Save and self.save_project())

    def closeEvent(self, event):
        if self._ok_to_discard():
            if self._schematic_dialog is not None:
                self._schematic_dialog.close()
            super().closeEvent(event)
        else:
            event.ignore()

    def _set_project(self, project, *, guided_step=None):
        self.project = project
        self.drc_report = None
        self.inspected_endpoint = None
        self.set_click_connect(False)
        self.refresh_all()
        self.restore_gui_state()
        if guided_step is None:
            guided_step = (
                2 if project.instances and (project.connections or project.tie_offs or project.nets)
                else int(self._has_guided_content())
            )
        self.set_guided_step(guided_step)
        if project.path:
            self._log(tr("Opened {name}", name=project.path.name))
            self.run_drc(show=False)

    def new_project(self):
        if self._ok_to_discard():
            self._set_project(Project())
            self._log(tr("New project"))

    def open_example(self, *, show_errors=True):
        from rtl_studio.cli.main import _example_path

        try:
            path = _example_path()
        except OSError as error:
            if not show_errors:
                raise
            self._error("Open Example Project", error)
            return False
        return self.open_project(path, show_errors=show_errors)

    def open_project(self, path=None, *, show_errors=True):
        if not self._ok_to_discard():
            return False
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, tr("Open Project"), "", tr(_PROJECT_FILTER))
        if not path:
            return False
        try:
            project = Project.load(path)
        except (OSError, ValueError, KeyError) as error:
            if not show_errors:
                raise
            self._error("Open Project", error)
            return False
        self._set_project(project)
        return True

    def save_project(self, path=None):
        if path is None and self.project.path is None:
            return self.save_project_as()
        try:
            self.project.settings.gui_state = self.capture_gui_state()
            saved = self.project.save(path)
        except (OSError, ValueError) as error:
            self._error("Save Project", error)
            return False
        self._log(tr("Saved {name}", name=saved.name))
        self._update_badges()
        return True

    def save_project_as(self):
        initial = str(self.project.path or Path(self.project.project_name).with_suffix(".rtlis"))
        path, _ = QFileDialog.getSaveFileName(self, tr("Save Project As"), initial, tr(_PROJECT_FILTER))
        if path and not Path(path).suffix:
            path += ".rtlis"
        return bool(path) and self.save_project(path)

    def capture_gui_state(self) -> dict:
        return {
            "geometry": self.saveGeometry().toBase64().data().decode("ascii"),
            "window_state": self.saveState().toBase64().data().decode("ascii"),
            "splitters": {name: getattr(self, name).sizes() for name in _SPLITTER_SIZES},
            "bottom_tab": self.bottom_tabs.currentIndex(),
            "preview_language": self.wrapper_preview.language,
            "preview_force": self.wrapper_preview.force_check.isChecked(),
            "signal_panels": {mode: panel.export_view_state() for mode, panel in self.signal_panels.items()},
        }

    def restore_gui_state(self, state=None):
        if state is None:
            state = self.project.settings.gui_state
        if not isinstance(state, dict):
            state = {}
        for key, restore in (("geometry", self.restoreGeometry), ("window_state", self.restoreState)):
            value = state.get(key)
            if isinstance(value, str):
                restore(QByteArray.fromBase64(value.encode("ascii", errors="ignore")))
        self.toolbar.setVisible(self.workspace_mode == "expert")
        sizes_by_splitter = state.get("splitters", {})
        if not isinstance(sizes_by_splitter, dict):
            sizes_by_splitter = {}
        for name, defaults in _SPLITTER_SIZES.items():
            sizes = sizes_by_splitter.get(name)
            valid = (
                isinstance(sizes, list) and len(sizes) == len(defaults)
                and all(type(size) is int and 0 <= size <= 2**31 - 1 for size in sizes) and any(sizes)
            )
            getattr(self, name).setSizes(sizes if valid else list(defaults))
        tab = state.get("bottom_tab", 0)
        self.bottom_tabs.setCurrentIndex(tab if type(tab) is int and 0 <= tab < self.bottom_tabs.count() else 0)
        panel_states = state.get("signal_panels", {})
        if not isinstance(panel_states, dict):
            panel_states = {}
        for mode, panel in self.signal_panels.items():
            view_state = panel_states.get(mode, {})
            with QSignalBlocker(panel.search_edit):
                panel.search_edit.clear()
            panel.restore_view_state({"sort": [0, True], **(view_state if isinstance(view_state, dict) else {})})
        language = state.get("preview_language")
        if language in ("verilog", "sv"):
            if language != self.wrapper_preview.language:
                self.project.settings.wrapper_language = language
        self.wrapper_preview.force_check.setChecked(state.get("preview_force") is True)
        self.refresh_preview()

    def open_add_instance_dialog(self, initial_module=""):
        return self.add_instance(initial_module)

    def add_instance(self, module="", *, name=None, parameters=None):
        if not self.project.modules:
            return None
        if name is None:
            available_modules = self.step1_page.wrapper_modules() if self.workspace_mode == "guided" else None
            if available_modules is not None and not available_modules:
                return None
            dialog = InstanceDialog(
                self.project, self, initial_module=module or None, available_modules=available_modules,
            )
            if self._show_dialog(dialog) != QDialog.DialogCode.Accepted:
                return None
            module, name, parameters = dialog.selected_module(), dialog.instance_name(), dialog.parameter_overrides()
        return self._edit(tr("Added instance {name}", name=name), self.project.add_instance, module, name, parameters)

    def edit_instance(self, name, parameters=None):
        if parameters is None:
            dialog = InstanceDialog(self.project, self, mode="edit", instance=name)
            if self._show_dialog(dialog) != QDialog.DialogCode.Accepted:
                return None
            parameters = dialog.parameter_overrides()
        return self._edit(
            tr("Updated parameters for {name}", name=name), self.project.update_instance_parameters, name, parameters,
        )

    def rename_instance(self, name, new_name=None):
        if new_name is None:
            new_name, ok = QInputDialog.getText(self, tr("Rename Instance"), tr("Instance name"), text=name)
            if not ok:
                return None
        return self._edit(
            tr("Renamed instance {name} to {new_name}", name=name, new_name=new_name),
            self.project.rename_instance, name, new_name,
        )

    def remove_instance(self, name, *, confirmed=None):
        if confirmed is None:
            confirmed = self._confirm("Remove Instance", tr("Remove {name} and its connections?", name=name))
        if confirmed:
            return self._edit(tr("Removed instance {name}", name=name), self.project.remove_instance, name)

    def locate_instance(self, name):
        instance = self.project.instances.get(name)
        if instance:
            for direction in (PortDirection.OUTPUT, PortDirection.INPUT, PortDirection.INOUT):
                port = next((port for port in instance.resolved_ports if port.direction == direction), None)
                if port:
                    return self.locate_endpoint(f"{name}.{port.port_name}")

    def edit_settings(self):
        dialog = ProjectSettingsDialog(self.project, self)
        if self._show_dialog(dialog) == QDialog.DialogCode.Accepted:
            before = replace(self.project.settings)
            dirty = self.project.dirty
            try:
                if dialog.apply_to_project(self.project):
                    self._parse_sources()
            except (OSError, ValueError, RuntimeError) as error:
                self.project.settings = before
                self.project.dirty = dirty
                self._error("Project Settings", error)
                return
            self._set_verilator_result(None)
            self._log(tr("Updated project settings"))
            self.refresh_all()

    def import_rtl_files(self, paths=None, *, as_ip=False):
        if paths is None:
            paths, _ = QFileDialog.getOpenFileNames(self, tr("Import RTL Files"), "", tr(_RTL_FILTER))
        if paths:
            files = collect_rtl_files(paths)
            if files:
                if as_ip:
                    return self._import_ip_sources(files, Path(files[0]).name)
                return self._change_rtl_files(list(dict.fromkeys([*self.project.ordered_rtl_files(), *files])))
            self._log(tr("No RTL files found"), "WARNING")
        return False

    def import_rtl_folder(self, folder=None):
        if folder is None:
            folder = QFileDialog.getExistingDirectory(self, tr("Import RTL Folder"))
        if folder:
            return self.import_rtl_files([folder])
        return False

    def import_ip_filelist(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Import IP Filelist (.f)..."), "", tr(_FILELIST_FILTER))
        if path:
            return self.import_ip_from_path(path)

    def import_ip_folder(self):
        path = QFileDialog.getExistingDirectory(self, tr("Import IP Folder"))
        if path:
            return self.import_ip_from_path(path)

    def import_ip_from_path(self, path):
        path = Path(path)
        if not path.exists():
            self._error("Import IP", tr("Source does not exist: {path}", path=path))
            return None
        source = path if path.is_dir() or path.suffix.lower() == ".f" else [path]
        return self._import_ip_sources(source, path.name)

    def _import_ip_sources(self, source, name):
        package = self._edit(tr("Imported IP from {name}", name=name), self.project.import_ip, source)
        if package:
            for diagnostic in package.diagnostics:
                self._log(diagnostic, "WARNING")
        return package

    def _open_dropped_sources(self, paths):
        for path in map(Path, paths):
            suffix = path.suffix.lower()
            if suffix in (".rtlis", ".ldrit"):
                if not self.open_project(path):
                    return
            elif path.is_dir() or suffix in (".f", ".sv", ".v"):
                self.import_ip_from_path(path)

    def _change_ip_top(self, ip_name, top_module):
        self._edit(
            tr("Selected {top} as the top module of {ip}", top=top_module, ip=ip_name),
            self.project.set_ip_top_module, ip_name, top_module,
        )

    def _remove_ip(self, ip_name):
        if self._confirm("Remove IP", tr("Remove {name} from the IP catalog?", name=ip_name)):
            self._edit(tr("Removed IP {name}", name=ip_name), self.project.remove_ip, ip_name)

    def choose_reverse_import_sources(self):
        title = tr("Reverse-Import Existing Top...")
        paths, _ = QFileDialog.getOpenFileNames(
            self, title, "", tr("RTL and Filelists (*.v *.sv *.vh *.svh *.h *.f);;All Files (*)"),
        )
        if paths:
            top, accepted = QInputDialog.getText(self, title, tr("Top Module"))
            if accepted and top.strip() and self._ok_to_discard():
                return self.reverse_import_from_sources(paths, top.strip())

    def _reverse_import_catalog_top(self, top_module):
        if self._ok_to_discard():
            settings = self.project.settings
            return self.reverse_import_from_sources(
                self.project.ordered_rtl_files(), top_module,
                include_paths=settings.include_paths, defines=settings.defines,
            )

    def reverse_import_from_sources(self, sources, top_module, *, include_paths=(), defines=()):
        if isinstance(sources, (str, Path)):
            sources = [sources]
        try:
            files, options, warnings = collect_source_inputs(sources)
            options["include_paths"] = list(dict.fromkeys([*include_paths, *options["include_paths"]]))
            options["defines"] = list(dict.fromkeys([*defines, *options["defines"]]))
            project, report = reverse_import_top(files, top_module, **options)
        except (OSError, ValueError, RuntimeError) as error:
            self._error("Reverse-Import Existing Top...", error)
            return None
        report.warnings[:0] = warnings
        project.dirty = True
        self._set_project(project, guided_step=2)
        self._log(tr(
            "Imported {top}: {ports} top ports, {instances} instances, {connections} connections, "
            "{ties} tie-offs, {unmapped} unmapped expressions, {warnings} warnings",
            top=report.top_module, ports=report.imported_top_ports, instances=report.imported_instances,
            connections=report.imported_connections, ties=report.imported_tie_offs,
            unmapped=len(report.unmapped_expressions), warnings=len(report.warnings),
        ))
        for warning in report.warnings:
            self._log(warning, "WARNING")
        if report.unmapped_expressions:
            details = "\n".join(
                f"{item.location}: {item.expression} — {item.reason}" for item in report.unmapped_expressions
            )
            self._log(details, "WARNING")
            QMessageBox.warning(self, tr("Unmapped RTL Expressions"), details)
        return report

    def remove_rtl_file(self, path, *, confirmed=None):
        if confirmed is None:
            confirmed = self._confirm("Remove RTL File", tr("Remove {name} from the project?", name=Path(path).name))
        if confirmed:
            path = Path(path).resolve()
            files = [file for file in self.project.ordered_rtl_files() if Path(file).resolve() != path]
            return self._change_rtl_files(files)
        return False

    def _change_rtl_files(self, files):
        settings = self.project.settings
        previous = settings.rtl_files, settings.file_order
        settings.rtl_files = files
        settings.file_order = [file for file in settings.file_order if file in files]
        if not self.reparse_rtl(files=() if not files else None):
            settings.rtl_files, settings.file_order = previous
            return False
        self.project.dirty |= previous != (settings.rtl_files, settings.file_order)
        self._update_badges()
        return True

    def _parse_sources(self, files=None):
        settings = self.project.settings
        paths = self.project.ordered_rtl_files() if files is None else files
        result = parse_files(paths, settings.include_paths, settings.defines)
        self._apply_parse_result(result)

    def _apply_parse_result(self, result):
        apply_source_changes(self.project, result)
        for diagnostic in result.diagnostics:
            self.project.logs.append((datetime.now(), "WARNING", str(diagnostic)))
        self._set_verilator_result(None)

    def reparse_rtl(self, *, files=None):
        try:
            self._parse_sources(files)
        except (OSError, ValueError, RuntimeError) as error:
            self._error("Re-parse RTL", error)
            return False
        self._log(tr("Re-parsed RTL sources"))
        self.refresh_all()
        return True

    def check_source_changes(self, *, confirmed=None):
        try:
            diff = detect_source_changes(self.project)
            old = {
                **{module.source_file: (module.source_mtime, module.source_hash)
                   for module in self.project.modules.values() if module.source_file and module.source_hash},
                **self.project.source_fingerprints,
            }
            new = diff.parse_result.file_fingerprints
            changed = [
                path for path in sorted(old.keys() | new.keys())
                if old.get(path, (None, None))[1] != new.get(path, (None, None))[1]
            ]
            if not (changed or diff.port_diffs or diff.added_modules or diff.removed_modules):
                self._log(tr("No RTL source changes"))
                return False
            details = [*changed]
            port_changes = diff.port_diffs.keys() - set(diff.added_modules) - set(diff.removed_modules)
            for label, modules in (
                ("Added modules: {names}", diff.added_modules),
                ("Removed modules: {names}", diff.removed_modules),
                ("Changed modules: {names}", sorted(port_changes)),
            ):
                if modules:
                    details.append(tr(label, names=', '.join(modules)))
            if confirmed is None:
                prompt = tr("Apply the detected changes?") + "\n\n" + "\n".join(details)
                confirmed = self._confirm("Apply RTL Source Changes", prompt)
            if confirmed:
                self._apply_parse_result(diff.parse_result)
                self._log(tr("Applied RTL source changes"))
                self.refresh_all()
            return bool(confirmed)
        except (OSError, ValueError, RuntimeError) as error:
            self._error("Check Source Changes", error)
            return False

    @property
    def click_connect_enabled(self):
        return self.click_connect_button.isChecked()

    def set_click_connect(self, enabled):
        with QSignalBlocker(self.click_connect_button):
            self.click_connect_button.setChecked(enabled)
        self._style_click_connect()
        for panel in self.signal_panels.values():
            panel.set_click_connect_enabled(enabled)
        if not enabled:
            self.clear_selection(show_status=False)

    def _style_click_connect(self):
        enabled = self.click_connect_enabled
        self.click_connect_button.setText(tr("Click Connect: ON" if enabled else "Click Connect: OFF"))
        color = self.palette_tokens.status_connected
        self.click_connect_button.setStyleSheet(f"color: {color}; border-color: {color};" if enabled else "")

    def _highlight_sources(self):
        self.output_panel.set_active_source(self.active_source)
        self.inout_panel.set_active_source(self.active_inout)

    def clear_selection(self, *, show_status=True):
        self.active_source = self.active_inout = None
        self._highlight_sources()
        if show_status:
            self.set_status(tr("Selection cleared"))

    def keyPressEvent(self, event):
        focus = QApplication.focusWidget()
        editors = (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)
        editing = isinstance(focus, editors) or (isinstance(focus, QComboBox) and focus.isEditable())
        if (
            event.key() == Qt.Key.Key_Escape and not editing
            and QApplication.activeModalWidget() is None
            and (focus is None or focus.window() is self)
        ):
            self.clear_selection()
            event.accept()
        else:
            super().keyPressEvent(event)

    def _endpoint_panel(self, ref):
        port = self.project.get_endpoint(ref)
        if port is None:
            return None
        mode = port.direction.lower()
        if ref.startswith("TOP:") and mode != "inout":
            mode = "output" if mode == "input" else "input"
        return self.signal_panels[mode]

    def inspect_endpoint(self, ref):
        self.inspected_endpoint = ref
        self.connection_detail.inspect_endpoint(self.project, ref)
        self.bottom_tabs.setCurrentWidget(self.connection_detail)

    def locate_endpoint(self, ref):
        panel = self._endpoint_panel(ref)
        if panel is not None and panel.locate_endpoint(ref):
            self.inspect_endpoint(ref)
            return True
        return False

    def select_inout_source(self, ref):
        if self._endpoint_panel(ref) is not self.inout_panel:
            return
        if not self.click_connect_enabled:
            self.set_click_connect(True)
        self.active_inout = ref
        self._highlight_sources()

    def click_endpoint(self, ref):
        self.inspect_endpoint(ref)
        if not self.click_connect_enabled:
            return None
        panel = self._endpoint_panel(ref)
        if panel is self.output_panel:
            self.active_source = ref
            self._highlight_sources()
            self.set_status(tr("Source selected: {ref}", ref=ref))
        elif panel is self.input_panel and self.active_source:
            return self.connect_endpoints(self.active_source, ref)
        elif panel is self.inout_panel:
            if self.active_inout is None or self.active_inout == ref:
                self.select_inout_source(ref)
            else:
                conn = self.connect_endpoints(self.active_inout, ref)
                if conn is not None:
                    self.active_inout = None
                    self._highlight_sources()
                return conn
        return None

    def _incoming(self, ref):
        return next((conn for conn in self.project.connections.values() if conn.destination == ref), None)

    def _confirm_connection(self, message):
        dialog = build_already_connected_dialog(self, title=tr("Already Connected"), message=message)
        return self._exec_dialog(dialog) == QMessageBox.StandardButton.Yes

    def connect_endpoints(self, src, dst, *, mapping=None, use_mapping_dialog=False, replace_existing=None):
        engine = self.project.connection_engine
        is_inout = self._endpoint_panel(src) is self.inout_panel and self._endpoint_panel(dst) is self.inout_panel
        existing = None
        old_driver = None
        messages = []
        if is_inout:
            same_net = False
            for net in self.project.nets.values():
                if dst in net.inout_members:
                    messages.append(confirm_replace_connection_message(src, dst, net.inout_members))
                    same_net = src in net.inout_members
                elif src in net.inout_members:
                    messages.append(confirm_replace_connection_message(dst, src, net.inout_members))
        elif incoming := self._incoming(dst):
            old_driver = incoming.source
            if old_driver == src:
                existing = incoming
            messages.append(confirm_replace_connection_message(src, dst, old_driver))
        if messages:
            if replace_existing is None:
                replace_existing = self._confirm_connection("\n\n".join(messages))
            if not replace_existing:
                return None
        if is_inout and same_net:
            return None
        if existing is not None and mapping is None and not use_mapping_dialog:
            return existing
        options = {"replace_existing": bool(replace_existing)}
        if mapping is None:
            validation = engine.validate(
                src, dst, ignore_connection_id=existing.conn_id if existing else None, **options,
            )
            mismatch = validation.error_code == "WIDTH_MISMATCH" and not is_inout
            if not validation.ok and not mismatch:
                self._error(validation.title, validation.message)
                return None
            if mismatch or use_mapping_dialog:
                source = self.project.get_endpoint(src)
                target = self.project.get_endpoint(dst)
                dialog = WidthMappingDialog(
                    src, dst, source.width, target.width, mismatch_mode=not use_mapping_dialog,
                    replaced_driver=old_driver, parent=self,
                )
                if self._show_dialog(dialog) != QDialog.DialogCode.Accepted:
                    return None
                mapping = dialog.selected_mapping()
        if existing is not None:
            return self.update_connection_mapping(existing.conn_id, *mapping)
        return self._edit(
            tr("Connected {src} to {dst}", src=src, dst=dst), engine.connect, src, dst, *(mapping or ()), **options,
        )

    def connect_with_mapping(self, dst, src=None):
        src = src or self.active_source
        if src is None:
            sources = [
                f"{instance.instance_name}.{port.port_name}"
                for instance in self.project.instances.values()
                for port in instance.resolved_ports
                if port.direction == PortDirection.OUTPUT and port.type_ok
            ]
            sources.extend(
                make_top_ref(port.port_name) for port in self.project.top_ports.values()
                if port.direction == PortDirection.INPUT and port.type_ok
            )
            if not sources:
                self._error("Connect with Width Mapping", tr("There are no resolved source ports."))
                return None
            src, ok = QInputDialog.getItem(
                self, tr("Connect with Width Mapping"), tr("Source endpoint"), sources, editable=False,
            )
            if not ok:
                return None
        return self.connect_endpoints(src, dst, use_mapping_dialog=True)

    def disconnect_connection(self, conn_id):
        conn = self.project.connections.get(conn_id)
        if conn:
            return self._edit(
                tr("Disconnected {src} from {dst}", src=conn.source, dst=conn.destination),
                self.project.connection_engine.disconnect, conn_id,
            )

    def disconnect_endpoints(self, refs):
        def disconnect():
            with self.project.transaction("Disconnect endpoints"):
                for ref in refs:
                    self.project.connection_engine.disconnect_endpoint(ref)

        return self._edit(tr("Disconnected {refs}", refs=", ".join(refs)), disconnect)

    def rename_net(self, net_id, new_name=None):
        if new_name is None:
            net = self.project.nets.get(net_id)
            if net is None:
                return None
            new_name, ok = QInputDialog.getText(self, tr("Rename Net"), tr("Net name"), text=net.net_name)
            if not ok:
                return None
        return self._edit(
            tr("Renamed net to {name}", name=new_name), self.project.connection_engine.rename_net, net_id, new_name,
        )

    def update_connection_mapping(self, conn_id, mapping, msb=None, lsb=None, custom_pad=""):
        return self._edit(
            tr("Updated connection width mapping"), self.project.connection_engine.update_connection_mapping,
            conn_id, mapping, msb, lsb, custom_pad,
        )

    def set_tie_off(self, ref, value=None):
        if value is None:
            dialog, edit = build_tie_off_dialog(self, ref, self.project.tie_offs.get(ref, ""))
            if self._show_dialog(dialog) != QDialog.DialogCode.Accepted:
                return None
            value = edit.text().strip()
        return self._edit(
            tr("Set tie-off on {ref} to {value}", ref=ref, value=value), self.project.connection_engine.set_tie_off,
            ref, value,
        )

    def clear_tie_off(self, ref):
        return self._edit(tr("Cleared tie-off on {ref}", ref=ref), self.project.connection_engine.clear_tie_off, ref)

    def _select_top_port(self, port):
        self.top_port_manager.refresh(self.project, select_port=port.port_name)
        self.bottom_tabs.setCurrentWidget(self.top_port_manager)
        return port

    def output_to_top_port(self, ref):
        port = self._edit(
            tr("Exported {ref} to a top port", ref=ref), self.project.connection_engine.output_to_top_port, ref,
        )
        if port:
            return self._select_top_port(port)

    def input_from_top_port(self, ref, *, replace_existing=None):
        incoming = self._incoming(ref)
        if incoming and replace_existing is None:
            replace_existing = self._confirm_connection(confirm_replace_connection_message(None, ref, incoming.source))
        if incoming and not replace_existing:
            return None
        port = self._edit(
            tr("Connected {ref} from a top input", ref=ref), self.project.connection_engine.input_from_top_port,
            ref, replace_existing=bool(replace_existing),
        )
        if port:
            return self._select_top_port(port)

    def add_top_port(self, direction="INPUT", *, port=None):
        if port is None:
            dialog = TopPortDialog(self.project, default_direction=direction, parent=self)
            if self._show_dialog(dialog) != QDialog.DialogCode.Accepted:
                return None
            port = dialog.port
        added = self._edit(tr("Added top port {name}", name=port.port_name), self.project.add_top_port, port)
        if added:
            return self._select_top_port(added)

    def edit_top_port(self, name, *, port=None):
        if port is None:
            dialog = TopPortDialog(self.project, port=name, parent=self)
            if self._show_dialog(dialog) != QDialog.DialogCode.Accepted:
                return None
            port = dialog.port
        attributes = port.to_dict()
        attributes.pop("port_name")
        edited = self._edit(
            tr("Updated top port {name}", name=name), self.project.edit_top_port, name, port.port_name, **attributes,
        )
        if edited:
            return self._select_top_port(edited)

    def remove_top_port(self, name, *, confirmed=None):
        if confirmed is None:
            confirmed = self._confirm("Remove Top Port", tr("Remove {name} and its connections?", name=name))
        if confirmed:
            return self._edit(tr("Removed top port {name}", name=name), self.project.remove_top_port, name)

    def move_top_port(self, name, offset):
        names = list(self.project.top_ports)
        if name in names:
            return self._edit(
                tr("Moved top port {name}", name=name), self.project.move_top_port, name, names.index(name) + offset,
            )

    def run_drc(self, *, show=True):
        report = self.drc_report = DrcChecker.run(self.project)
        self.drc_panel.refresh(self.project, report)
        self.step3_page.refresh(self.project, report)
        self.refresh_preview()
        if show:
            self.bottom_tabs.setCurrentWidget(self.drc_panel)
            if self.workspace_mode == "guided" and self._has_guided_content():
                self._select_guided_step(3)
        level = "ERROR" if report.error_count else "WARNING" if report.warning_count else "INFO"
        self._log(tr(
            "DRC found {errors} error(s), {warnings} warning(s), {waived} waived",
            errors=report.error_count, warnings=report.warning_count, waived=report.waived_count,
        ), level)
        self._update_badges()
        return report

    def view_rtl_source(self, file_path, line):
        self._show_dialog(RtlSourceViewerDialog(file_path, line, self))

    def waive_finding(self, finding, *, waiver=None):
        if waiver is None:
            dialog = WaiveFindingDialog(finding, self)
            if self._show_dialog(dialog) != QDialog.DialogCode.Accepted:
                return None
            waiver = dialog.waiver
        added = self._edit(tr("Waived {rule}", rule=waiver.rule_id), self.project.add_waiver, waiver)
        if added:
            self.run_drc()
        return added

    def manage_waivers(self):
        dialog = WaiversManagerDialog(self.project, self)
        self._show_dialog(dialog)
        if dialog.changed:
            self._log(tr("Updated DRC waivers"))
            self.refresh_all()
            self.run_drc()

    def _set_preview_setting(self, field, value, *, guided=False):
        if getattr(self.project.settings, field) != value:
            setattr(self.project.settings, field, value)
            self.project.dirty = True
        self._set_verilator_result(None)
        if guided:
            self.wrapper_preview.refresh(self.project, self.drc_report)
        else:
            self.step4_page.refresh(self.project, self.drc_report)
        self._update_badges()

    def _preview_force_changed(self, enabled, *, guided=False):
        self.project.settings.gui_state["preview_force"] = enabled
        check = self.wrapper_preview.force_check if guided else self.step4_page.force_check
        with QSignalBlocker(check):
            check.setChecked(enabled)
        self.refresh_preview()
        self._set_verilator_result(None)
        self._update_badges()

    def refresh_preview(self, *, show=False):
        self.wrapper_preview.refresh(self.project, self.drc_report)
        self.step4_page.refresh(self.project, self.drc_report)
        if show:
            self.bottom_tabs.setCurrentWidget(self.wrapper_preview)
            if self.workspace_mode == "guided" and self._has_guided_content():
                self._select_guided_step(4)
        return self.wrapper_preview.preview_text

    def _generation_options(self, force):
        return replace(GenerationOptions.from_project(self.project), force=force)

    def _default_output_path(self, options):
        base = self.project.path.parent if self.project.path else Path.cwd()
        root = base / self.project.settings.output_dir
        # The generator validates the top name before writing the wrapper.
        return normalize_output_path(root / Path(options.top_module_name).name, options.language)

    def _choose_wrapper_path(self, options):
        extension = ".sv" if options.language in ("sv", "systemverilog") else ".v"
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Save Wrapper As"), str(self._default_output_path(options)), f"RTL Wrapper (*{extension})",
        )
        return path

    def _generation_blocked(self):
        dialog = QMessageBox(
            QMessageBox.Icon.Warning, tr("DRC Errors Block Generation"),
            tr("DRC Errors Block Generation"), QMessageBox.StandardButton.Cancel, self,
        )
        dialog.setInformativeText(self.drc_panel.summary.text())
        preview = dialog.addButton(tr("Open Preview"), QMessageBox.ButtonRole.ActionRole)
        force = dialog.addButton(tr("Force Generate & Save..."), QMessageBox.ButtonRole.DestructiveRole)
        dialog.button(QMessageBox.StandardButton.Cancel).setText(tr("Cancel"))
        dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
        self._exec_dialog(dialog)
        if dialog.clickedButton() is preview:
            self.refresh_preview(show=True)
        elif dialog.clickedButton() is force:
            return self._save_wrapper(self.drc_report, force=True, save_as=True)
        return None

    def generate_wrapper(self, *, path=None):
        report = self.run_drc(show=False)
        if not report.passed:
            return self._generation_blocked()
        return self._save_wrapper(report, path=path)

    def save_preview(self, save_as=False, *, path=None):
        report = self.run_drc(show=False)
        force = self.wrapper_preview.force_check.isChecked()
        if not report.passed and not force:
            return self._generation_blocked()
        return self._save_wrapper(report, force=force, save_as=save_as, path=path)

    def _save_wrapper(self, report, *, force=False, save_as=False, path=None):
        options = self._generation_options(force)
        try:
            if path is None:
                path = self._choose_wrapper_path(options) if save_as else self._default_output_path(options)
            if not path:
                return None
            saved = WrapperGenerator.save(self.project, path, options, report)
        except (OSError, ValueError) as error:
            self._error("Save Wrapper", error)
            return None
        self.wrapper_preview.set_saved_path(saved)
        self.step4_page.set_saved_path(saved)
        self._log(tr("Generated wrapper {name}", name=saved.name), "WARNING" if force and not report.passed else "INFO")
        return saved

    def _set_verilator_result(self, result):
        self.wrapper_preview.set_verilator_result(result)
        self.step4_page.set_verilator_result(result)

    def run_verilator_check(self):
        code = self.refresh_preview(show=True)
        if not code:
            self._error("Verilator Check", tr("Generate a wrapper preview before running Verilator."))
            return None
        options = self._generation_options(self.wrapper_preview.force_check.isChecked())
        try:
            result = run_verilator_lint(
                self.project, code, top_module_name=options.top_module_name, language=options.language,
            )
        except (OSError, ValueError) as error:
            self._error("Verilator Check", error)
            return None
        self._set_verilator_result(result)
        if not result.passed and result.stderr.strip():
            self.project.logs.append((datetime.now(), "ERROR", result.stderr.strip()))
        self._log(result.message, "INFO" if result.passed else "ERROR" if result.available else "WARNING")
        self._update_badges()
        return result

    def export_guided_schematic(self):
        filters = {"SVG (*.svg)": ".svg", "PNG (*.png)": ".png"}
        title = tr("Export Schematic (SVG/PNG)...")
        filename, selected = QFileDialog.getSaveFileName(self, title, "schematic.svg", ";;".join(filters))
        if not filename:
            return None
        path = Path(filename)
        if path.suffix.lower() not in filters.values():
            path = path.with_suffix(filters.get(selected, ".svg"))
        canvas = self.step2_page.schematic_widget.canvas
        export = canvas.export_png if path.suffix.lower() == ".png" else canvas.export_svg
        try:
            saved = export(path)
        except (OSError, ValueError) as error:
            self._error(title, error)
            return None
        self._log(tr("Exported schematic to {name}", name=saved.name))
        return saved

    def open_schematic_preview(self):
        if self._schematic_dialog is None:
            dialog = self._schematic_dialog = SchematicDialog(parent=self)
            dialog.connect_pins_requested.connect(self.handle_schematic_connect)
            dialog.pin_selected.connect(lambda ref: self.inspect_endpoint(ref or None))
        dialog = self._schematic_dialog
        dialog.reapply_theme(self.palette_tokens)
        dialog.set_project(self.project)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def handle_schematic_connect(self, src, dst):
        return self.connect_endpoints(src, dst)

    def open_smart_wiring_dialog(self):
        dialog = SmartWiringDialog(self.project, parent=self)
        self._show_dialog(dialog)
        self._finish_smart_wiring(dialog.applied_count)
        return dialog.applied_count

    def apply_smart_wiring_plan(self, plan):
        count, errors = apply_wiring_plan(self.project, plan)
        self._finish_smart_wiring(count)
        return count, errors

    def _finish_smart_wiring(self, count):
        if count:
            self._refresh_after_batch_edit(tr("Smart Batch Connect added {count} connection(s)", count=count))

    def _refresh_after_batch_edit(self, message):
        self._set_verilator_result(None)
        self._log(message)
        self.refresh_all(check_drc=True)

    def export_table_to_path(self, path):
        target = export_connection_table(self.project, path)
        self._log(tr("Exported connection table to {name}", name=target.name))
        return target

    def import_table_from_path(self, path, *, replace_existing=False):
        report = import_connection_table(self.project, path, dry_run=False, replace_existing=replace_existing)
        if report.applied:
            self._refresh_after_batch_edit(tr("Imported connection table. {summary}", summary=report.summary()))
        return report

    def export_table(self):
        filename, selected = QFileDialog.getSaveFileName(
            self, tr("Export Connection Table"), "connections", ";;".join(_TABLE_FORMATS),
        )
        if filename:
            path = Path(filename)
            if not path.suffix:
                path = path.with_suffix(_TABLE_FORMATS.get(selected, ".csv"))
            try:
                return self.export_table_to_path(path)
            except (OSError, ValueError) as error:
                self._error("Export Connection Table", error)

    def import_table(self):
        filename, _ = QFileDialog.getOpenFileName(
            self, tr("Import Connection Table"), "", tr("Connection Tables (*.csv *.json *.yaml *.yml)"),
        )
        if not filename:
            return None
        preview = import_connection_table(self.project, filename, dry_run=True)
        buttons = QMessageBox.StandardButton
        icon = QMessageBox.Icon.Warning if preview.errors else QMessageBox.Icon.Question
        dialog = QMessageBox(icon, tr("Import Connection Table"), preview.summary(), buttons.Yes | buttons.No, self)
        dialog.button(buttons.Yes).setText(tr("Yes"))
        dialog.button(buttons.No).setText(tr("No"))
        dialog.setInformativeText(tr("Apply the valid changes?"))
        dialog.setDefaultButton(buttons.No)
        if preview.errors:
            dialog.setDetailedText("\n".join(preview.errors))
        if self._exec_dialog(dialog) != buttons.Yes:
            return None
        try:
            report = self.import_table_from_path(filename)
        except (OSError, ValueError) as error:
            self._error("Import Connection Table", error)
            return None
        if not report.applied:
            self._log(tr("No connection table changes applied. {summary}", summary=report.summary()))
        return report

    def show_quick_guide(self):
        QMessageBox.information(
            self, tr("Quick Guide"), tr(
                "Import RTL and add instances in Project Explorer.\n\n"
                "Turn on Click Connect, select an output, then click input ports to connect them. "
                "Click two inout ports to join them. Press Esc to clear the active source.\n\n"
                "Run DRC with F7 and generate the wrapper with Ctrl+G.",
            ),
        )

    def show_about(self):
        QMessageBox.about(self, tr("About RTL Integration Studio"), f"RTL Integration Studio {__version__}")
