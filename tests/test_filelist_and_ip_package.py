import json
import shutil
from pathlib import Path

import pytest

from rtl_studio.core.ip_package import IpPackage
from rtl_studio.core.models import ProjectSettings
from rtl_studio.core.project import Project
from rtl_studio.generator.wrapper_gen import WrapperGenerator
from rtl_studio.parser.filelist import parse_filelist, resolve_library_files


def write(root, name, contents=""):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    return path


def test_filelist_paths_metadata_and_cycle(tmp_path):
    root = write(tmp_path, "sources.f", """
        # Project sources
        "$RTL_ROOT/with spaces.sv" // line comment
        "${SUB_DIR}/literal/* stars */#chip.sv"
        -f nested/invocation.f
        -F nested/local.f
        +incdir+a+b+a -I inc -I"inc space"
        +define+FOO=1+BAR -D ONE=1 -DTWO=2 -DBAR
        -D'URL="https://site/#tag"'
        -v libs/explicit.v -y libs +libext+.sv+.v
        +acc +v2k -timescale 1ns/1ps -sverilog -sv -top my_top
        /* Block comment across
           -f nonexistent.f */
        glob/*.sv glob/m?.v "glob/literal?.sv" glob/none?.sv
        "$UNSET/unknown.sv" -I missing_dir absent.sv
    """)
    write(tmp_path, "nested/invocation.f", "invocation.v -F deeper/child.f\n")
    write(tmp_path, "nested/deeper/child.f", "child.sv -f shared.f\n")
    write(tmp_path, "shared.f", "shared.sv -f ./sources.f\n")
    write(tmp_path, "nested/local.f", "local.sv -I . -F deeper/child.f\n")
    expected = [
        "rtl/with spaces.sv", "rtl/literal/* stars */#chip.sv", "invocation.v",
        "nested/deeper/child.sv", "shared.sv", "nested/local.sv", "glob/a.sv", "glob/b.sv",
        "glob/literal?.sv", "glob/m1.v", "glob/m2.v",
    ]
    for name in reversed(expected):
        write(tmp_path, name)
    for name in ("a", "b", "inc", "inc space"):
        (tmp_path / name).mkdir()
    for name in ("explicit.v", "b.v", "a.sv", "header.svh", "nested/other.sv"):
        write(tmp_path, f"libs/{name}")

    contents = root.read_bytes()
    result = parse_filelist(root, env={"RTL_ROOT": str(tmp_path / "rtl"), "SUB_DIR": "rtl"})
    assert result.filelist_path == str(root)
    assert result.rtl_files == [str(tmp_path / name) for name in [*expected, "$UNSET/unknown.sv", "absent.sv"]]
    assert result.nested_filelists == [str(tmp_path / name) for name in (
        "nested/invocation.f", "nested/deeper/child.f", "shared.f", "sources.f", "nested/local.f",
    )]
    assert result.include_paths == [str(tmp_path / name) for name in ("nested", "a", "b", "inc", "inc space", "missing_dir")]
    assert result.defines == ["FOO=1", "BAR", "ONE=1", "TWO=2", 'URL="https://site/#tag"']
    assert result.lib_files == [str(tmp_path / "libs/explicit.v")]
    assert result.lib_dirs == [str(tmp_path / "libs")]
    assert result.lib_exts == [".sv", ".v"]
    libraries = [str(tmp_path / f"libs/{name}") for name in ("explicit.v", "a.sv", "b.v")]
    assert result.resolve_library_files() == resolve_library_files(result) == libraries
    assert result.ignored_flags == ["+acc", "+v2k", "-timescale", "-sverilog", "-sv", "-top"]
    for warning in ("cycle", "$UNSET", "no files match", "missing directory", "absent.sv"):
        assert any(warning in item for item in result.warnings)
    assert not any("nonexistent.f" in item for item in result.warnings)
    assert root.read_bytes() == contents


def test_filelist_explicit_base_keeps_f_and_capital_f_contexts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = write(tmp_path, "lists/source.f", "-f child.f -F child.f -F ../child.f $FROM_ENV\n")
    write(tmp_path, "child.f", "src.v\n")
    write(tmp_path, "lists/child.f", "src.v\n")
    invocation_rtl = write(tmp_path, "src.v")
    local_rtl = write(tmp_path, "lists/src.v")
    env_rtl = write(tmp_path, "env.sv")
    monkeypatch.setenv("FROM_ENV", env_rtl.name)

    result = parse_filelist(root.relative_to(tmp_path), base_dir=".")
    assert result.rtl_files == [str(invocation_rtl), str(local_rtl), str(env_rtl)]
    assert result.nested_filelists == [str(tmp_path / "child.f"), str(tmp_path / "lists/child.f")]
    assert result.warnings == []


def test_hierarchical_filelist_import_uses_ip_preprocessor_and_only_places_top(tmp_path):
    filelist = write(tmp_path, "dma_ip.f", "+incdir+include +define+DATA_W=64\ndma_top.sv dma_ctrl.sv dma_fifo.sv\n")
    header = write(tmp_path, "include/dma_width.svh", "`define DMA_BUS [`DATA_W-1:0]\n")
    top = write(tmp_path, "dma_top.sv", """
        `include "dma_width.svh"
        module dma_top(input logic `DMA_BUS data, output logic `DMA_BUS result);
            dma_ctrl ctrl();
            dma_fifo fifo();
            assign result = data;
        endmodule
    """)
    ctrl = write(tmp_path, "dma_ctrl.sv", "module dma_ctrl; endmodule\n")
    fifo = write(tmp_path, "dma_fifo.sv", "module dma_fifo; endmodule\n")
    before = {path: path.read_bytes() for path in (filelist, header, top, ctrl, fifo)}
    project = Project(settings=ProjectSettings(include_paths=[str(header.parent)], defines=["-DDATA_W=64"]))

    ip = project.import_ip(filelist, auto_instantiate=True)

    assert isinstance(ip, IpPackage)
    assert IpPackage.from_dict(ip.to_dict()) == ip
    assert project.ip_packages == {"dma_ip": ip}
    assert ip.top_module == "dma_top"
    assert ip.candidate_tops == ["dma_top"]
    assert set(ip.module_names) == {"dma_top", "dma_ctrl", "dma_fifo"}
    assert ip.internal_modules == ["dma_ctrl", "dma_fifo"]
    assert ip.rtl_files == [str(top), str(ctrl), str(fifo)]
    assert ip.include_paths == project.settings.include_paths == [str(header.parent)]
    assert ip.defines == ["DATA_W=64"]
    assert project.settings.defines == ["-DDATA_W=64"]
    assert project.settings.filelists == [str(filelist)]
    assert str(header) in project.source_fingerprints
    assert list(project.modules) == ip.module_names
    assert list(project.instances) == ["u_dma_top"]
    instance = project.instances["u_dma_top"]
    assert instance.module_name == "dma_top"
    assert {port.port_name: port.width for port in instance.resolved_ports} == {"data": 64, "result": 64}
    assert {path: path.read_bytes() for path in before} == before


def test_two_connected_ips_generate_wrapper_and_relocate(tmp_path):
    design = tmp_path / "design"
    a = write(design, "a/ip_a.f", "+incdir+include +define+LINK_W=8\nip_a.sv\n")
    b = write(design, "b/ip_b.f", "+incdir+include +define+LINK_W=8\nip_b.sv\n")
    write(design, "a/include/width.svh", "`define LINK_RANGE [`LINK_W-1:0]\n")
    write(design, "b/include/width.svh", "`define LINK_RANGE [`LINK_W-1:0]\n")
    write(design, "a/ip_a.sv", '`include "width.svh"\nmodule ip_a(output wire `LINK_RANGE value); endmodule\n')
    write(design, "b/ip_b.sv", '`include "width.svh"\nmodule ip_b(input wire `LINK_RANGE value); endmodule\n')
    project = Project("Connected IPs")
    ip_a = project.import_ip(a, auto_instantiate=True, instance_name="producer")
    ip_b = project.import_ip(b, auto_instantiate=True, instance_name="consumer")
    connection = project.connection_engine.connect("producer.value", "consumer.value")
    wrapper = WrapperGenerator.generate(project)
    assert "ip_a producer (" in wrapper
    assert "ip_b consumer (" in wrapper
    assert project.settings.defines == ["LINK_W=8"]

    target = project.save(design / "connected.rtlis")
    raw = json.loads(target.read_text())
    assert raw["settings"]["filelists"] == ["a/ip_a.f", "b/ip_b.f"]
    assert [(item["filelist_path"], item["rtl_files"], item["include_paths"]) for item in raw["ip_packages"]] == [
        ("a/ip_a.f", ["a/ip_a.sv"], ["a/include"]), ("b/ip_b.f", ["b/ip_b.sv"], ["b/include"]),
    ]
    moved = tmp_path / "moved"
    shutil.move(design, moved)
    loaded = Project.load(moved / target.name)
    assert loaded.settings.filelists == [str(moved / "a/ip_a.f"), str(moved / "b/ip_b.f")]
    assert loaded.connections == {connection.conn_id: connection}
    assert loaded.instances == project.instances

    def relocate(value):
        return str(moved / Path(value).relative_to(design))

    for old in (ip_a, ip_b):
        assert loaded.ip_packages[old.ip_name] == IpPackage.from_dict({
            **old.to_dict(),
            "filelist_path": relocate(old.filelist_path),
            "rtl_files": [relocate(path) for path in old.rtl_files],
            "include_paths": [relocate(path) for path in old.include_paths],
        })
    assert "ip_b consumer (" in WrapperGenerator.generate(loaded)
    loaded.remove_ip("ip_a", remove_instances=True)
    assert list(loaded.instances) == ["consumer"]
    assert not loaded.connections
    assert list(loaded.ip_packages) == ["ip_b"]


def test_folder_and_file_import_allow_top_selection_and_atomic_failure(tmp_path):
    sources = tmp_path / "preferred"
    first = write(sources, "a.sv", "module first; endmodule\n")
    preferred = write(sources, "b.sv", "module preferred; endmodule\n")
    project = Project()
    ip = project.import_ip(sources, auto_instantiate=True, instance_name="placed")
    assert ip.source_kind == "folder"
    assert ip.candidate_tops == ["first", "preferred"]
    assert ip.top_module == "preferred"
    assert project.instances["placed"].module_name == "preferred"
    project.set_ip_top_module(ip.ip_name, "first")
    assert ip.top_module == "first"
    assert ip.internal_modules == ["preferred"]
    with pytest.raises(ValueError, match="missing"):
        project.set_ip_top_module(ip.ip_name, "missing")
    assert project.remove_ip(ip.ip_name) == ip
    assert list(project.instances) == ["placed"]

    with pytest.raises(ValueError, match="placed"):
        project.import_ip([first, preferred], top_module="first", auto_instantiate=True, instance_name="placed")
    assert project.ip_packages == {}
    assert list(project.instances) == ["placed"]
    assert list(project.modules) == ["first", "preferred"]
    imported = project.import_ip([first, preferred], top_module="first", auto_instantiate=True)
    assert imported.ip_name == imported.top_module == "first"
    assert imported.source_kind == "files"
    assert imported.filelist_path == ""
    assert project.instances["u_first"].module_name == "first"


def test_recursive_modules_fall_back_to_declared_order(tmp_path):
    recursive = write(tmp_path, "recursive.sv", "module a; b u(); endmodule module b; a u(); endmodule\n")
    ip = Project().import_ip([recursive])
    assert ip.candidate_tops == ["a", "b"]
    assert ip.top_module == "a"


def test_legacy_rtlis_and_ldrit_default_to_no_ip_packages(tmp_path):
    example = Path(__file__).resolve().parents[1] / "examples/acceptance_example/acceptance_example.rtlis"
    old = write(tmp_path, "legacy.ldrit", json.dumps({
        "format": Project.LEGACY_FORMAT,
        "settings": {"rtl_files": ["rtl/example.v"]},
    }))
    for path in (example, old):
        loaded = Project.load(path)
        assert loaded.ip_packages == {}
        assert loaded.settings.filelists == []
