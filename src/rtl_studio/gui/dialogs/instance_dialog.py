"""Create an instance or edit an existing instance's parameter overrides."""

from collections import Counter

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from rtl_studio.core.models import InstanceDefinition, PortDirection
from rtl_studio.core.naming import is_scope_name_available, is_valid_identifier, suggest_instance_name
from rtl_studio.core.project import Project
from rtl_studio.gui.i18n import tr


class InstanceDialog(QDialog):
    def __init__(
        self,
        project: Project,
        parent: QWidget | None = None,
        *,
        mode: str = "add",
        initial_module: str | None = None,
        instance: InstanceDefinition | str | None = None,
        available_modules: set[str] | None = None,
    ):
        super().__init__(parent)
        if mode not in ("add", "edit"):
            raise ValueError(f"Unknown instance dialog mode: {mode!r}")
        self._project = project
        self._editing = mode == "edit"
        self._instance = project.instances[instance] if isinstance(instance, str) else instance
        if self._editing and self._instance is None:
            raise ValueError("Edit mode requires an instance")
        self._name_edited = False
        self.resize(560, 410)

        self.module_combo = QComboBox()
        self.module_combo.addItems(sorted(project.modules if available_modules is None else available_modules))
        self.instance_name_edit = QLineEdit()
        self.instance_name_edit.textEdited.connect(self._mark_name_edited)
        if self._editing:
            initial_module = self._instance.module_name
            if self.module_combo.findText(initial_module) == -1:
                self.module_combo.addItem(initial_module)
            self.module_combo.setEnabled(False)
            self.instance_name_edit.setText(self._instance.instance_name)
            self.instance_name_edit.setEnabled(False)
        if initial_module and self.module_combo.findText(initial_module) >= 0:
            self.module_combo.setCurrentText(initial_module)

        form = QFormLayout()
        self.module_label = QLabel()
        self.module_label.setBuddy(self.module_combo)
        self.name_label = QLabel()
        self.name_label.setBuddy(self.instance_name_edit)
        form.addRow(self.module_label, self.module_combo)
        form.addRow(self.name_label, self.instance_name_edit)
        self.summary_label = QLabel()
        self.summary_label.setWordWrap(True)
        self.overrides_label = QLabel()
        self.hint_label = QLabel()
        self.hint_label.setWordWrap(True)

        self.params_table = QTableWidget(0, 3)
        self.params_table.verticalHeader().hide()
        self.params_table.setAlternatingRowColors(True)
        self.params_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.accept_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.accept_button.setObjectName("primaryButton")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.overrides_label)
        layout.addWidget(self.params_table)
        layout.addWidget(self.hint_label)
        layout.addWidget(buttons)
        self.module_combo.currentTextChanged.connect(self._update_module)
        self._update_module(self.selected_module())
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(tr("Edit Instance Parameters" if self._editing else "Add Instance"))
        self.module_label.setText(tr("Module"))
        self.name_label.setText(tr("Instance name"))
        self.overrides_label.setText(tr("Parameter overrides"))
        self.params_table.setHorizontalHeaderLabels([tr("Parameter"), tr("Default"), tr("Override")])
        self.hint_label.setText(tr(
            "Leave Override empty to keep the default value. Expressions such as 64 or 8*2 are allowed."
        ))
        self.accept_button.setText(tr("Apply Parameters" if self._editing else "Create Instance"))
        self.cancel_button.setText(tr("Cancel"))
        self._update_summary()

    def _update_summary(self):
        template = "{ports} ports · {inputs} input · {outputs} output · {inouts} inout · {parameters} parameter"
        if self._summary_counts["parameters"] != 1:
            template += "s"
        self.summary_label.setText(tr(template, **self._summary_counts))

    def _mark_name_edited(self, _text):
        self._name_edited = True

    def _update_module(self, module_name: str):
        module = self._project.modules.get(module_name)
        parameters = module.parameters if module is not None else []
        ports = module.ports if module is not None else []
        if module is None and self._editing:
            ports = self._instance.resolved_ports
        directions = Counter(port.direction for port in ports)
        self._summary_counts = {
            "ports": len(ports),
            "inputs": directions[PortDirection.INPUT],
            "outputs": directions[PortDirection.OUTPUT],
            "inouts": directions[PortDirection.INOUT],
            "parameters": len(parameters),
        }
        self._update_summary()
        if not self._editing and not self._name_edited:
            self.instance_name_edit.setText(suggest_instance_name(self._project, module_name) if module else "")
        self.accept_button.setEnabled(module is not None or self._editing)

        overrides = self._instance.parameter_overrides if self._editing else {}
        defaults = {parameter.name: parameter.default_value for parameter in parameters}
        # Keep overrides visible when a source sync removes or renames a parameter.
        names = dict.fromkeys((*defaults, *overrides))
        self.params_table.setRowCount(len(names))
        for row, name in enumerate(names):
            for column, value in enumerate((name, defaults.get(name, ""), overrides.get(name, ""))):
                item = QTableWidgetItem(value)
                if column < 2:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.params_table.setItem(row, column, item)

    def selected_module(self) -> str:
        return self.module_combo.currentText()

    def instance_name(self) -> str:
        return self.instance_name_edit.text().strip()

    def parameter_overrides(self) -> dict[str, str]:
        overrides = {}
        for row in range(self.params_table.rowCount()):
            value = self.params_table.item(row, 2).text().strip()
            if value:
                overrides[self.params_table.item(row, 0).text()] = value
        return overrides

    def accept(self) -> None:
        if not self._editing:
            name = self.instance_name()
            if self.selected_module() not in self._project.modules:
                QMessageBox.warning(self, tr("Invalid instance"), tr("Select a module to instantiate."))
                return
            if not is_valid_identifier(name):
                QMessageBox.warning(self, tr("Invalid instance name"), tr("Enter a valid Verilog identifier."))
                return
            if not is_scope_name_available(self._project, name):
                QMessageBox.warning(
                    self, tr("Instance name in use"), tr("Choose a name that is unique in the wrapper scope."),
                )
                return
        super().accept()
