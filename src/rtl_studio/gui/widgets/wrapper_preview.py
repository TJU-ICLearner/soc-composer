"""Wrapper generation preview, saved-output diff, and read-only RTL viewing."""

import re
from dataclasses import replace
from difflib import unified_diff
from pathlib import Path

from PySide6.QtCore import QRect, QSize, QSignalBlocker, Qt, Signal
from PySide6.QtGui import (
    QColor, QFontDatabase, QPainter, QPalette, QSyntaxHighlighter, QTextCharFormat,
    QTextCursor, QTextFormat, QTextOption,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.naming import VERILOG_KEYWORDS
from rtl_studio.generator.wrapper_gen import GenerationOptions, WrapperGenerator, normalize_output_path
from rtl_studio.gui.i18n_panels import tr


def _is_dark(palette, qt_palette):
    mode = getattr(palette, "mode", "")
    default = mode == "dark" if mode else qt_palette.color(QPalette.ColorRole.Base).lightness() < 128
    return getattr(palette, "is_dark", default)


class VerilogSyntaxHighlighter(QSyntaxHighlighter):
    _tokens = re.compile(
        r'(?P<comment>//.*|/\*)|(?P<string>"(?:\\.|[^"\\])*")|'
        r"(?P<range>\[\s*(?:\d+|[A-Za-z_]\w*)\s*:\s*(?:\d+|[A-Za-z_]\w*)\s*\])|"
        r"(?P<number>(?:\d[\d_]*)?'[sS]?[bBoOdDhH][ \t]*[0-9a-fA-F_xXzZ?]+|"
        r"'[01xXzZ]|\b\d[\d_]*(?:\.[\d_]+)?\b)|"
        r"(?P<port>\.[A-Za-z_][\w$]*)|(?P<word>[A-Za-z_][\w$]*)"
    )

    def __init__(self, document):
        super().__init__(document)
        self._diff = False
        self.apply_theme(None)

    def apply_theme(self, palette):
        dark = _is_dark(palette, QApplication.palette())
        defaults = {
            "keyword": ("#c792ea", "#7445a0"), "comment": ("#90a285", "#48734a"),
            "string": ("#c3e88d", "#537825"), "number": ("#f9ad79", "#98490f"),
            "range": ("#ffd580", "#805d0e"), "port": ("#82c9ff", "#1a5d99"),
            "add": ("#89d398", "#1c7439"), "remove": ("#ff929d", "#b32d3c"),
            "hunk": ("#a5b8f4", "#5364a4"),
        }
        self._formats = {}
        for token, (dark_color, light_color) in defaults.items():
            color = getattr(palette, f"syntax_{token}", dark_color if dark else light_color)
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            self._formats[token] = fmt
        self.rehighlight()

    def set_diff_mode(self, enabled):
        if self._diff != enabled:
            self._diff = enabled
            self.rehighlight()

    def highlightBlock(self, text):
        self.setCurrentBlockState(0)
        if self._diff:
            header = self.currentBlock().blockNumber() < 2 or text.startswith("@@")
            marker = "hunk" if header else {
                "+": "add", "-": "remove",
            }.get(text[:1])
            if marker:
                self.setFormat(0, self._qt_length(text), self._formats[marker])
            return

        position = 0
        in_comment = self.previousBlockState() == 1
        while position < len(text) or in_comment:
            if in_comment:
                end = text.find("*/", position)
                if end < 0:
                    self._format_span(text, position, len(text), "comment")
                    self.setCurrentBlockState(1)
                    return
                self._format_span(text, position, end + 2, "comment")
                position, in_comment = end + 2, False
                continue

            match = self._tokens.search(text, position)
            if not match:
                return
            start, position = match.span()
            token = match.lastgroup
            value = match.group()
            if value == "/*":
                end = text.find("*/", position)
                if end < 0:
                    self._format_span(text, start, len(text), "comment")
                    self.setCurrentBlockState(1)
                    return
                position = end + 2
            if token == "word":
                if value not in VERILOG_KEYWORDS:
                    continue
                token = "keyword"
            self._format_span(text, start, position, token)

    @staticmethod
    def _qt_length(text):
        return len(text.encode("utf-16-le")) // 2

    def _format_span(self, text, start, end, token):
        # QTextDocument measures offsets in UTF-16 code units.
        if text.isascii():
            self.setFormat(start, end - start, self._formats[token])
        else:
            self.setFormat(self._qt_length(text[:start]), self._qt_length(text[start:end]), self._formats[token])


class _LineNumberGutter(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.editor.line_number_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_line_numbers(event)


class CodeEditorWithLineNumbers(QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.setWordWrapMode(QTextOption.WrapMode.NoWrap)
        self.gutter = _LineNumberGutter(self)

        self.blockCountChanged.connect(self._update_gutter_width)
        self.updateRequest.connect(self._update_gutter)
        self.cursorPositionChanged.connect(self._highlight_current_line)
        self._update_gutter_width()
        self.apply_theme(None)

    def line_number_width(self):
        digits = len(str(max(1, self.blockCount())))
        return 14 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_gutter_width(self, *_):
        self.setViewportMargins(self.line_number_width(), 0, 0, 0)
        self._place_gutter()

    def _place_gutter(self):
        rect = self.contentsRect()
        self.gutter.setGeometry(QRect(rect.left(), rect.top(), self.line_number_width(), rect.height()))

    def _update_gutter(self, rect, delta):
        if delta:
            self.gutter.scroll(0, delta)
        else:
            self.gutter.update(0, rect.y(), self.gutter.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_gutter_width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_gutter()

    def paint_line_numbers(self, event):
        painter = QPainter(self.gutter)
        painter.fillRect(event.rect(), self._gutter_background)
        block = self.firstVisibleBlock()
        cursor_block = self.textCursor().blockNumber()
        while block.isValid():
            top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
            height = round(self.blockBoundingRect(block).height())
            if top > event.rect().bottom():
                break
            if block.isVisible() and top + height >= event.rect().top():
                painter.setPen(self._text_color if block.blockNumber() == cursor_block else self._gutter_text)
                rect = QRect(0, top, self.gutter.width() - 6, height)
                painter.drawText(rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                                 str(block.blockNumber() + 1))
            block = block.next()

    def _highlight_current_line(self):
        selection = QTextEdit.ExtraSelection()
        selection.format.setBackground(self._current_line)
        selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        selection.cursor = self.textCursor()
        selection.cursor.clearSelection()
        self.setExtraSelections([selection])
        self.gutter.update()

    def scroll_to_line(self, line: int):
        index = min(max(1, line), self.blockCount()) - 1
        cursor = QTextCursor(self.document().findBlockByNumber(index))
        self.setTextCursor(cursor)
        self.centerCursor()

    def apply_theme(self, palette):
        qt_palette = QApplication.palette()
        dark = _is_dark(palette, qt_palette)
        base = getattr(palette, "bg_input", "#171b22" if dark else "#ffffff")
        gutter = getattr(palette, "bg_panel_alt", "#202631" if dark else "#eef1f6")
        text = getattr(palette, "text_primary", "#e4e8f0" if dark else "#242731")
        muted = getattr(palette, "text_muted", "#a0a8b9" if dark else "#686f7d")
        current = getattr(palette, "bg_source_active", "#293241" if dark else "#e9f0fa")
        self._gutter_background = QColor(gutter)
        self._gutter_text = QColor(muted)
        self._text_color = QColor(text)
        self._current_line = QColor(current)
        self.setStyleSheet(f"QPlainTextEdit {{ background-color: {base}; color: {text}; }}")
        self._highlight_current_line()


class RtlSourceViewerDialog(QDialog):
    def __init__(self, file_path, source_line=1, parent=None):
        super().__init__(parent)
        self.file_path = Path(file_path)
        self._open_error = None
        self.resize(920, 620)
        layout = QVBoxLayout(self)
        self.editor = CodeEditorWithLineNumbers()
        self.highlighter = VerilogSyntaxHighlighter(self.editor.document())
        layout.addWidget(self.editor)
        self._buttons = buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        try:
            if self.file_path.suffix.lower() not in {".v", ".sv"}:
                raise ValueError("Choose a .v or .sv RTL source file.")
            source = self.file_path.read_text(encoding="utf-8-sig", errors="replace")
        except (OSError, ValueError) as error:
            self._open_error = str(error)
        else:
            self.editor.setPlainText(source)
        self.retranslate_ui()
        self.editor.scroll_to_line(source_line)

    def retranslate_ui(self):
        self.setWindowTitle(tr("RTL Source · {name}", name=self.file_path.name))
        self._buttons.button(QDialogButtonBox.StandardButton.Close).setText(tr("Close"))
        if self._open_error is not None:
            self.editor.setPlainText(tr(
                "Could not open {name}\n{error}", name=self.file_path.name, error=tr(self._open_error),
            ))

    def apply_theme(self, palette):
        self.editor.apply_theme(palette)
        self.highlighter.apply_theme(palette)


class WrapperPreviewWidget(QWidget):
    refresh_requested = Signal()
    schematic_requested = Signal()
    save_requested = Signal(bool)
    verilator_requested = Signal()
    top_module_changed = Signal(str)
    language_changed = Signal(str)
    force_toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._project = None
        self._report = None
        self._saved_path = None
        self._scroll_positions = {False: 0, True: 0}
        self.preview_text = ""
        self._preview_error = ""

        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.output_combo = QComboBox()
        self.output_combo.addItem("Verilog-2001 (.v)", "verilog")
        self.output_combo.addItem("SystemVerilog (.sv)", "sv")
        self.top_module_edit = QLineEdit()
        self.output_label = QLabel()
        self.top_module_label = QLabel()
        controls.addWidget(self.output_label)
        controls.addWidget(self.output_combo)
        controls.addWidget(self.top_module_label)
        controls.addWidget(self.top_module_edit)
        self.refresh_button = QPushButton()
        self.schematic_button = QPushButton()
        self.copy_button = QPushButton()
        self.save_as_button = QPushButton()
        self.save_output_button = QPushButton()
        self.verilator_button = QPushButton("▶ Verilator Check")
        self.diff_button = QPushButton("Diff")
        self.diff_button.setCheckable(True)
        for button in (
            self.refresh_button, self.schematic_button, self.copy_button, self.save_as_button,
            self.save_output_button, self.verilator_button, self.diff_button,
        ):
            controls.addWidget(button)

        status = QHBoxLayout()
        layout.addLayout(status)
        self.force_check = QCheckBox()
        self.drc_banner = QLabel()
        self.drc_banner.setWordWrap(True)
        status.addWidget(self.force_check)
        status.addWidget(self.drc_banner, 1)

        self.editor = CodeEditorWithLineNumbers()
        self.highlighter = VerilogSyntaxHighlighter(self.editor.document())
        layout.addWidget(self.editor)
        self.verilator_status = QLabel()
        layout.addWidget(self.verilator_status)

        self.refresh_button.clicked.connect(self.refresh_requested)
        self.schematic_button.clicked.connect(self.schematic_requested)
        self.copy_button.clicked.connect(lambda: QApplication.clipboard().setText(self.preview_text))
        self.save_as_button.clicked.connect(lambda: self.save_requested.emit(True))
        self.save_output_button.clicked.connect(lambda: self.save_requested.emit(False))
        self.verilator_button.clicked.connect(self.verilator_requested)
        self.diff_button.toggled.connect(self._change_diff_mode)
        self.force_check.toggled.connect(self._on_force)
        self.top_module_edit.textChanged.connect(self._on_top_module)
        self.output_combo.currentIndexChanged.connect(self._on_language)
        self.set_verilator_result(None)
        self.apply_theme(None)
        self.refresh(None)
        self.retranslate_ui()

    def retranslate_ui(self):
        for widget, text in (
            (self.output_label, "Output"), (self.top_module_label, "Top module"),
            (self.refresh_button, "Refresh"), (self.schematic_button, "Schematic Preview"),
            (self.copy_button, "Copy"), (self.save_as_button, "Save As..."),
            (self.save_output_button, "Save to Output Dir"),
            (self.force_check, "Force generate (allow saving with DRC errors)"),
        ):
            widget.setText(tr(text))
        self._update_banner()
        self._update_verilator_status()
        if self.diff_button.isChecked():
            self._render()

    @property
    def language(self) -> str:
        return self.output_combo.currentData()

    def refresh(self, project, drc_report=None):
        if self._project is not project:
            self._saved_path = None
            self._scroll_positions = {False: 0, True: 0}
            self.set_verilator_result(None)
            with QSignalBlocker(self.force_check), QSignalBlocker(self.diff_button):
                self.force_check.setChecked(False)
                self.diff_button.setChecked(False)
        self._project = project
        self._report = drc_report if drc_report is not None else DrcChecker.run(project) if project else None
        with QSignalBlocker(self.top_module_edit), QSignalBlocker(self.output_combo):
            top = project.settings.top_module_name if project else ""
            language = project.settings.wrapper_language if project else "verilog"
            self.top_module_edit.setText(top)
            self.output_combo.setCurrentIndex(1 if language in ("sv", "systemverilog") else 0)
        self._generate_preview()

    def _generate_preview(self):
        self.preview_text = ""
        self._preview_error = ""
        if self._project is not None:
            options = replace(
                GenerationOptions.from_project(self._project),
                top_module_name=self.top_module_edit.text().strip(),
                language=self.language,
                force=self.force_check.isChecked(),
            )
            try:
                self.preview_text = WrapperGenerator.preview(self._project, options, self._report)
            except ValueError as error:
                self._preview_error = str(error)
        self._render()
        self._update_banner()

    def _on_top_module(self, text):
        self.top_module_changed.emit(text.strip())
        self._generate_preview()

    def _on_language(self, _index):
        self.language_changed.emit(self.language)
        self._generate_preview()

    def _on_force(self, enabled):
        self._generate_preview()
        self.force_toggled.emit(enabled)

    def set_saved_path(self, path):
        """Remember the destination returned by the most recent successful save."""
        self._saved_path = Path(path) if path is not None else None
        if self.diff_button.isChecked():
            self._render()

    def _diff_text(self):
        if self._saved_path is not None:
            path = self._saved_path
        else:
            top = self.top_module_edit.text().strip() or self._project.settings.top_module_name
            output_dir = self._project.settings.output_dir
            base = self._project.path.parent if self._project.path else Path.cwd()
            directory = base / output_dir if output_dir else base
            path = normalize_output_path(directory / top, self.language)
        try:
            old = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return tr("No saved wrapper found at {name}.", name=path.name)
        except (OSError, UnicodeError) as error:
            return tr("Could not read {name}\n{error}", name=path.name, error=error)
        changes = unified_diff(
            old.splitlines(keepends=True), self.preview_text.splitlines(keepends=True),
            fromfile=path.name, tofile=f"{path.name} (preview)",
        )
        diff = "".join(line if line.endswith("\n") else f"{line}\n\\ No newline at end of file\n"
                       for line in changes)
        return diff or tr("No differences from the saved wrapper.")

    def _change_diff_mode(self, enabled):
        self._scroll_positions[not enabled] = self.editor.verticalScrollBar().value()
        self._render(self._scroll_positions[enabled])

    def _render(self, position=None):
        vertical = self.editor.verticalScrollBar()
        if position is None:
            position = vertical.value()
        diff = self.diff_button.isChecked()
        self.highlighter.set_diff_mode(diff)
        text = self._preview_error or self.preview_text
        if diff and self.preview_text:
            text = self._diff_text()
        if text != self.editor.toPlainText():
            self.editor.setPlainText(text)
        vertical.setValue(position)

    def _update_banner(self):
        errors = self._report.error_count if self._report is not None else 0
        warnings = self._report.warning_count if self._report is not None else 0
        if errors:
            state = "BannerError"
            text = tr("DRC found {errors} error(s) and {warnings} warning(s).", errors=errors, warnings=warnings)
        elif warnings:
            state, text = "BannerWarn", tr("DRC passed with {warnings} warning(s).", warnings=warnings)
        elif self._report is not None:
            state, text = "BannerOk", tr("DRC passed.")
        else:
            state, text = "BannerOk", ""
        self.drc_banner.setObjectName(state)
        self.drc_banner.setText(text)
        self.drc_banner.setVisible(bool(text))
        color, background = self._banner_colors[state]
        self.drc_banner.setStyleSheet(
            f"color: {color}; background-color: {background}; border: 1px solid {color}; "
            "border-radius: 4px; padding: 3px 7px; font-weight: bold;"
        )
        has_preview = bool(self.preview_text)
        can_save = has_preview and (not errors or self.force_check.isChecked())
        for button in (self.save_as_button, self.save_output_button):
            button.setEnabled(can_save)
        for button in (self.copy_button, self.verilator_button, self.diff_button):
            button.setEnabled(has_preview)

    def set_verilator_result(self, result):
        self._verilator_result = result
        self._update_verilator_status()

    def _update_verilator_status(self):
        result = self._verilator_result
        if result is None:
            status = tr("not run")
        elif not result.available:
            status = tr("not installed")
        else:
            status = "PASSED" if result.passed else "FAILED"
        self.verilator_status.setText(tr("Verilator: {status}", status=status))
        self.verilator_status.setToolTip(result.message if result is not None else "")

    def apply_theme(self, palette):
        dark = _is_dark(palette, QApplication.palette())
        self._banner_colors = {
            "BannerOk": (
                getattr(palette, "status_connected", "#7cd89a" if dark else "#22834b"),
                getattr(palette, "banner_ok_bg", "#163527" if dark else "#e7f6eb"),
            ),
            "BannerWarn": (
                getattr(palette, "status_warning", "#f5c16c" if dark else "#895411"),
                getattr(palette, "banner_warn_bg", "#352a18" if dark else "#fff2d9"),
            ),
            "BannerError": (
                getattr(palette, "status_error", "#ff98a0" if dark else "#b32d3c"),
                getattr(palette, "banner_error_bg", "#402027" if dark else "#fde8e8"),
            ),
        }
        self.editor.apply_theme(palette)
        self.highlighter.apply_theme(palette)
        self._update_banner()
