import json
import os
import shutil

import pytest

from rtl_studio.core.models import (
    Connection, ModuleDefinition, NetType, PortInfo, PortTypeStatus, ProjectSettings,
    TopPort, Waiver, make_inst_ref, make_top_ref, parse_endpoint_ref,
)
from rtl_studio.core.project import Project


def test_endpoint_and_model_round_trip():
    assert parse_endpoint_ref(make_inst_ref("u_fifo", "data")) == (False, "u_fifo", "data")
    assert parse_endpoint_ref(make_top_ref("data")) == (True, "TOP", "data")
    with pytest.raises(ValueError):
        parse_endpoint_ref("invalid")
    module = ModuleDefinition("m", ports=[PortInfo("a", "input", 4, "[0:3]", extra={"unit": 1})])
    assert ModuleDefinition.from_dict(module.to_dict()) == module
    assert module.ports[0].effective_range == "[0:3]"
    assert PortInfo("a", "input", 4).effective_range == "[3:0]"
    assert not PortInfo("b", "output", 4, type_status=PortTypeStatus.UNSUPPORTED_TYPE).type_ok
    assert TopPort("a", "input", width=0).type_ok is False
    assert Waiver("R1", "", "").waiver_id == "R1|*|*"
    assert Connection.from_dict({"conn_id": "1", "source": "u.o", "destination": "u.i", "net_id": "n"}).mapping_custom == ""


def test_atomic_save_and_relative_paths(tmp_path, monkeypatch):
    original = tmp_path / "original"
    original.mkdir()
    source = original / "design.sv"
    source.write_text("module m; endmodule\n")
    project = Project("整合", settings=ProjectSettings(
        rtl_files=[str(source)], include_paths=[str(original)], file_order=[str(source)],
        output_dir=str(tmp_path / "external"),
    ))
    project.modules["m"] = ModuleDefinition("m", str(source))
    project.source_fingerprints[str(source)] = (1.0, "hash")
    project.add_top_port("a", "input")
    target = original / "design.rtlis"
    seen = []
    replace = os.replace

    def inspect_replace(temp, destination):
        seen.append((temp, destination))
        assert json.loads(temp.read_text())["project_name"] == "整合"
        replace(temp, destination)

    monkeypatch.setattr(os, "replace", inspect_replace)
    assert project.save(target) == target
    assert seen == [(original / "design.rtlis.tmp", target)]
    assert not project.dirty
    assert "整合" in target.read_text()
    raw = json.loads(target.read_text())
    assert raw["settings"]["rtl_files"] == ["design.sv"]
    assert raw["settings"]["include_paths"] == ["."]
    assert raw["settings"]["output_dir"] == str(tmp_path / "external")
    assert raw["modules"][0]["source_file"] == "design.sv"
    assert raw["source_fingerprints"] == {"design.sv": [1.0, "hash"]}
    relocated = tmp_path / "moved"
    shutil.move(original, relocated)
    loaded = Project.load(relocated / target.name)
    assert loaded.settings.rtl_files == [str(relocated / source.name)]
    assert loaded.settings.file_order == [str(relocated / source.name)]
    assert loaded.modules["m"].source_file == str(relocated / source.name)
    assert loaded.source_fingerprints == {str(relocated / source.name): (1.0, "hash")}
    assert loaded.top_ports == project.top_ports
    assert loaded.undo() is None


def test_failed_save_keeps_previous_file_and_dirty_flag(tmp_path, monkeypatch):
    path = tmp_path / "p.rtlis"
    project = Project()
    project.save(path)
    previous = path.read_bytes()
    project.add_top_port("in_data", "input")

    def failure(*args):
        raise OSError("disk failure")

    monkeypatch.setattr(os, "replace", failure)
    with pytest.raises(OSError, match="disk failure"):
        project.save()
    assert path.read_bytes() == previous
    assert not path.with_suffix(".rtlis.tmp").exists()
    assert project.dirty


def test_legacy_load_and_save(tmp_path):
    file = tmp_path / "old.ldrit"
    file.write_text(json.dumps({
        "format": Project.LEGACY_FORMAT, "project_name": "Legacy",
        "settings": {"rtl_files": ["rtl/first.v"]},
        "nets": {"n0": {"net_name": "n0", "net_type": "UNRECOGNIZED"}},
        "connections": [{
            "conn_id": "c0", "source": "a.o", "destination": "b.i", "net_id": "n0",
        }],
    }))
    loaded = Project.load(file)
    assert loaded.nets["n0"].net_type == NetType.NORMAL
    assert loaded.connections["c0"].mapping_custom == ""
    assert loaded.settings.gui_state == {}
    assert loaded.settings.generator_options == {"emit_header": True, "include_drc_status": True}
    assert loaded.settings.rtl_files == [str(tmp_path / "rtl/first.v")]
    saved = loaded.save(tmp_path / "new.rtlis")
    assert json.loads(saved.read_text())["format"] == Project.FORMAT


def test_undo_and_redo_are_capped_at_200_entries():
    project = Project()
    for index in range(205):
        project.add_waiver("R", f"u_{index}")
    assert len(project._undo_stack) == 200
    for _ in range(200):
        assert project.undo() == "Add waiver"
    assert project.undo() is None
    assert len(project.waivers) == 5
    with project.transaction("No changes"):
        pass
    for _ in range(200):
        assert project.redo() == "Add waiver"
    assert len(project.waivers) == 205
    assert project.redo() is None
    project.undo()
    project.add_waiver("V")
    assert project.redo() is None
    project.logs.extend(range(2100))
    assert len(project.logs) == 2000
    assert project.logs[0] == 100


def test_nested_transaction_failure_rolls_back_all_edits():
    project = Project()
    with pytest.raises(ValueError):
        with project.transaction("Outer"):
            project.add_top_port("a", "input")
            with project.transaction("Inner"):
                project.add_top_port("b", "output")
                raise ValueError("broken")
    assert project.top_ports == {}
    assert project.undo() is None
    assert not project.dirty
    with project.transaction("Successful"):
        project.add_top_port("a", "input")
        project.add_top_port("b", "output")
    assert project.undo() == "Successful"
    assert project.top_ports == {}
    assert project.redo() == "Successful"
    assert list(project.top_ports) == ["a", "b"]


def test_crud_keeps_order_and_cascades_references():
    project = Project()
    project.modules["m"] = ModuleDefinition("m", ports=[PortInfo("a", "input", 1), PortInfo("z", "output", 1)])
    a = project.add_instance("m")
    b = project.add_instance("m")
    engine = project.connection_engine
    top = engine.output_to_top_port(f"{a.instance_name}.z")
    connection = engine.connect(f"{a.instance_name}.z", f"{b.instance_name}.a")
    engine.set_tie_off(f"{a.instance_name}.a", "1'b0")
    project.add_waiver("R", a.instance_name, "a", "narrow")
    project.add_waiver("R", a.instance_name, "*", "instance")
    project.add_waiver("R", "*", "*", "rule")
    project.add_waiver("R", a.instance_name, "a", "updated")
    assert project.find_waiver("R", a.instance_name, "a").reason == "updated"
    assert project.find_waiver("R", a.instance_name, "z").reason == "instance"
    assert project.find_waiver("R", b.instance_name, "a").reason == "rule"
    project.rename_instance(a.instance_name, "renamed")
    assert list(project.instances) == ["renamed", b.instance_name]
    assert connection.source == "renamed.z"
    assert project.nets[connection.net_id].driver == "renamed.z"
    assert project.tie_offs == {"renamed.a": "1'b0"}
    assert project.remove_waiver("R|renamed|a").reason == "updated"
    project.edit_top_port(top.port_name, "exported", description="Exported signal")
    assert "TOP:exported" in project.nets[connection.net_id].sinks
    project.add_top_port("first", "input")
    project.move_top_port("first", 0)
    assert list(project.top_ports) == ["first", "exported"]
    project.remove_top_port("first")
    assert project.top_ports["exported"].order == 0
    project.remove_instance("renamed")
    assert project.connections == project.nets == project.tie_offs == {}
    assert list(project.top_ports) == ["exported"]
