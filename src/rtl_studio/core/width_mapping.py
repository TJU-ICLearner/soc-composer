"""Validate and render Verilog-2001 width mappings."""

import re

from .models import WidthMapping


def normalize_custom_pad(value: str, required_width: int) -> str:
    if required_width <= 0:
        raise ValueError("Custom padding width must be positive")
    if not isinstance(value, str):
        raise ValueError("Custom padding must be a binary string")
    pad = re.sub(r"\s+", "", value)
    if not pad:
        raise ValueError("Custom padding cannot be empty")
    match = re.fullmatch(r"([0-9]+)'[bB]([01xzXZ]+)", pad)
    if match:
        declared, pad = match.groups()
        if int(declared) != required_width:
            raise ValueError(f"Custom padding must declare width {required_width}")
    elif not re.fullmatch(r"[01xzXZ]+", pad):
        raise ValueError("Custom padding must be binary and contain only 0, 1, x or z")
    if len(pad) != required_width:
        raise ValueError(f"Custom padding must contain exactly {required_width} bits")
    return f"{required_width}'b{pad.lower()}"


def validate_width_mapping(mapping, sw, dw, msb=None, lsb=None, custom_pad="") -> tuple[bool, str, str]:
    if not isinstance(mapping, str) or mapping not in WidthMapping:
        return False, "Invalid width mapping", ""
    if not isinstance(sw, int) or not isinstance(dw, int) or min(sw, dw) <= 0:
        return False, "Source and destination widths must be positive integers", ""

    match mapping:
        case WidthMapping.FULL:
            if sw != dw:
                return False, f"Full mapping requires equal widths ({sw} and {dw})", ""
        case WidthMapping.EXTEND_ZERO | WidthMapping.EXTEND_SIGN | WidthMapping.EXTEND_CUSTOM:
            if dw <= sw:
                return False, "Extension requires a wider destination", ""
            if mapping == WidthMapping.EXTEND_CUSTOM:
                try:
                    return True, "", normalize_custom_pad(custom_pad, dw - sw)
                except ValueError as error:
                    return False, str(error), ""
        case WidthMapping.TRUNCATE:
            if dw >= sw:
                return False, "Truncation requires a narrower destination", ""
        case WidthMapping.PART_SELECT:
            if not isinstance(msb, int) or not isinstance(lsb, int) or not 0 <= lsb <= msb < sw:
                return False, "Part select bounds must satisfy 0 <= lsb <= msb < source width", ""
            if msb - lsb + 1 != dw:
                return False, "Part select width must match the destination width", ""
        case WidthMapping.BIT_SELECT:
            idx = lsb if lsb is not None else msb
            if dw != 1 or sw <= 1 or not isinstance(idx, int) or not 0 <= idx < sw:
                return False, "Bit select requires a valid index, a vector source and a one-bit destination", ""
    return True, "", ""


def render_mapping_expression(base_name, mapping, sw, dw, msb=None, lsb=None, custom_pad="") -> str:
    ok, message, pad = validate_width_mapping(mapping, sw, dw, msb, lsb, custom_pad)
    if not ok:
        raise ValueError(message)
    match mapping:
        case WidthMapping.FULL:
            return base_name
        case WidthMapping.EXTEND_ZERO:
            return f"{{{{{dw - sw}{{1'b0}}}}, {base_name}}}"
        case WidthMapping.EXTEND_SIGN:
            return f"{{{{{dw - sw}{{{base_name}[{sw - 1}]}}}}, {base_name}}}"
        case WidthMapping.EXTEND_CUSTOM:
            return f"{{{pad}, {base_name}}}"
        case WidthMapping.TRUNCATE:
            return f"{base_name}[{dw - 1}:0]"
        case WidthMapping.PART_SELECT:
            return f"{base_name}[{msb}:{lsb}]"
        case WidthMapping.BIT_SELECT:
            idx = lsb if lsb is not None else msb
            return f"{base_name}[{idx}]"
