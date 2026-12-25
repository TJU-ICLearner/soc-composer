"""Read EDA source lists without changing filelists or RTL sources."""

import glob
import os
import re
import shlex
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class FilelistResult:
    filelist_path: str
    rtl_files: list[str] = field(default_factory=list)
    include_paths: list[str] = field(default_factory=list)
    defines: list[str] = field(default_factory=list)
    lib_files: list[str] = field(default_factory=list)
    lib_dirs: list[str] = field(default_factory=list)
    lib_exts: list[str] = field(default_factory=list)
    nested_filelists: list[str] = field(default_factory=list)
    ignored_flags: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def resolve_library_files(self) -> list[str]:
        return resolve_library_files(self)


def resolve_library_files(result: FilelistResult) -> list[str]:
    """Return explicit library files and direct -y matches in search order."""
    files = dict.fromkeys(result.lib_files)
    extensions = set(result.lib_exts or [".v"])
    for directory in map(Path, result.lib_dirs):
        if directory.is_dir():
            for path in sorted(directory.iterdir()):
                if path.suffix in extensions and path.is_file():
                    files[str(path.resolve())] = None
    return list(files)


_QUOTES_AND_COMMENTS = re.compile(
    r'''"(?:\\.|[^"\\])*"|'[^']*'|\\.|(?P<comment>//[^\n]*|\#[^\n]*|(?<!\S)/\*.*?\*/)''',
    re.DOTALL,
)
_ENV = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z_0-9]*)\}|([A-Za-z_][A-Za-z_0-9]*))")
_PATH_FLAGS = {"-I": "include_paths", "-v": "lib_files", "-y": "lib_dirs"}
_PLUS_FLAGS = {"incdir": "include_paths", "define": "defines", "libext": "lib_exts"}
_SIMULATOR_ARGUMENTS = {"-timescale", "-top"}


def _filelist_tokens(contents):
    """Strip comments and preserve wildcards in path tokens such as rtl/*.sv."""
    text = _QUOTES_AND_COMMENTS.sub(lambda match: " " if match["comment"] else match[0], contents)
    return shlex.split(text.replace("\\\n", ""))


def parse_filelist(
    filelist_path: str | Path,
    *,
    base_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> FilelistResult:
    """Expand -f from the invocation base and -F from the containing list."""
    root = Path(filelist_path).resolve()
    base = root.parent if base_dir is None else Path(base_dir).resolve()
    environment = os.environ if env is None else env
    result = FilelistResult(str(root))
    active: list[Path] = []
    expanded: set[tuple[Path, Path]] = set()

    def warn(path, message):
        result.warnings.append(f"{path}: {message}")

    def expand(value, current):
        def replace(match):
            key = match[1] or match[2]
            if key in environment:
                return environment[key]
            warn(current, f"undefined environment variable {match[0]}")
            return match[0]

        return _ENV.sub(replace, value)

    def add_path(value, attribute, relative_to, current):
        path = relative_to / expand(value, current)
        is_directory = attribute in {"include_paths", "lib_dirs"}
        exists = Path.is_dir if is_directory else Path.is_file
        paths = [path]
        if not is_directory and not path.exists() and any(char in str(path) for char in "*?"):
            paths = [Path(match) for match in sorted(glob.glob(str(path))) if Path(match).is_file()]
            if not paths:
                warn(current, f"no files match {path}")
        for item in paths:
            if not exists(item):
                kind = "directory" if is_directory else "file"
                warn(current, f"missing {kind} {item}")
            getattr(result, attribute).append(str(item.resolve()))

    def read(path, relative_to):
        if path in active:
            cycle = " -> ".join(map(str, [*active, path]))
            warn(path, f"filelist cycle: {cycle}")
            return
        context = (path, relative_to)
        if context in expanded:
            return
        expanded.add(context)
        try:
            tokens = iter(_filelist_tokens(path.read_text(encoding="utf-8-sig")))
        except (OSError, ValueError) as error:
            warn(path, f"cannot read filelist: {error}")
            return

        active.append(path)
        for token in tokens:
            if token in {"-f", "-F", "-D", *_PATH_FLAGS}:
                value = next(tokens, "")
                if not value:
                    warn(path, f"missing argument for {token}")
                    continue
                if token in {"-f", "-F"}:
                    directory = base if token == "-f" else path.parent
                    nested = (directory / expand(value, path)).resolve()
                    result.nested_filelists.append(str(nested))
                    read(nested, base if token == "-f" else nested.parent)
                elif token == "-D":
                    result.defines.append(expand(value, path))
                else:
                    add_path(value, _PATH_FLAGS[token], relative_to, path)
            elif token.startswith("-I"):
                add_path(token[2:], "include_paths", relative_to, path)
            elif token.startswith("-D"):
                result.defines.append(expand(token[2:], path))
            elif token.startswith("+"):
                flag, _, values = token[1:].partition("+")
                attribute = _PLUS_FLAGS.get(flag)
                if attribute is None:
                    result.ignored_flags.append(token)
                    continue
                for value in filter(None, values.split("+")):
                    if attribute == "include_paths":
                        add_path(value, attribute, relative_to, path)
                    else:
                        getattr(result, attribute).append(expand(value, path))
            elif token.startswith("-"):
                result.ignored_flags.append(token)
                if token in _SIMULATOR_ARGUMENTS:
                    next(tokens, None)
            else:
                add_path(token, "rtl_files", relative_to, path)
        active.pop()

    read(root, base)
    for name, values in vars(result).items():
        if isinstance(values, list):
            setattr(result, name, list(dict.fromkeys(values)))
    return result
