"""Entry points for starting or reopening an RTL integration project."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from rtl_studio.gui.theme import ThemePalette, current_palette

from . import _local_file_paths
from .i18n_guided import tr

_DROP_SUFFIXES = frozenset({".f", ".sv", ".v", ".rtlis", ".ldrit"})


class WelcomeView(QWidget):
    import_ip_filelist_requested = Signal()
    import_ip_folder_requested = Signal()
    import_rtl_files_requested = Signal()
    reverse_import_requested = Signal()
    open_project_requested = Signal()
    open_example_requested = Signal()
    files_dropped = Signal(list)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("guidedWelcome")
        self.setAcceptDrops(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 28, 28, 28)
        layout.addStretch()
        content = QWidget()
        content.setMaximumWidth(760)
        layout.addWidget(content, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)

        self.title_label = QLabel("RTL Integration Studio")
        self.title_label.setObjectName("welcomeTitle")
        self.subtitle_label = QLabel(wordWrap=True)
        self.subtitle_label.setObjectName("welcomeSubtitle")
        column.addWidget(self.title_label)
        column.addWidget(self.subtitle_label)
        column.addSpacing(14)

        self.import_ip_button = QPushButton()
        self.import_folder_button = QPushButton()
        self.import_rtl_button = QPushButton()
        self.reverse_import_button = QPushButton()
        self.open_project_button = QPushButton()
        self.open_example_button = QPushButton()
        self.import_ip_button.setObjectName("welcomeImportIp")
        self._actions = (
            (self.import_ip_button, "Import IP Filelist (.f)...", self.import_ip_filelist_requested),
            (self.reverse_import_button, "Reverse-Import Existing Wrapper", self.reverse_import_requested),
            (self.open_project_button, "Open Project (.rtlis / .ldrit)", self.open_project_requested),
            (self.open_example_button, "Load Acceptance Example", self.open_example_requested),
            (self.import_folder_button, "Import IP Folder...", self.import_ip_folder_requested),
            (self.import_rtl_button, "Import RTL Files...", self.import_rtl_files_requested),
        )
        grid = QGridLayout()
        grid.setSpacing(12)
        for index, (button, _, signal) in enumerate(self._actions):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(signal.emit)
            grid.addWidget(button, index // 2, index % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        column.addLayout(grid)

        self.drop_hint = QLabel(wordWrap=True)
        self.drop_hint.setObjectName("welcomeDropHint")
        column.addWidget(self.drop_hint)
        self.apply_theme(current_palette())
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.subtitle_label.setText(tr(
            "Import IPs via filelist.f or RTL, inspect Hierarchy, wire IP-to-IP buses on Schematic, and generate clean verified Wrappers."
        ))
        for button, label, _ in self._actions:
            button.setText(tr(label))
        self.drop_hint.setText(tr("Drop a filelist.f, RTL file, or .rtlis project here"))

    def apply_theme(self, palette: ThemePalette) -> None:
        p = palette
        self.setStyleSheet(f"""
            #guidedWelcome {{ background: {p.bg_window}; }}
            #welcomeTitle {{ color: {p.text_primary}; font-size: 34px; font-weight: 700; }}
            #welcomeSubtitle {{ color: {p.text_secondary}; font-size: 15px; }}
            #welcomeDropHint {{ color: {p.text_muted}; padding-top: 6px; }}
            #guidedWelcome QPushButton {{
                color: {p.text_primary}; background: {p.bg_panel}; border: 1px solid {p.border};
                border-radius: 9px; padding: 12px 18px; min-height: 54px;
                font-size: 14px; font-weight: 600; text-align: left;
            }}
            #guidedWelcome #welcomeImportIp {{ background: {p.bg_source_active}; border-color: {p.accent}; }}
            #guidedWelcome QPushButton:hover, #guidedWelcome QPushButton:focus {{
                background: {p.bg_header}; border-color: {p.accent};
            }}
            #guidedWelcome QPushButton:pressed {{ background: {p.bg_selected}; }}
        """)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if _local_file_paths(event.mimeData(), _DROP_SUFFIXES):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = _local_file_paths(event.mimeData(), _DROP_SUFFIXES)
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)
        else:
            event.ignore()
