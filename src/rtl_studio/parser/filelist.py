"""Read EDA source lists without changing filelists or RTL sources."""

import glob
import os
import re
from bisect import bisect
from collections.abc import Callable, Mapping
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
    issues: list[dict] = field(default_factory=list)
    top_hints: list[dict] = field(default_factory=list)

    def resolve_library_files(self) -> list[str]:
        return resolve_library_files(self)

    def compilation_files(self, additional_sources=()) -> list[str]:
        from .slang_parser import filelist_compilation_files

        return filelist_compilation_files(self, additional_sources)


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


def library_candidates(names, directories, extensions):
    """Yield existing -y matches for unresolved names, in library search order."""
    for name in names:
        if not name or Path(name).name != name or name in {".", ".."}:
            continue
        for directory in directories:
            for extension in extensions or (".v",):
                path = Path(directory) / (name + extension)
                if path.is_file():
                    yield str(path.resolve())


_ENV = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z_0-9]*)\}|([A-Za-z_][A-Za-z_0-9]*))")
_PATH_FLAGS = {"-I": "include_paths", "-v": "lib_files", "-y": "lib_dirs"}
_PLUS_FLAGS = {"incdir": "include_paths", "define": "defines", "libext": "lib_exts"}
_SIMULATOR_ARGUMENTS = {"-timescale", "-top"}
_SIMULATOR_FLAGS = {"+acc", "+v2k", "-sverilog", "-sv"}
_SV_APOSTROPHE = re.compile(
    r"'(?:"
    r"[sS]?[bB][01_xXzZ?]+(?![\w'])"
    r"|[sS]?[oO][0-7_xXzZ?]+(?![\w'])"
    r"|[sS]?[dD](?:[0-9_]+|[xXzZ?]_*(?![0-9]))(?![\w'])"
    r"|[sS]?[hH][0-9a-fA-F_xXzZ?]+(?![\w'])"
    r"|[01xXzZ](?![\w'])"
    r")"
)


@dataclass(frozen=True)
class _Token:
    value: str
    line: int
    column: int
    pluses: tuple[int, ...]
    starts_quoted: bool

    @property
    def is_option(self):
        return not self.starts_quoted and self.value.startswith(("-", "+"))

    def plus_fields(self):
        return [self.value[start + 1:end] for start, end in zip(
            self.pluses, (*self.pluses[1:], len(self.value)),
        )]


def _filelist_tokens(contents, diagnose):
    """Track token origins and unquoted pluses without treating SV literals as strings."""
    contents = contents.replace("\r\n", "\n").replace("\r", "\n")
    line_starts = [0, *(match.end() for match in re.finditer("\n", contents))]

    def position(offset):
        line = bisect(line_starts, offset)
        return line, offset - line_starts[line - 1] + 1

    cursor = 0
    size = len(contents)
    while cursor < size:
        if contents[cursor].isspace():
            cursor += 1
            continue
        if contents[cursor] == "#" or contents.startswith("//", cursor):
            end = contents.find("\n", cursor)
            cursor = size if end == -1 else end + 1
            continue
        if contents.startswith("/*", cursor):
            end = contents.find("*/", cursor + 2)
            if end == -1:
                diagnose("unterminated_comment", "unterminated block comment", *position(cursor))
                return
            cursor = end + 2
            continue
        if contents.startswith("\\\n", cursor):
            cursor += 2
            continue

        start = cursor
        quote = ""
        quote_offset = 0
        value, pluses = [], []
        while cursor < size:
            char = contents[cursor]
            if char == "\\" and quote != "'" and cursor + 1 < size:
                following = contents[cursor + 1]
                if following == "\n":
                    cursor += 2
                    continue
                if following.isspace() or following in '\\"\'+#':
                    value.append(following)
                    cursor += 2
                    continue
            if quote:
                if char == quote:
                    quote = ""
                else:
                    value.append(char)
            elif char.isspace():
                break
            elif char == '"' or (
                char == "'" and (not value or value[-1] in "=+" or value == ["-", "D"])
                and not _SV_APOSTROPHE.match(contents, cursor)
            ):
                quote, quote_offset = char, cursor
            else:
                if char == "+":
                    pluses.append(len(value))
                value.append(char)
            cursor += 1
        if quote:
            diagnose("unterminated_quote", "unterminated quoted token", *position(quote_offset))
            return
        yield _Token("".join(value), *position(start), tuple(pluses), contents[start] in "\"'")


def parse_filelist(
    filelist_path: str | Path,
    *,
    base_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    admit: Callable[[Path, int], bool] | None = None,
) -> FilelistResult:
    """Read -f paths from the invocation base with a list-local fallback, and -F paths locally."""
    root = Path(filelist_path).resolve()
    base = root.parent if base_dir is None else Path(base_dir).resolve()
    environment = os.environ if env is None else {**os.environ, **env}
    result = FilelistResult(str(root))
    active: list[Path] = []
    expanded: set[tuple[Path, tuple[Path, ...]]] = set()

    def warn(path, code, message, line=None, column=None):
        issue = {"code": code, "severity": "warning", "message": message, "path": str(path)}
        if line is not None:
            issue.update(line=line, column=column)
        result.issues.append(issue)
        location = f"{path}:{line}:{column}" if line is not None else str(path)
        result.warnings.append(f"{location}: {message}")

    def issue(code, message, token):
        warn(active[-1], code, message, token.line, token.column)

    def expand(value, token):
        def replace(match):
            key = match[1] or match[2]
            if key in environment:
                return environment[key]
            issue("undefined_environment", f"undefined environment variable {match[0]}", token)
            return match[0]

        return _ENV.sub(replace, value)

    def path_candidates(value, directories, token):
        path = Path(expand(value, token))
        return list(dict.fromkeys(directory / path for directory in directories))

    def add_path(value, attribute, directories, token):
        candidates = path_candidates(value, directories, token)
        is_directory = attribute in {"include_paths", "lib_dirs"}
        exists = Path.is_dir if is_directory else Path.is_file
        destination = getattr(result, attribute)
        for path in candidates:
            if exists(path):
                resolved = path.resolve()
                if is_directory or admit is None or admit(resolved, len(active)):
                    destination.append(str(resolved))
                return
            if not is_directory and any(char in str(path) for char in "*?"):
                matches = sorted(Path(match) for match in glob.iglob(str(path)) if Path(match).is_file())
                if matches:
                    for match in matches:
                        resolved = match.resolve()
                        if admit is None or admit(resolved, len(active)):
                            destination.append(str(resolved))
                    return

        path = candidates[0]
        if not is_directory and any(char in str(path) for char in "*?"):
            issue("missing_file", f"no files match {path}", token)
        else:
            kind = "directory" if is_directory else "file"
            issue(f"missing_{kind}", f"missing {kind} {path}", token)
            destination.append(str(path.resolve()))

    def read(path, directories, invocation=None):
        if path in active:
            cycle = " -> ".join(map(str, [*active, path]))
            issue("filelist_cycle", f"filelist cycle: {cycle}", invocation)
            return
        context = (path, directories)
        if context in expanded:
            return
        expanded.add(context)
        if admit is not None and path.is_file() and not admit(path, len(active)):
            return
        try:
            contents = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as error:
            code = "missing_file" if isinstance(error, FileNotFoundError) else "unreadable_filelist"
            message = f"cannot read filelist {path}: {error}"
            if invocation is not None:
                issue(code, message, invocation)
            else:
                warn(path, code, message)
            return

        active.append(path)
        tokens = iter(_filelist_tokens(contents, lambda *args: warn(path, *args)))
        current = next(tokens, None)
        while current is not None:
            token = current
            current = next(tokens, None)
            flag = token.value
            if token.is_option and flag in {"-f", "-F", "-D", *_PATH_FLAGS, *_SIMULATOR_ARGUMENTS}:
                if current is None or not current.value or current.is_option:
                    issue("missing_argument", f"missing argument for {flag}", token)
                    continue
                value = current
                current = next(tokens, None)
                if flag in {"-f", "-F"}:
                    search = (base, path.parent) if flag == "-f" else (path.parent,)
                    candidates = path_candidates(value.value, search, value)
                    nested = next(
                        (candidate for candidate in candidates if candidate.is_file()), candidates[0],
                    ).resolve()
                    result.nested_filelists.append(str(nested))
                    nested_dirs = (base, nested.parent) if flag == "-f" else (nested.parent,)
                    read(nested, tuple(dict.fromkeys(nested_dirs)), value)
                elif flag == "-D":
                    result.defines.append(expand(value.value, value))
                elif flag in _SIMULATOR_ARGUMENTS:
                    result.ignored_flags.append(flag)
                    if flag == "-top":
                        result.top_hints.append({
                            "top": value.value, "path": str(path),
                            "line": value.line, "column": value.column,
                        })
                else:
                    add_path(value.value, _PATH_FLAGS[flag], directories, value)
            elif token.is_option and flag.startswith("-I"):
                add_path(flag[2:], "include_paths", directories, token)
            elif token.is_option and flag.startswith("-D"):
                result.defines.append(expand(flag[2:], token))
            elif token.is_option and flag.startswith("+"):
                fields = token.plus_fields()
                attribute = _PLUS_FLAGS.get(fields[0]) if fields else None
                if attribute is None:
                    result.ignored_flags.append(flag)
                    if flag not in _SIMULATOR_FLAGS:
                        issue("unknown_option", f"unknown option {flag}", token)
                    continue
                values = [value for value in fields[1:] if value]
                if not values:
                    issue("missing_argument", f"missing argument for +{fields[0]}", token)
                for value in values:
                    if attribute == "include_paths":
                        add_path(value, attribute, directories, token)
                    else:
                        getattr(result, attribute).append(expand(value, token))
            elif token.is_option:
                result.ignored_flags.append(flag)
                if flag not in _SIMULATOR_FLAGS:
                    issue("unknown_option", f"unknown option {flag}", token)
            elif flag:
                add_path(flag, "rtl_files", directories, token)
        active.pop()

    read(root, (base,))
    for name, values in vars(result).items():
        if isinstance(values, list) and name not in {"issues", "top_hints"}:
            setattr(result, name, list(dict.fromkeys(values)))
    return result
