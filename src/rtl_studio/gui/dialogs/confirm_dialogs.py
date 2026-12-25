"""Dialog factories for connection changes."""

from collections.abc import Iterable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLineEdit, QMessageBox

from rtl_studio.gui.i18n_signals import tr


def build_already_connected_dialog(parent, *, title: str, message: str) -> QMessageBox:
    dialog = QMessageBox(
        QMessageBox.Icon.Warning, "", message,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, parent,
    )
    # QMessageBox's title setter can discard titles on platforms that hide them.
    QDialog.setWindowTitle(dialog, tr(title))
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setDefaultButton(QMessageBox.StandardButton.No)
    dialog.setEscapeButton(QMessageBox.StandardButton.No)
    return dialog


def confirm_replace_connection_message(
    src_ref: str | None, dst_ref: str, existing_src: str | Iterable[str],
) -> str:
    """Use None for a new top input, or pass current inout members as an iterable."""
    if not isinstance(existing_src, str):
        members = ", ".join(existing_src)
        return tr(
            "'{dst}' belongs to an inout net with members {members}. Connect it to '{src}'?",
            dst=dst_ref, members=members, src=src_ref,
        )
    if src_ref == existing_src:
        return tr("'{src}' already drives '{dst}'. Reconnect these endpoints?", src=src_ref, dst=dst_ref)
    new_driver = f"'{src_ref}'" if src_ref is not None else tr("a new top input port")
    return tr(
        "'{dst}' is already driven by '{existing}'. Replace that driver with {driver}?",
        dst=dst_ref, existing=existing_src, driver=new_driver,
    )


def build_tie_off_dialog(parent, ref: str, current_value: str = "") -> tuple[QDialog, QLineEdit]:
    dialog = QDialog(parent)
    dialog.setWindowTitle(tr("Set Tie-off for {ref}", ref=ref))
    value_edit = QLineEdit(current_value or "1'b0")
    value_edit.selectAll()
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
    )
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("OK"))
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Cancel"))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout = QFormLayout(dialog)
    layout.addRow(tr("Tie-off expression"), value_edit)
    layout.addRow(buttons)
    value_edit.setFocus()
    return dialog, value_edit
