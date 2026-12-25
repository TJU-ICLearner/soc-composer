"""Run Verilator on an ephemeral wrapper and read-only RTL sources."""

import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .wrapper_gen import _top_name, normalize_output_path


_WARNINGS = (
    "UNUSED", "UNDRIVEN", "PINCONNECTEMPTY", "PINMISSING", "DECLFILENAME", "WIDTH",
    "CASEINCOMPLETE", "COMBDLY", "BLKSEQ", "UNOPTFLAT", "MULTIDRIVEN", "UNSIGNED", "TIMESCALEMOD",
)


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
            )
        except OSError as error:
            return VerilatorResult(True, False, version=version, command=command, message=str(error))
    passed = result.returncode == 0
    return VerilatorResult(
        True, passed, result.returncode, version, command, result.stdout, result.stderr,
        message="Verilator lint passed" if passed else f"Verilator lint failed (exit {result.returncode})",
    )
