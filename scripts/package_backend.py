#!/usr/bin/env python3
"""Build the headless wheel and pinned requirements bundled in the VSIX."""

import base64
import csv
import hashlib
import io
import re
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "vscode-ext" / "resources" / "backend"
TAG = "py3-none-any"
MAX_WHEEL_BYTES = 500_000


def build_bundle(destination: Path) -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject["project"]
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    versions = {package["name"]: package["version"] for package in lock["package"]}
    requirements = project["dependencies"]
    names = [re.match(r"[\w.-]+", requirement)[0].lower() for requirement in requirements]
    (destination / "requirements.txt").write_text(
        "".join(f"{name}=={versions[name]}\n" for name in names), encoding="utf-8"
    )

    distribution = project["name"].replace("-", "_")
    stem = f"{distribution}-{project['version']}"
    dist_info = f"{stem}.dist-info"
    entries = {
        f"{dist_info}/METADATA": "\n".join([
            "Metadata-Version: 2.4",
            f"Name: {project['name']}",
            f"Version: {project['version']}",
            f"Summary: {project['description']}",
            f"Requires-Python: {project['requires-python']}",
            f"License-Expression: {project['license']}",
            *[f"License-File: {file}" for file in project["license-files"]],
            *[f"Requires-Dist: {requirement}" for requirement in requirements],
            "",
        ]).encode(),
        f"{dist_info}/WHEEL": f"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: {TAG}\n".encode(),
        f"{dist_info}/entry_points.txt": (
            "[console_scripts]\n" + "".join(f"{name} = {target}\n" for name, target in project["scripts"].items())
        ).encode(),
    }
    for file in project["license-files"]:
        entries[f"{dist_info}/licenses/{file}"] = (ROOT / file).read_bytes()
    for source in (ROOT / "src" / distribution).rglob("*.py"):
        entries[source.relative_to(ROOT / "src").as_posix()] = source.read_bytes()
    for source_root, target_root in pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"].items():
        for source in (ROOT / source_root).rglob("*"):
            if source.is_file() and not any(part.startswith(".") or part == "__pycache__"
                                            for part in source.relative_to(ROOT / source_root).parts):
                entries[f"{target_root}/{source.relative_to(ROOT / source_root).as_posix()}"] = source.read_bytes()

    wheel = destination / f"{stem}-{TAG}.whl"
    record = io.StringIO()
    rows = csv.writer(record, lineterminator="\n")
    with ZipFile(wheel, "w") as archive:
        for name, contents in sorted(entries.items()):
            digest = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=").decode()
            rows.writerow([name, f"sha256={digest}", len(contents)])
            archive.writestr(ZipInfo(name), contents, compress_type=ZIP_DEFLATED)
        record_name = f"{dist_info}/RECORD"
        rows.writerow([record_name, "", ""])
        archive.writestr(ZipInfo(record_name), record.getvalue(), compress_type=ZIP_DEFLATED)
    with ZipFile(wheel) as archive:
        if archive.testzip() is not None or wheel.stat().st_size >= MAX_WHEEL_BYTES:
            raise ValueError(f"Invalid backend wheel or size exceeds {MAX_WHEEL_BYTES} bytes: {wheel.name}")
    print(f"Bundled {wheel.name} ({wheel.stat().st_size:,} bytes)")


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / ".gitignore").write_text("*\n", encoding="utf-8")
    with TemporaryDirectory(dir=OUTPUT) as staging:
        build_bundle(Path(staging))
        for old_wheel in OUTPUT.glob("rtl_studio-*.whl"):
            old_wheel.unlink()
        for artifact in Path(staging).iterdir():
            artifact.replace(OUTPUT / artifact.name)


if __name__ == "__main__":
    main()
