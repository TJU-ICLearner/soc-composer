"""Run Verilator on an ephemeral wrapper and read-only RTL sources."""

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .wrapper_gen import _top_name, normalize_output_path


_WARNINGS = (
    "UNUSED", "UNDRIVEN", "PINCONNECTEMPTY", "PINMISSING", "DECLFILENAME",
    "CASEINCOMPLETE", "COMBDLY", "BLKSEQ", "UNOPTFLAT", "UNSIGNED", "TIMESCALEMOD",
)
_STRICT_WARNINGS = ("MODDUP", "WIDTH", "MULTIDRIVEN")
_DIAGNOSTIC = re.compile(r"^%(Error|Warning)(?:-([A-Z0-9_]+))?: (.*)$", re.MULTILINE)
_LOCATION = re.compile(r"^(.+?):(\d+)(?::(\d+))?:\s*(.*)$")


@dataclass
class VerilatorResult:
    available: bool
    passed: bool
    exit_code: int | None = None
    version: str = ""
    command: list[str] = field(default_factory=list)
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    message: str = ""
    diagnostics: list[dict] = field(default_factory=list)


def _version(executable, timeout):
    try:
        result = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=timeout)
        return result.stdout.strip() if result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def verilator_version(timeout=5):
    executable = shutil.which("verilator")
    return _version(executable, timeout) if executable else ""


def _output_text(output):
    return output.decode(errors="replace") if isinstance(output, bytes) else output or ""


def _diagnostics(stderr):
    diagnostics = []
    for severity, code, message in _DIAGNOSTIC.findall(stderr):
        issue = {"severity": severity.lower(), "code": code or severity.upper(), "message": message}
        if location := _LOCATION.fullmatch(message):
            path, line, column, description = location.groups()
            issue.update(path=path, line=int(line), message=description)
            if column is not None:
                issue["column"] = int(column)
        diagnostics.append(issue)
    return diagnostics


def run_verilator_lint(project, wrapper_code, *, top_module_name=None, language="verilog", timeout=120, extra_args=()):
    executable = shutil.which("verilator")
    if not executable:
        return VerilatorResult(False, False, message="Verilator was not found on PATH")
    version = _version(executable, min(timeout, 5))
    top = _top_name(project, top_module_name)
    rtl = [
        str(Path(path).resolve()) for path in project.ordered_rtl_files()
        if Path(path).is_file() and Path(path).suffix.lower() in {".v", ".sv"}
    ]
    include_dirs = dict.fromkeys([
        *(str(Path(path).resolve()) for path in project.settings.include_paths),
        *(str(Path(path).parent) for path in rtl),
    ])
    command = [executable, "--lint-only", "-Wno-fatal", "--top-module", top]
    command.extend(f"-Wno-{warning}" for warning in _WARNINGS)
    command.extend(f"-I{path}" for path in include_dirs)
    command.extend(f"+define+{define.removeprefix('-D')}" for define in project.settings.defines)
    command.extend(extra_args)
    command.extend(f"-Werror-{warning}" for warning in _STRICT_WARNINGS)

    with tempfile.TemporaryDirectory(prefix="rtl-studio-lint-") as directory:
        wrapper = normalize_output_path(Path(directory) / top, language)
        wrapper.write_text(wrapper_code, encoding="utf-8")
        command.extend([*rtl, str(wrapper)])
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, cwd=directory)
        except subprocess.TimeoutExpired as error:
            return VerilatorResult(
                True, False, version=version, command=command, timed_out=True,
                stdout=_output_text(error.stdout), stderr=_output_text(error.stderr),
                message=f"Verilator timed out after {timeout} seconds",
                diagnostics=_diagnostics(_output_text(error.stderr)),
            )
        except OSError as error:
            return VerilatorResult(True, False, version=version, command=command, message=str(error))
    diagnostics = _diagnostics(result.stderr)
    strict_diagnostics = [
        issue for issue in diagnostics if issue["code"] in _STRICT_WARNINGS or issue["code"].startswith("WIDTH")
    ]
    passed = result.returncode == 0 and not strict_diagnostics
    message = "Verilator lint passed" if passed else f"Verilator lint failed (exit {result.returncode})"
    if strict_diagnostics:
        message += " [" + ", ".join(dict.fromkeys(issue["code"] for issue in strict_diagnostics)) + "]"
    return VerilatorResult(
        True, passed, result.returncode, version, command, result.stdout, result.stderr,
        message=message, diagnostics=diagnostics,
    )
