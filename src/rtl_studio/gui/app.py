"""Launch the optional Qt workbench."""

from PySide6.QtWidgets import QApplication

from rtl_studio.gui import theme
from rtl_studio.gui.main_window import MainWindow


def launch_gui(project_path: str | None = None, *, open_example: bool = False) -> int:
    if project_path is not None and open_example:
        raise ValueError("Specify a project path or --example")
    app = QApplication.instance() or QApplication(["rtl-studio"])
    app.setApplicationName("RTL Integration Studio")
    window = MainWindow(theme_mode=theme.load_saved_theme())
    if project_path is not None:
        window.open_project(project_path, show_errors=False)
    elif open_example:
        window.open_example(show_errors=False)
    window.show()
    return app.exec()
