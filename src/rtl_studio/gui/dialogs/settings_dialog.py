"""Edit wrapper generation and RTL preprocessing settings."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from rtl_studio.core.naming import is_valid_identifier
from rtl_studio.core.project import Project
from rtl_studio.gui.i18n import tr


_RTL_CONFIG_FIELDS = ("include_paths", "defines", "file_order")
_PATH_ROLE = Qt.ItemDataRole.UserRole


class ProjectSettingsDialog(QDialog):
    def __init__(self, project: Project, parent: QWidget | None = None):
        super().__init__(parent)
        self.resize(720, 560)
        settings = project.settings
        self._original_rtl_config = {field: list(getattr(settings, field)) for field in _RTL_CONFIG_FIELDS}
        self._original_order = project.ordered_rtl_files()
        self._generator_options = dict(settings.generator_options)
        self._wrapper_language = settings.wrapper_language

        self.tabs = QTabWidget()
        self.tabs.addTab(self._general_tab(settings), "")
        self.tabs.addTab(self._rtl_tab(settings), "")
        self.tabs.addTab(self._file_order_tab(), "")
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primaryButton")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs)
        layout.addWidget(self.buttons)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(tr("Project Settings"))
        for index, title in enumerate(("General", "RTL && Preprocessor", "File Order")):
            self.tabs.setTabText(index, tr(title))
        for widget, label in (
            (self.top_module_label, "Top module name"),
            (self.output_dir_label, "Output directory"),
            (self.wrapper_language_label, "Wrapper language"),
            (self.browse_button, "Browse..."),
            (self.ansi_style_check, "Use ANSI-style port declarations"),
            (self.emit_header_check, "Emit wrapper header"),
            (self.include_drc_status_check, "Include DRC status"),
            (self.include_label, "Include directories"),
            (self.defines_label, "Defines"),
            (self.add_directory_button, "Add Directory..."),
            (self.remove_directory_button, "Remove Selected"),
            (self.add_define_button, "Add Define"),
            (self.remove_define_button, "Remove Selected"),
            (self.move_up_button, "Move Up"),
            (self.move_down_button, "Move Down"),
            (self.buttons.button(QDialogButtonBox.StandardButton.Ok), "OK"),
            (self.buttons.button(QDialogButtonBox.StandardButton.Cancel), "Cancel"),
        ):
            widget.setText(tr(label))
        self.rtl_count_label.setText(tr("{count} RTL files", count=len(self._original_order)))

    def _general_tab(self, settings):
        self.top_module_name_edit = QLineEdit(settings.top_module_name)
        self.output_dir_edit = QLineEdit(settings.output_dir)
        self.browse_button = QPushButton()
        self.browse_button.clicked.connect(self._browse_output_dir)
        output = QHBoxLayout()
        output.addWidget(self.output_dir_edit)
        output.addWidget(self.browse_button)
        self.wrapper_language_combo = QComboBox()
        self.wrapper_language_combo.addItem("Verilog-2001 (.v)", "verilog")
        self.wrapper_language_combo.addItem("SystemVerilog (.sv)", "systemverilog")
        if settings.wrapper_language in ("sv", "systemverilog"):
            self.wrapper_language_combo.setCurrentIndex(1)
        self.ansi_style_check = QCheckBox()
        self.ansi_style_check.setChecked(settings.ansi_style)
        self.emit_header_check = QCheckBox()
        self.emit_header_check.setChecked(settings.generator_options.get("emit_header", True))
        self.include_drc_status_check = QCheckBox()
        self.include_drc_status_check.setChecked(settings.generator_options.get("include_drc_status", True))

        page = QWidget()
        form = QFormLayout(page)
        self.top_module_label = QLabel()
        self.top_module_label.setBuddy(self.top_module_name_edit)
        self.output_dir_label = QLabel()
        self.output_dir_label.setBuddy(self.output_dir_edit)
        self.wrapper_language_label = QLabel()
        self.wrapper_language_label.setBuddy(self.wrapper_language_combo)
        form.addRow(self.top_module_label, self.top_module_name_edit)
        form.addRow(self.output_dir_label, output)
        form.addRow(self.wrapper_language_label, self.wrapper_language_combo)
        form.addRow(self.ansi_style_check)
        form.addRow(self.emit_header_check)
        form.addRow(self.include_drc_status_check)
        return page

    def _rtl_tab(self, settings):
        self.include_paths_list = QListWidget()
        self.include_paths_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.include_paths_list.addItems(settings.include_paths)
        self.add_directory_button = QPushButton()
        self.add_directory_button.clicked.connect(self._add_include_directory)
        self.remove_directory_button = QPushButton()
        self.remove_directory_button.clicked.connect(lambda: self._remove_selected(self.include_paths_list))

        self.defines_list = QListWidget()
        self.defines_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        for define in settings.defines:
            self._append_define(define)
        self.defines_list.itemChanged.connect(self._remove_duplicate_define)
        self.add_define_button = QPushButton()
        self.add_define_button.clicked.connect(self._add_define)
        self.remove_define_button = QPushButton()
        self.remove_define_button.clicked.connect(lambda: self._remove_selected(self.defines_list))

        page = QWidget()
        layout = QVBoxLayout(page)
        self.include_label = QLabel()
        self.defines_label = QLabel()
        for label, list_widget, add, remove in (
            (self.include_label, self.include_paths_list, self.add_directory_button, self.remove_directory_button),
            (self.defines_label, self.defines_list, self.add_define_button, self.remove_define_button),
        ):
            label.setBuddy(list_widget)
            layout.addWidget(label)
            layout.addWidget(list_widget)
            actions = QHBoxLayout()
            actions.addWidget(add)
            actions.addWidget(remove)
            actions.addStretch()
            layout.addLayout(actions)
        self.rtl_count_label = QLabel()
        layout.addWidget(self.rtl_count_label)
        return page

    def _file_order_tab(self):
        self.file_order_list = QListWidget()
        for path in self._original_order:
            item = QListWidgetItem(f"{Path(path).name} — {path}", self.file_order_list)
            item.setData(_PATH_ROLE, path)
            item.setToolTip(path)

        self.move_up_button = QPushButton()
        self.move_up_button.clicked.connect(lambda: self._move_file(-1))
        self.move_down_button = QPushButton()
        self.move_down_button.clicked.connect(lambda: self._move_file(1))
        actions = QHBoxLayout()
        actions.addWidget(self.move_up_button)
        actions.addWidget(self.move_down_button)
        actions.addStretch()

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(self.file_order_list)
        layout.addLayout(actions)
        self.file_order_list.currentRowChanged.connect(self._update_order_buttons)
        self._update_order_buttons(self.file_order_list.currentRow())
        return page

    def _browse_output_dir(self):
        path = QFileDialog.getExistingDirectory(self, tr("Select Output Directory"), self.output_dir_edit.text())
        if path:
            self.output_dir_edit.setText(path)

    def _add_include_directory(self):
        path = QFileDialog.getExistingDirectory(self, tr("Select Include Directory"))
        if path:
            directory = Path(path).resolve()
            paths = self._list_text(self.include_paths_list)
            if all(Path(existing).resolve() != directory for existing in paths):
                self.include_paths_list.addItem(str(directory))

    def _append_define(self, text):
        item = QListWidgetItem(text)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        self.defines_list.addItem(item)
        return item

    def _add_define(self):
        item = self._append_define("")
        self.defines_list.setCurrentItem(item)
        self.defines_list.editItem(item)

    def _remove_duplicate_define(self, item):
        text = item.text().strip()
        row = self.defines_list.row(item)
        if text and any(
            index != row and self.defines_list.item(index).text().strip() == text
            for index in range(self.defines_list.count())
        ):
            self.defines_list.takeItem(row)

    @staticmethod
    def _remove_selected(list_widget):
        for item in list_widget.selectedItems():
            list_widget.takeItem(list_widget.row(item))

    def _update_order_buttons(self, row):
        self.move_up_button.setEnabled(row > 0)
        self.move_down_button.setEnabled(0 <= row < self.file_order_list.count() - 1)

    def _move_file(self, offset):
        row = self.file_order_list.currentRow()
        target = row + offset
        if row >= 0 and 0 <= target < self.file_order_list.count():
            item = self.file_order_list.takeItem(row)
            self.file_order_list.insertItem(target, item)
            self.file_order_list.setCurrentRow(target)
            self._update_order_buttons(target)

    @staticmethod
    def _list_text(list_widget):
        return [list_widget.item(row).text() for row in range(list_widget.count())]

    def settings_values(self) -> dict:
        order = [self.file_order_list.item(row).data(_PATH_ROLE) for row in range(self.file_order_list.count())]
        if order == self._original_order:
            order = list(self._original_rtl_config["file_order"])
        language = self.wrapper_language_combo.currentData()
        if language == "systemverilog" and self._wrapper_language == "sv":
            language = "sv"
        generator_options = dict(self._generator_options)
        for key, checkbox in (
            ("emit_header", self.emit_header_check),
            ("include_drc_status", self.include_drc_status_check),
        ):
            if checkbox.isChecked() != generator_options.get(key, True):
                generator_options[key] = checkbox.isChecked()
        defines = (text.strip() for text in self._list_text(self.defines_list))
        return {
            "top_module_name": self.top_module_name_edit.text().strip(),
            "output_dir": self.output_dir_edit.text(),
            "wrapper_language": language,
            "ansi_style": self.ansi_style_check.isChecked(),
            "generator_options": generator_options,
            "include_paths": list(dict.fromkeys(self._list_text(self.include_paths_list))),
            "defines": list(dict.fromkeys(filter(None, defines))),
            "file_order": order,
        }

    @property
    def rtl_config_changed(self) -> bool:
        values = self.settings_values()
        return any(values[field] != previous for field, previous in self._original_rtl_config.items())

    def apply_to_project(self, project: Project) -> bool:
        values = self.settings_values()
        if not is_valid_identifier(values["top_module_name"]):
            raise ValueError(tr("Enter a valid Verilog identifier for the top module name."))
        settings = project.settings
        changed_fields = {field: value for field, value in values.items() if getattr(settings, field) != value}
        for field, value in changed_fields.items():
            setattr(settings, field, value)
        if changed_fields:
            project.dirty = True
        return any(field in changed_fields for field in _RTL_CONFIG_FIELDS)

    def accept(self) -> None:
        if not is_valid_identifier(self.top_module_name_edit.text().strip()):
            QMessageBox.warning(self, tr("Invalid top module name"), tr("Enter a valid Verilog identifier."))
            self.tabs.setCurrentIndex(0)
            self.top_module_name_edit.setFocus()
            return
        super().accept()
