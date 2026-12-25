import pytest


@pytest.fixture(autouse=True)
def isolated_theme_settings(tmp_path, monkeypatch):
    try:
        from PySide6.QtCore import QSettings
    except ImportError:
        yield
        return

    from rtl_studio.gui import i18n, theme

    organization = "RTLStudio"
    application = "RTL Integration Studio"
    keys = ("appearance/theme", "appearance/language")
    appearance_file = str(tmp_path / "appearance.ini")

    def native_appearance():
        settings = QSettings(organization, application)
        return [(settings.contains(key), settings.value(key)) for key in keys]

    def open_settings(org, app):
        assert (org, app) == (organization, application)
        return QSettings(appearance_file, QSettings.Format.IniFormat)

    before = native_appearance()
    monkeypatch.setattr(theme, "QSettings", open_settings)
    monkeypatch.setattr(i18n, "QSettings", open_settings)
    i18n.set_language("en")
    try:
        yield open_settings(organization, application)
    finally:
        i18n.set_language("en")
        assert native_appearance() == before
