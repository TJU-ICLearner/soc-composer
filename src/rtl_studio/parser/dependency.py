"""RTL source discovery and stable package/interface/source/header ordering."""

import re
from pathlib import Path

HEADER_SUFFIXES = frozenset({".svh", ".vh", ".h"})
RTL_SUFFIXES = HEADER_SUFFIXES | {".sv", ".v"}

_COMMENTS_AND_STRINGS = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', re.DOTALL)
_PACKAGE = re.compile(r"\bpackage\s+(?:(?:automatic|static)\s+)?[A-Za-z_][\w$]*\s*;")
# The closing keyword distinguishes definitions from generic ports and virtual interface types.
_END_INTERFACE = re.compile(r"(?<![\w$\\])endinterface(?![\w$])")


def collect_rtl_files(paths) -> list[str]:
    discovered = {}
    for value in paths:
        path = Path(value)
        candidates = sorted(path.rglob("*")) if path.is_dir() else (path,)
        for candidate in candidates:
            if candidate.suffix.lower() in RTL_SUFFIXES and candidate.is_file():
                discovered[str(candidate.resolve())] = None
    return list(discovered)


def order_files(files) -> list[str]:
    packages, interfaces, sources, headers = [], [], [], []
    for value in files:
        path = Path(value)
        try:
            contents = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            contents = ""
        code = _COMMENTS_AND_STRINGS.sub(" ", contents)
        if _PACKAGE.search(code):
            packages.append(value)
        elif _END_INTERFACE.search(code):
            interfaces.append(value)
        elif path.suffix.lower() in HEADER_SUFFIXES:
            headers.append(value)
        else:
            sources.append(value)
    return packages + interfaces + sources + headers


def project_rtl_files(settings) -> list[str]:
    """Honor explicit order and append any discovered files it omits."""
    if settings.file_order:
        ordered = collect_rtl_files(settings.file_order)
        return ordered + [path for path in collect_rtl_files(settings.rtl_files) if path not in ordered]
    return order_files(collect_rtl_files(settings.rtl_files))


def collect_source_inputs(sources):
    """Collect RTL sources and compilation options from paths and filelists."""
    from rtl_studio.parser.filelist import parse_filelist

    files, includes, defines, diagnostics = [], [], [], []
    for value in sources:
        source = Path(value)
        if not source.exists():
            raise FileNotFoundError(f"Source does not exist: {source}")
        if not source.is_dir() and source.suffix.lower() == ".f":
            filelist = parse_filelist(source)
            files.extend(filelist.rtl_files)
            files.extend(filelist.resolve_library_files())
            includes.extend(filelist.include_paths)
            defines.extend(filelist.defines)
            diagnostics.extend(filelist.warnings)
        else:
            discovered = collect_rtl_files([source])
            if not discovered:
                raise ValueError(f"No RTL sources found at {source}")
            files.extend(discovered)
    return list(dict.fromkeys(files)), {
        "include_paths": list(dict.fromkeys(includes)),
        "defines": list(dict.fromkeys(defines)),
    }, diagnostics
