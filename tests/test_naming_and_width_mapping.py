import pytest

from rtl_studio.core.models import InstanceDefinition, Net, WidthMapping
from rtl_studio.core.naming import (
    is_scope_name_available, is_valid_identifier, sanitize_identifier, suggest_inout_net_name,
    suggest_instance_name, suggest_net_name, suggest_top_port_name,
)
from rtl_studio.core.project import Project
from rtl_studio.core.width_mapping import normalize_custom_pad, render_mapping_expression, validate_width_mapping


@pytest.mark.parametrize("name", ["module", "always_ff", "uwire", "nettype", "checker", "soft", "TOP", "ToP", "9bit", "x$y", "测试"])
def test_invalid_identifiers(name):
    assert not is_valid_identifier(name)
    assert is_valid_identifier(sanitize_identifier(name))


@pytest.mark.parametrize(("raw", "expected"), [("%%%","sig"), ("foo- bit", "foo_bit"), ("9x","n_9x"), ("TOP","n_TOP"), ("case","n_case")])
def test_sanitize(raw, expected):
    assert sanitize_identifier(raw) == expected


def test_shared_scope_and_suggestions():
    project = Project()
    project.instances["u_fifo"] = InstanceDefinition("u_fifo", "fifo")
    project.add_top_port("data", "input")
    project.nets["n0"] = Net("n0", "u_fifo_2")
    assert suggest_instance_name(project, "fifo") == "u_fifo_3"
    assert suggest_net_name(project, "TOP:data", "u_fifo.a") == "data"
    assert suggest_net_name(project, "u_fifo.data", "u_fifo.a") == "u_fifo_data"
    assert suggest_top_port_name(project, "u_fifo", "data") == "u_fifo_data"
    assert suggest_top_port_name(project, "u_fifo", "TOP") == "top_port"
    project.nets["n1"] = Net("n1", "u_fifo_data")
    assert suggest_net_name(project, "u_fifo.data", "u_fifo.a") == "data_1"
    assert suggest_inout_net_name(project, "u_fifo.data", "u_other.bus") == "u_other_bus"
    assert not is_scope_name_available(project, "u_fifo")
    assert is_scope_name_available(project, "u_fifo", ignore_instance="u_fifo")
    assert is_scope_name_available(project, "u_fifo_data", ignore_net_id="n1")
    assert is_scope_name_available(project, "data", allow_top_port="data")
    with pytest.raises(ValueError):
        project.add_top_port("u_fifo_2", "output")


@pytest.mark.parametrize(("mapping", "sw", "dw", "msb", "lsb", "pad", "expression"), [
    (WidthMapping.FULL, 2, 2, None, None, "", "sig"),
    (WidthMapping.EXTEND_ZERO, 2, 4, None, None, "", "{{2{1'b0}}, sig}"),
    (WidthMapping.EXTEND_SIGN, 2, 4, None, None, "", "{{2{sig[1]}}, sig}"),
    (WidthMapping.EXTEND_CUSTOM, 2, 4, None, None, "2'B1X", "{2'b1x, sig}"),
    (WidthMapping.TRUNCATE, 4, 2, None, None, "", "sig[1:0]"),
    (WidthMapping.PART_SELECT, 4, 2, 2, 1, "", "sig[2:1]"),
    (WidthMapping.BIT_SELECT, 4, 1, 3, 2, "", "sig[2]"),
    (WidthMapping.BIT_SELECT, 4, 1, 3, None, "", "sig[3]"),
])
def test_width_mapping_render(mapping, sw, dw, msb, lsb, pad, expression):
    assert mapping in WidthMapping.DESCRIPTIONS
    assert validate_width_mapping(mapping, sw, dw, msb, lsb, pad)[0]
    assert render_mapping_expression("sig", mapping, sw, dw, msb, lsb, pad) == expression


@pytest.mark.parametrize(("mapping", "sw", "dw", "msb", "lsb"), [
    ("FULL", 3, 4, None, None), ("FULL", 0, 0, None, None),
    ("EXTEND_ZERO", 4, 3, None, None), ("EXTEND_SIGN", 4, 4, None, None),
    ("EXTEND_CUSTOM", 4, 4, None, None), ("TRUNCATE", 4, 5, None, None),
    ("PART_SELECT", 4, 2, None, 1), ("PART_SELECT", 4, 2, 4, 3),
    ("PART_SELECT", 4, 2, 1, -1), ("PART_SELECT", 4, 2, 1, 2),
    ("PART_SELECT", 4, 1, 2, 1), ("BIT_SELECT", 4, 1, None, None),
    ("BIT_SELECT", 4, 1, -1, None), ("BIT_SELECT", 4, 1, None, 4),
    ("BIT_SELECT", 1, 1, 0, None), ("BIT_SELECT", 4, 2, 0, None),
])
def test_invalid_mapping(mapping, sw, dw, msb, lsb):
    assert not validate_width_mapping(mapping, sw, dw, msb, lsb)[0]
    with pytest.raises(ValueError):
        render_mapping_expression("sig", mapping, sw, dw, msb, lsb)


@pytest.mark.parametrize(("value", "width", "normalized"), [
    (" 1 0 ", 2, "2'b10"), ("2'B1x", 2, "2'b1x"), (" Z X \n", 2, "2'bzx"),
])
def test_normalize_custom_pad(value, width, normalized):
    assert normalize_custom_pad(value, width) == normalized
    assert validate_width_mapping("EXTEND_CUSTOM", 1, 3, custom_pad=value) == (True, "", normalized)


@pytest.mark.parametrize(("value", "width"), [
    ("", 2), ("10", 3), ("3'b10", 2), ("2'd2", 2), ("2'b12", 2), ("abc", 3), ("0", 0),
])
def test_invalid_pad(value, width):
    with pytest.raises(ValueError):
        normalize_custom_pad(value, width)
