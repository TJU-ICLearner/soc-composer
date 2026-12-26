#!/usr/bin/env python3
"""Verify reference wrappers and hardware transforms with real Verilator."""

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True

from rtl_studio.checker.drc import DrcChecker, DrcSeverity
from rtl_studio.generator.wrapper_gen import DrcBlockedError, normalize_output_path
from rtl_studio.server.yaml_spec import dump_stitch_yaml, load_stitch_yaml, render_wrapper


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
REFERENCES = (
    ("acceptance_example/soc_top.stitch.yaml", False),
    ("subsys_demo/peri_subsys_top.stitch.yaml", True),
    ("multi_ip_import_demo/multi_ip_top.soc.yaml", True),
)
STRICT_WARNINGS = ("-Werror-MODDUP", "-Werror-WIDTH", "-Werror-MULTIDRIVEN")
SIMULATION_PASS = "Verified all transform outputs against 3 bit-exact vectors"

TRANSFORM_SPEC = """\
top: transforms
language: sv
ips:
  u_echo: {from: transform_echo.sv, top: transform_echo}
top_ports:
  - {name: a, dir: INPUT, width: 4}
  - {name: b, dir: INPUT, width: 2}
  - {name: zero_extended, dir: OUTPUT, width: 8}
  - {name: sign_extended, dir: OUTPUT, width: 8}
  - {name: truncated, dir: OUTPUT, width: 2}
  - {name: selected, dir: OUTPUT, width: 2}
  - {name: inverted, dir: OUTPUT, width: 4}
  - {name: joined, dir: OUTPUT, width: 6}
  - {name: tied_zero, dir: OUTPUT, width: 1}
  - {name: tied_hex, dir: OUTPUT, width: 4}
connect:
  - pin: TOP:a -> u_echo.zero_in
    mapping: EXTEND_ZERO
  - pin: TOP:a -> u_echo.sign_in
    mapping: EXTEND_SIGN
  - pin: TOP:a -> u_echo.truncate_in
    mapping: TRUNCATE
  - pin: TOP:a -> u_echo.select_in
    mapping: PART_SELECT
    msb: 2
    lsb: 1
  - pin: TOP:a -> u_echo.invert_in
    invert: true
  - tie: u_echo.bit_in = 1'b0
  - tie: u_echo.hex_in = 4'hA
  - pin: u_echo.zero_out -> TOP:zero_extended
  - pin: u_echo.sign_out -> TOP:sign_extended
  - pin: u_echo.truncate_out -> TOP:truncated
  - pin: u_echo.select_out -> TOP:selected
  - pin: u_echo.invert_out -> TOP:inverted
  - pin: u_echo.concat_out -> TOP:joined
  - pin: u_echo.bit_out -> TOP:tied_zero
  - pin: u_echo.hex_out -> TOP:tied_hex
concats:
  - {target: u_echo.concat_in, sources: ["TOP:a", "TOP:b"]}
"""

TRANSFORM_ECHO = """\
module transform_echo (
    input logic [7:0] zero_in, sign_in,
    input logic [1:0] truncate_in, select_in,
    input logic [3:0] invert_in, hex_in,
    input logic [5:0] concat_in,
    input logic bit_in,
    output logic [7:0] zero_out, sign_out,
    output logic [1:0] truncate_out, select_out,
    output logic [3:0] invert_out, hex_out,
    output logic [5:0] concat_out,
    output logic bit_out
);
    assign zero_out = zero_in;
    assign sign_out = sign_in;
    assign truncate_out = truncate_in;
    assign select_out = select_in;
    assign invert_out = invert_in;
    assign concat_out = concat_in;
    assign bit_out = bit_in;
    assign hex_out = hex_in;
endmodule
"""

TESTBENCH = """\
module tb;
    logic [3:0] a;
    logic [1:0] b;
    wire [7:0] zero_extended, sign_extended;
    wire [1:0] truncated, selected;
    wire [3:0] inverted, tied_hex;
    wire [5:0] joined;
    wire tied_zero;

    transforms dut (.*);

    task automatic check_vector(
        input logic [3:0] a_value,
        input logic [1:0] b_value,
        input logic [7:0] expected_zero, expected_sign,
        input logic [1:0] expected_truncated, expected_selected,
        input logic [3:0] expected_inverted,
        input logic [5:0] expected_joined
    );
        a = a_value;
        b = b_value;
        #1;
        if (zero_extended !== expected_zero)
            $fatal(1, "EXTEND_ZERO of %h: expected %h, got %h", a, expected_zero, zero_extended);
        if (sign_extended !== expected_sign)
            $fatal(1, "EXTEND_SIGN of %h: expected %h, got %h", a, expected_sign, sign_extended);
        if (truncated !== expected_truncated)
            $fatal(1, "TRUNCATE of %h: expected %h, got %h", a, expected_truncated, truncated);
        if (selected !== expected_selected)
            $fatal(1, "PART_SELECT of %h: expected %h, got %h", a, expected_selected, selected);
        if (inverted !== expected_inverted)
            $fatal(1, "Invert of %h: expected %h, got %h", a, expected_inverted, inverted);
        if (joined !== expected_joined)
            $fatal(1, "Concat of %h, %h: expected %h, got %h", a, b, expected_joined, joined);
        if (tied_zero !== 1'b0 || tied_hex !== 4'hA)
            $fatal(1, "Tie-offs: expected 0 and A, got %b and %h", tied_zero, tied_hex);
    endtask

    initial begin
        check_vector(4'h9, 2'b10, 8'h09, 8'hF9, 2'b01, 2'b00, 4'h6, 6'b100110);
        check_vector(4'h6, 2'b01, 8'h06, 8'h06, 2'b10, 2'b11, 4'h9, 6'b011001);
        check_vector(4'hB, 2'b00, 8'h0B, 8'hFB, 2'b11, 2'b01, 4'h4, 6'b101100);
        $display("Verified all transform outputs against 3 bit-exact vectors");
        $finish;
    end
endmodule
"""


class VerificationFailure(Exception):
    pass


def require(condition, message):
    if not condition:
        raise VerificationFailure(message)


def run_command(args, directory, *, timeout=120, input_text=None):
    return subprocess.run(
        args, cwd=directory, input=input_text, capture_output=True, text=True, timeout=timeout,
    )


def require_success(result, name):
    if result.returncode != 0:
        output = (result.stderr + "\n" + result.stdout).strip()
        raise VerificationFailure(f"{name} exited {result.returncode}\n{output}")


def lint(verilator, top, directory, files, *, options=()):
    return run_command(
        [verilator, "--lint-only", "--top-module", top, *STRICT_WARNINGS, *options, *files],
        directory,
    )


def verify_rpc_lint(spec):
    request = {
        "jsonrpc": "2.0", "id": 1, "method": "project.runVerilator", "params": {"filePath": str(spec)},
    }
    process = run_command(
        [sys.executable, "-B", "-m", "rtl_studio.server.rpc_server"],
        spec.parent, timeout=135, input_text=json.dumps(request) + "\n",
    )
    require_success(process, "Verilator RPC server")
    responses = [json.loads(line) for line in process.stdout.splitlines() if line.strip()]
    response = next((reply for reply in responses if reply.get("id") == request["id"]), {})
    result = response.get("result", {})
    require(
        result.get("available") and result.get("passed") and result.get("exitCode") == 0,
        f"project.runVerilator failed: {result.get('message') or response}\n"
        f"{result.get('stderr', '') or process.stderr}",
    )


def verify_drc(project, *, no_warnings):
    report = DrcChecker.run(project)
    require(
        report.error_count == 0 and (not no_warnings or report.warning_count == 0),
        f"DRC found {report.error_count} errors and {report.warning_count} warnings\n{report.format_table()}",
    )
    return report


def verify_reference(verilator, root, relative, no_warnings, lint_options):
    original = EXAMPLES / relative
    directory = root / original.parent.name
    shutil.copytree(original.parent, directory)
    spec = directory / original.name
    loaded = load_stitch_yaml(spec)
    require(loaded.lossless, "Reference project loaded as a partial model")
    project = loaded.project
    report = verify_drc(project, no_warnings=no_warnings)
    code = render_wrapper(project, report=report, preview=False)

    roundtrip = directory / "roundtrip.stitch.yaml"
    roundtrip.write_text(dump_stitch_yaml(project), encoding="utf-8")
    reloaded = load_stitch_yaml(roundtrip)
    require(reloaded.lossless, "Round-trip project loaded as a partial model")
    project = reloaded.project
    roundtrip_report = verify_drc(project, no_warnings=no_warnings)
    require(
        render_wrapper(project, report=roundtrip_report, preview=False) == code,
        "Round-trip YAML changed the generated wrapper",
    )
    verify_rpc_lint(spec)

    top = project.settings.top_module_name
    generated = directory / "generated"
    generated.mkdir()
    wrapper = normalize_output_path(generated / top, project.settings.wrapper_language)
    wrapper.write_text(code, encoding="utf-8")
    sources = [Path(path) for path in project.ordered_rtl_files() if Path(path).suffix.lower() in {".v", ".sv"}]
    includes = dict.fromkeys([*map(Path, project.settings.include_paths), *(path.parent for path in sources)])
    source_options = [
        *(f"-I{path}" for path in includes),
        *(f"+define+{define.removeprefix('-D')}" for define in project.settings.defines),
    ]
    result = lint(verilator, top, generated, [*sources, wrapper], options=[*lint_options, *source_options])
    require_success(result, "Independent Verilator lint")
    return f"DRC {report.error_count} errors, {report.warning_count} warnings | YAML round-trip | RPC and independent lint"


def verify_duplicate(verilator, directory, lint_options):
    source = directory / "duplicate_top.sv"
    source.write_text("module duplicate_top; endmodule\nmodule duplicate_top; endmodule\n", encoding="utf-8")
    result = lint(verilator, "duplicate_top", directory, [source], options=lint_options)
    require(result.returncode > 0 and "%Error-MODDUP:" in result.stderr, f"Expected MODDUP error\n{result.stderr}")
    return "Same-file duplicate rejected as MODDUP"


def verify_width(verilator, spec, lint_options):
    text = TRANSFORM_SPEC.replace("    mapping: EXTEND_ZERO\n", "", 1)
    loaded = load_stitch_yaml(spec, text_override=text)
    report = DrcChecker.run(loaded.project)
    require(
        any(finding.rule_id == "WIDTH_MISMATCH" and finding.severity == DrcSeverity.ERROR
            for finding in report.findings),
        f"Expected WIDTH_MISMATCH error\n{report.format_table()}",
    )
    try:
        render_wrapper(loaded.project, report=report, preview=False)
    except DrcBlockedError:
        pass
    else:
        raise VerificationFailure("Unmapped width mismatch allowed wrapper generation")

    source = spec.parent / "bad_width.sv"
    source.write_text(
        "module bad_width(input logic [3:0] src, output logic [7:0] dst);\n"
        "    assign dst = src;\n"
        "endmodule\n",
        encoding="utf-8",
    )
    result = lint(verilator, "bad_width", spec.parent, [source], options=lint_options)
    has_width_error = re.search(r"^%Error-WIDTH[A-Z0-9_]*:", result.stderr, re.MULTILINE)
    require(result.returncode > 0 and has_width_error, f"Expected WIDTH error\n{result.stderr}")
    return "Unmapped width mismatch blocked generation and failed independent lint"


def verify_tie(spec):
    try:
        load_stitch_yaml(spec, text_override=TRANSFORM_SPEC.replace("1'b0", "1'b2", 1))
    except ValueError as error:
        require("Invalid tie-off for u_echo.bit_in" in str(error), f"Unexpected rejection: {error}")
        return "Invalid binary tie literal 1'b2 rejected by spec loader"
    raise VerificationFailure("Invalid binary tie literal 1'b2 was accepted")


def verify_simulation(verilator, spec, lint_options):
    directory = spec.parent
    loaded = load_stitch_yaml(spec)
    report = verify_drc(loaded.project, no_warnings=True)
    wrapper = directory / "transforms.sv"
    wrapper.write_text(render_wrapper(loaded.project, report=report, preview=False), encoding="utf-8")
    tb = directory / "tb.sv"
    tb.write_text(TESTBENCH, encoding="utf-8")

    build = run_command(
        [verilator, "--binary", "--timing", "--top-module", "tb", *STRICT_WARNINGS, *lint_options,
         directory / "transform_echo.sv", wrapper, tb],
        directory, timeout=180,
    )
    require_success(build, "Verilator simulation build")
    run = run_command([directory / "obj_dir" / "Vtb"], directory, timeout=15)
    require_success(run, "Verilator simulation")
    require(SIMULATION_PASS in run.stdout.splitlines(), f"Testbench did not complete its vector checks\n{run.stdout}")
    return SIMULATION_PASS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true", help="Treat all independent Verilator warnings as fatal")
    parser.add_argument("--require-verilator", metavar="VERSION", help="Require an exact Verilator version")
    args = parser.parse_args()
    lint_options = () if args.strict else ("-Wno-fatal",)
    passed = failed = 0

    def check(name, function, *parameters):
        nonlocal passed, failed
        try:
            detail = function(*parameters)
        except (VerificationFailure, OSError, ValueError, subprocess.SubprocessError) as error:
            failed += 1
            print(f"[FAIL] {name} | {error}", flush=True)
        else:
            passed += 1
            print(f"[PASS] {name} | {detail}", flush=True)

    with TemporaryDirectory(prefix="soc-composer-verify-") as temp:
        root = Path(temp)
        verilator = shutil.which("verilator")

        def check_version():
            require(verilator, "Verilator was not found on PATH")
            result = run_command([verilator, "--version"], root, timeout=10)
            require_success(result, "Verilator version probe")
            version = result.stdout.strip()
            match = re.match(r"Verilator\s+(\S+)", version)
            require(match, f"Unrecognized Verilator version: {version}")
            require(
                not args.require_verilator or match[1] == args.require_verilator,
                f"Expected Verilator {args.require_verilator}, found {match[1]}",
            )
            return f"Verilator {match[1]}"

        check("Verilator version", check_version)
        if not failed:
            for relative, no_warnings in REFERENCES:
                check(relative, verify_reference, verilator, root, relative, no_warnings, lint_options)
            synthetic = root / "transforms"
            synthetic.mkdir()
            spec = synthetic / "transforms.stitch.yaml"
            spec.write_text(TRANSFORM_SPEC, encoding="utf-8")
            (synthetic / "transform_echo.sv").write_text(TRANSFORM_ECHO, encoding="utf-8")
            check("Duplicate top rejection", verify_duplicate, verilator, synthetic, lint_options)
            check("Width mismatch rejection", verify_width, verilator, spec, lint_options)
            check("Invalid tie rejection", verify_tie, spec)
            check("Bit-accurate simulation", verify_simulation, verilator, spec, lint_options)

    print(f"[{'FAIL' if failed else 'PASS'}] Verification summary | {passed} passed, {failed} failed")
    return int(failed > 0)


if __name__ == "__main__":
    sys.exit(main())
