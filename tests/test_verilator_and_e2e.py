import json
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.models import ProjectSettings
from rtl_studio.core.project import Project
from rtl_studio.generator import verilator
from rtl_studio.generator.verilator import run_verilator_lint
from rtl_studio.generator.wrapper_gen import GenerationOptions, WrapperGenerator
from rtl_studio.parser.slang_parser import parse_files


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "acceptance_example"
PROJECT = EXAMPLE / "acceptance_example.rtlis"


@pytest.fixture
def acceptance():
    return Project.load(PROJECT)


def test_acceptance_project_contract(acceptance):
    assert len(acceptance.modules) == 6
    assert len(acceptance.instances) == 7
    assert Counter(port.direction for port in acceptance.top_ports.values()) == {
        "INPUT": 14, "OUTPUT": 8, "INOUT": 1,
    }
    assert len(acceptance.connections) == 35
    assert acceptance.get_endpoint("u_fifo64.dout").width == 64
    assert acceptance.get_endpoint("u_fifo.dout").width == 32
    rerun = parse_files(acceptance.ordered_rtl_files())
    assert len(rerun.modules) == 6 and not rerun.diagnostics
    assert all(module.parse_status == "OK" for module in rerun.modules.values())
    report = DrcChecker.run(acceptance)
    assert report.passed and report.error_count == 0 and report.warning_count == 3
    assert {item.rule_id for item in report.findings} == {"FLOATING_OUTPUT"}
    assert {item.endpoint for item in report.findings} == {"u_fifo.dout", "u_fifo.empty", "u_fifo.full"}


@pytest.mark.parametrize(("language", "ansi", "extension"), [
    ("verilog", True, ".v"), ("verilog", False, ".v"), ("sv", True, ".sv"),
])
def test_real_acceptance_wrapper_lint(acceptance, language, ansi, extension):
    sources = [Path(path) for path in acceptance.ordered_rtl_files()]
    before = {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in sources}
    wrapper = WrapperGenerator.generate(acceptance, GenerationOptions(language=language, ansi_style=ansi))
    extra_args = ("+1364-2001ext+v",) if extension == ".v" else ()
    result = run_verilator_lint(acceptance, wrapper, language=language, extra_args=extra_args)
    assert result.available, result.message
    assert result.version.startswith("Verilator ")
    assert result.passed and result.exit_code == 0, result.stderr
    wrapper_path = Path(result.command[-1])
    assert wrapper_path.suffix == extension and wrapper_path.stem == "acceptance_top"
    assert not wrapper_path.exists()
    assert wrapper_path.parent not in {path.parent for path in sources}
    assert before == {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in sources}


def test_real_verilator_forwards_settings(tmp_path):
    source_dir = tmp_path / "rtl"
    include_dir = tmp_path / "headers"
    source_dir.mkdir()
    include_dir.mkdir()
    header = include_dir / "settings.vh"
    header.write_text("\x60define PORT_WIDTH 8\n")
    rtl = source_dir / "macro_cell.sv"
    rtl.write_text(
        "\x60include \"settings.vh\"\n"
        "\x60ifdef SELECT_CELL\n"
        "module macro_cell(input logic [\x60PORT_WIDTH-1:0] input_bus, "
        "output logic [\x60PORT_WIDTH-1:0] output_bus);\n"
        "assign output_bus = input_bus ^ \x60SELECT_CELL;\n"
        "endmodule\n"
        "\x60endif\n"
    )
    settings = ProjectSettings(
        rtl_files=[str(rtl)], include_paths=[str(include_dir)], defines=["SELECT_CELL=1"],
    )
    project = Project(settings=settings)
    project.modules = parse_files([rtl], settings.include_paths, settings.defines).modules
    project.add_instance("macro_cell", "u_macro")
    project.connection_engine.input_from_top_port("u_macro.input_bus")
    project.connection_engine.output_to_top_port("u_macro.output_bus")
    wrapper = WrapperGenerator.generate(project)
    result = run_verilator_lint(project, wrapper)
    assert result.passed and result.exit_code == 0, result.stderr
    assert f"-I{include_dir.resolve()}" in result.command
    assert "+define+SELECT_CELL=1" in result.command
    assert result.command[-2] == str(rtl.resolve())
    project.settings.defines.clear()
    assert not run_verilator_lint(project, wrapper).passed
    project.settings.defines.append("SELECT_CELL=1")
    project.settings.include_paths.clear()
    assert not run_verilator_lint(project, wrapper).passed


def test_missing_verilator_degrades_gracefully(monkeypatch, acceptance):
    monkeypatch.setattr(verilator.shutil, "which", lambda name: None)
    result = run_verilator_lint(acceptance, "module acceptance_top; endmodule")
    assert not result.available and not result.passed and not result.timed_out
    assert result.exit_code is None and result.command == []
    assert "not found" in result.message


def test_verilator_timeout_preserves_output(monkeypatch, acceptance):
    def fake_run(command, **kwargs):
        if command[-1] == "--version":
            return subprocess.CompletedProcess(command, 0, "Verilator test-version\n", "")
        assert Path(command[-1]).is_file()
        raise subprocess.TimeoutExpired(command, kwargs["timeout"], output=b"partial", stderr=b"failure")

    monkeypatch.setattr(verilator.shutil, "which", lambda name: "/mock/verilator")
    monkeypatch.setattr(verilator.subprocess, "run", fake_run)
    result = run_verilator_lint(acceptance, "module acceptance_top; endmodule", timeout=1)
    assert result.available and not result.passed and result.timed_out
    assert result.stdout == "partial" and result.stderr == "failure"
    assert result.version == "Verilator test-version"
    assert result.exit_code is None and not Path(result.command[-1]).exists()


def cli(*args, cwd):
    return subprocess.run(
        [sys.executable, "-m", "rtl_studio.cli.main", *map(str, args)],
        capture_output=True, text=True, cwd=cwd, timeout=30,
    )


def test_cli_version_doctor_example_and_drc(tmp_path):
    result = cli("--version", cwd=tmp_path)
    assert result.returncode == 0 and result.stdout.strip() == "0.1.0"
    result = cli("doctor", "--json", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    doctor = json.loads(result.stdout)
    assert doctor["passed"]
    mandatory = [item for item in doctor["checks"] if item["required"]]
    assert all(item["passed"] for item in mandatory)
    assert any(item["name"] == "Integration smoke check" for item in mandatory)

    result = cli("example", cwd=tmp_path)
    assert result.returncode == 0
    assert Path(result.stdout.strip()) == PROJECT
    dest = tmp_path / "copy"
    result = cli("example", "--dest", dest, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    example = Path(result.stdout.strip())
    assert example == dest / PROJECT.name
    assert {path.name for path in (dest / "rtl").iterdir()} == {path.name for path in (EXAMPLE / "rtl").iterdir()}
    assert cli("example", "--dest", dest, cwd=tmp_path).returncode == 1

    result = cli("drc", example, "--json", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["warning_count"] == 3


def test_cli_parse_and_source_diff_are_read_only(tmp_path):
    dest = tmp_path / "copy"
    shutil.copytree(EXAMPLE, dest)
    example = dest / PROJECT.name
    source = dest / "rtl" / "clk_gen.sv"
    source.write_text(source.read_text().replace("parameter int DIV = 2", "parameter int DIV = 4"))
    before = (source.read_bytes(), example.read_bytes())
    result = cli("parse", example, "--check-changes", "--json", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["module_count"] == 6 and summary["instance_count"] == 7
    assert summary["source_changes"]["has_changes"]
    assert str(source.resolve()) in summary["source_changes"]["changed_files"]
    assert (source.read_bytes(), example.read_bytes()) == before


def test_cli_generate_lint_and_force(tmp_path, acceptance):
    result = cli(
        "generate", PROJECT, "-o", tmp_path / "normal" / "output.txt", "--top", "custom_top",
        "--lang", "sv", "--non-ansi", cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    wrapper = Path(result.stdout.strip())
    assert wrapper.suffix == ".sv"
    assert "module custom_top (\n    clk_in," in wrapper.read_text()
    assert cli("lint", PROJECT, "--lang", "sv", cwd=tmp_path).returncode == 0

    acceptance.connection_engine.disconnect_endpoint("u_sram_ctrl.req")
    acceptance.settings.generator_options["emit_header"] = False
    blocked = acceptance.save(tmp_path / "broken.rtlis")
    target = tmp_path / "forced.v"
    result = cli("generate", blocked, "-o", target, cwd=tmp_path)
    assert result.returncode == 2 and "DRC blocked" in result.stderr
    assert not target.exists()
    result = cli("drc", blocked, cwd=tmp_path)
    assert result.returncode == 1 and "UNCONNECTED_INPUT" in result.stdout
    result = cli("generate", blocked, "-o", target, "--force", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "WARNING: DRC NOT PASSED" in target.read_text()
