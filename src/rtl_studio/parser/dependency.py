"""RTL source discovery and stable package/interface/source/header ordering."""

import re
from os import walk
from pathlib import Path

HEADER_SUFFIXES = frozenset({".svh", ".vh"})
RTL_SUFFIXES = HEADER_SUFFIXES | {".sv", ".v"}
PRUNED_DIRECTORIES = frozenset({".git", "node_modules", ".venv", "out", "build", "sim", "__pycache__"})

_COMMENTS_AND_STRINGS = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', re.DOTALL)
_PACKAGE = re.compile(r"\bpackage\s+(?:(?:automatic|static)\s+)?([A-Za-z_][\w$]*)\s*;")
_PACKAGE_REFERENCE = re.compile(r"\b([A-Za-z_][\w$]*)\s*::")
# The closing keyword distinguishes definitions from generic ports and virtual interface types.
_END_INTERFACE = re.compile(r"(?<![\w$\\])endinterface(?![\w$])")
_C_HEADER_PATTERN = re.compile(
    r"(?:^\s*#\s*(?:include|define|ifdef|ifndef|if|elif|else|endif|pragma|undef|error|warning)\b"
    r'|\bextern\s+"C"'
    r"|\b(?:typedef\s+(?:struct|enum|union)|struct\s+\w+\s*\{|class\s+\w+|namespace\s+\w+)\b"
    r"|\b(?:void|char|short|double|float|size_t|ssize_t|ptrdiff_t|u?int(?:8|16|32|64)_t)\s+\w+)",
    re.MULTILINE,
)


def _looks_like_c_header(path: Path) -> bool:
    try:
        snippet = path.read_text(encoding="utf-8", errors="replace")[:8192]
    except OSError:
        return True
    return bool(_C_HEADER_PATTERN.search(snippet))


def walk_files(directory, *, visited=None, max_depth=None, on_depth=None, on_error=None):
    """Walk each real directory once and prune children before descent."""
    root = Path(directory).resolve()
    if visited is None:
        visited = set()
    for current, directories, files in walk(root, onerror=on_error, followlinks=False):
        path = Path(current)
        if path in visited:
            directories.clear()
            continue
        visited.add(path)
        directories[:] = sorted(
            name for name in directories
            if name.lower() not in PRUNED_DIRECTORIES and not (path / name).is_symlink()
        )
        depth = len(path.relative_to(root).parts)
        if max_depth is not None and depth >= max_depth and directories:
            if on_depth is not None:
                on_depth(path)
            directories.clear()
        yield from (path / name for name in sorted(files))


def collect_rtl_files(paths) -> list[str]:
    discovered = {}
    visited = set()
    for value in paths:
        path = Path(value)
        candidates = walk_files(path, visited=visited) if path.is_dir() else (path,)
        for candidate in candidates:
            suffix = candidate.suffix.lower()
            if suffix not in RTL_SUFFIXES and not (suffix == ".h" and not _looks_like_c_header(candidate)):
                continue
            try:
                info = candidate.stat()
                if candidate.is_file():
                    discovered.setdefault((info.st_dev, info.st_ino), str(candidate.resolve()))
            except OSError:
                continue
    return list(discovered.values())


def order_files(files) -> list[str]:
    packages, interfaces, sources, headers = {}, [], [], []
    providers = {}
    for value in files:
        path = Path(value)
        try:
            contents = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            contents = ""
        code = _COMMENTS_AND_STRINGS.sub(" ", contents)
        declarations = _PACKAGE.findall(code)
        if declarations:
            packages[value] = _PACKAGE_REFERENCE.findall(code)
            for name in declarations:
                providers.setdefault(name, value)
        elif _END_INTERFACE.search(code):
            interfaces.append(value)
        elif path.suffix.lower() in HEADER_SUFFIXES or path.suffix.lower() == ".h":
            headers.append(value)
        else:
            sources.append(value)
    ordered = {}
    visited = set()

    def add_package(value):
        if value in visited:
            return
        visited.add(value)
        for dependency in packages[value]:
            if dependency in providers:
                add_package(providers[dependency])
        ordered[value] = None

    for value in packages:
        add_package(value)
    return list(ordered) + interfaces + sources + headers


def project_rtl_files(settings) -> list[str]:
    """Honor explicit order and append any discovered files it omits."""
    if settings.file_order:
        ordered = collect_rtl_files(settings.file_order)
        return ordered + [path for path in collect_rtl_files(settings.rtl_files) if path not in ordered]
    return order_files(collect_rtl_files(settings.rtl_files))


def collect_source_inputs(sources):
    """Collect RTL sources and compilation options from paths and filelists."""
    from rtl_studio.parser.filelist import parse_filelist

    inputs, loose, includes, defines, diagnostics = [], [], [], [], []
    for value in sources:
        source = Path(value)
        if not source.exists():
            raise FileNotFoundError(f"Source does not exist: {source}")
        if not source.is_dir() and source.suffix.lower() == ".f":
            filelist = parse_filelist(source)
            inputs.append(filelist)
            includes.extend(filelist.include_paths)
            defines.extend(filelist.defines)
            diagnostics.extend(filelist.warnings)
        else:
            discovered = collect_rtl_files([source])
            if not discovered:
                raise ValueError(f"No RTL sources found at {source}")
            inputs.append(discovered)
            loose.extend(discovered)
    files = []
    for value in inputs:
        files.extend(value if isinstance(value, list) else value.compilation_files(loose))
    return list(dict.fromkeys(files)), {
        "include_paths": list(dict.fromkeys(includes)),
        "defines": list(dict.fromkeys(defines)),
    }, diagnostics
