"""Semantic colors and shared styling for the Qt frontend."""

from dataclasses import dataclass

from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class ThemePalette:
    mode: str
    bg_window: str
    bg_panel: str
    bg_panel_alt: str
    bg_input: str
    bg_header: str
    bg_source_active: str
    bg_selected: str
    bg_group: str
    border: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    status_connected: str
    status_warning: str
    status_error: str
    status_tied: str
    status_stale: str
    status_inout: str
    banner_ok_bg: str
    banner_warn_bg: str
    banner_error_bg: str


DARK_PALETTE = ThemePalette(
    mode="dark",
    bg_window="#0b1017",
    bg_panel="#111827",
    bg_panel_alt="#172132",
    bg_input="#0e1624",
    bg_header="#1b2739",
    bg_source_active="#173050",
    bg_selected="#23466f",
    bg_group="#151f2d",
    border="#334155",
    text_primary="#f1f5f9",
    text_secondary="#cbd5e1",
    text_muted="#94a3b8",
    accent="#3b82f6",
    accent_hover="#60a5fa",
    status_connected="#22c55e",
    status_warning="#f59e0b",
    status_error="#ef4444",
    status_tied="#60a5fa",
    status_stale="#fb7185",
    status_inout="#c084fc",
    banner_ok_bg="#102d24",
    banner_warn_bg="#332711",
    banner_error_bg="#361e25",
)

LIGHT_PALETTE = ThemePalette(
    mode="light",
    bg_window="#f3f5f8",
    bg_panel="#ffffff",
    bg_panel_alt="#f7f9fc",
    bg_input="#ffffff",
    bg_header="#e8eef6",
    bg_source_active="#e0edff",
    bg_selected="#d4e5ff",
    bg_group="#edf1f7",
    border="#c7d2e0",
    text_primary="#172235",
    text_secondary="#384963",
    text_muted="#53647c",
    accent="#2563eb",
    accent_hover="#1d4ed8",
    status_connected="#15803d",
    status_warning="#b45309",
    status_error="#dc2626",
    status_tied="#1d4ed8",
    status_stale="#be123c",
    status_inout="#7e22ce",
    banner_ok_bg="#e7f6eb",
    banner_warn_bg="#fff2d9",
    banner_error_bg="#fde8e8",
)

_active_palette = DARK_PALETTE
_THEME_KEY = "appearance/theme"


def get_palette(mode: str = "dark") -> ThemePalette:
    return LIGHT_PALETTE if mode == "light" else DARK_PALETTE


def current_palette() -> ThemePalette:
    return _active_palette


def build_stylesheet(palette: ThemePalette) -> str:
    p = palette
    on_accent = p.bg_window if p.mode == "dark" else "#ffffff"
    return f"""
        QMainWindow, QDialog {{
            background: {p.bg_window};
            color: {p.text_primary};
        }}
        QSplitter::handle {{ background: {p.border}; }}
        QSplitter::handle:hover {{ background: {p.accent}; }}
        QTreeWidget, QTableWidget, QListWidget {{
            background: {p.bg_panel};
            alternate-background-color: {p.bg_panel_alt};
            border: 1px solid {p.border};
            gridline-color: {p.border};
            selection-background-color: {p.bg_selected};
            selection-color: {p.text_primary};
        }}
        QHeaderView::section {{
            background: {p.bg_header};
            color: {p.text_secondary};
            border: 0;
            border-bottom: 1px solid {p.border};
            padding: 5px 8px;
            font-weight: 600;
        }}
        QTreeWidget::item {{ min-height: 22px; }}
        QTreeWidget::item:hover:!selected {{ background: {p.bg_panel_alt}; }}
        QTabWidget::pane {{
            background: {p.bg_panel};
            border: 1px solid {p.border};
        }}
        QTabBar::tab {{
            background: {p.bg_panel_alt};
            color: {p.text_secondary};
            border: 1px solid {p.border};
            padding: 7px 12px;
        }}
        QTabBar::tab:selected {{
            background: {p.bg_panel};
            color: {p.text_primary};
            border-bottom: 2px solid {p.accent};
        }}
        QLineEdit, QComboBox {{
            background: {p.bg_input};
            color: {p.text_primary};
            border: 1px solid {p.border};
            border-radius: 4px;
            padding: 5px 8px;
        }}
        QLineEdit:focus, QComboBox:focus {{ border-color: {p.accent}; }}
        QLineEdit:disabled, QComboBox:disabled {{
            background: {p.bg_panel_alt};
            color: {p.text_muted};
        }}
        QPushButton {{
            background: {p.bg_panel_alt};
            color: {p.text_primary};
            border: 1px solid {p.border};
            border-radius: 4px;
            padding: 5px 10px;
        }}
        QPushButton:hover {{ background: {p.bg_header}; }}
        QPushButton:pressed {{ background: {p.bg_selected}; }}
        QPushButton:focus {{ border-color: {p.accent}; }}
        QPushButton#primaryButton:enabled {{
            background: {p.accent};
            color: {on_accent};
            border-color: {p.accent};
            font-weight: 600;
        }}
        QPushButton#primaryButton:enabled:hover {{ background: {p.accent_hover}; }}
        QPushButton#dangerButton:enabled {{
            color: {p.status_error};
            border-color: {p.status_error};
        }}
        QPushButton#dangerButton:enabled:hover {{ background: {p.banner_error_bg}; }}
        QPushButton#clickConnectOn {{
            background: {p.bg_source_active};
            border-color: {p.accent};
        }}
        QPushButton:disabled {{ background: {p.bg_panel}; color: {p.text_muted}; }}
        #drcBadgePass, #bannerOk {{
            color: {p.status_connected};
            background: {p.banner_ok_bg};
            border: 1px solid {p.status_connected};
            border-radius: 4px;
            padding: 3px 7px;
        }}
        #drcBadgeWarn, #bannerWarn {{
            color: {p.status_warning};
            background: {p.banner_warn_bg};
            border: 1px solid {p.status_warning};
            border-radius: 4px;
            padding: 3px 7px;
        }}
        #drcBadgeError, #bannerError {{
            color: {p.status_error};
            background: {p.banner_error_bg};
            border: 1px solid {p.status_error};
            border-radius: 4px;
            padding: 3px 7px;
        }}
        #projectExplorerTitle {{ color: {p.text_primary}; font-weight: 700; }}
        #projectExplorerCount {{ color: {p.text_muted}; }}
    """


def apply_theme(app: QApplication, mode: str = "dark") -> ThemePalette:
    global _active_palette
    palette = get_palette(mode)
    app.setStyle("Fusion")
    colors = QPalette()
    for role, color in (
        (QPalette.ColorRole.Window, palette.bg_window),
        (QPalette.ColorRole.WindowText, palette.text_primary),
        (QPalette.ColorRole.Base, palette.bg_input),
        (QPalette.ColorRole.AlternateBase, palette.bg_panel_alt),
        (QPalette.ColorRole.Text, palette.text_primary),
        (QPalette.ColorRole.Button, palette.bg_panel_alt),
        (QPalette.ColorRole.ButtonText, palette.text_primary),
        (QPalette.ColorRole.ToolTipBase, palette.bg_header),
        (QPalette.ColorRole.ToolTipText, palette.text_primary),
        (QPalette.ColorRole.Highlight, palette.bg_selected),
        (QPalette.ColorRole.HighlightedText, palette.text_primary),
        (QPalette.ColorRole.Link, palette.accent),
        (QPalette.ColorRole.PlaceholderText, palette.text_muted),
    ):
        colors.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        colors.setColor(QPalette.ColorGroup.Disabled, role, QColor(palette.text_muted))
    _active_palette = palette
    app.setPalette(colors)
    app.setStyleSheet(build_stylesheet(palette))
    return palette


def load_saved_theme() -> str:
    settings = QSettings("RTLStudio", "RTL Integration Studio")
    return get_palette(settings.value(_THEME_KEY, "dark", type=str)).mode


def save_theme(mode: str) -> None:
    settings = QSettings("RTLStudio", "RTL Integration Studio")
    settings.setValue(_THEME_KEY, get_palette(mode).mode)
    settings.sync()
