"""Views for the guided RTL integration workflow."""

from pathlib import Path

from PySide6.QtCore import QMimeData


def _local_file_paths(mime_data: QMimeData, suffixes: frozenset[str]) -> list[str]:
    paths = (url.toLocalFile() for url in mime_data.urls() if url.isLocalFile())
    return list(dict.fromkeys(path for path in paths if Path(path).suffix.lower() in suffixes or Path(path).is_dir()))
