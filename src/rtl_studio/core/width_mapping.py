"""Validate and render Verilog-2001 width mappings."""

import re

from .models import WidthMapping

_DECIMAL = re.compile(r"[0-9][0-9_]*")
_BASED = re.compile(r"(?:(?P<size>[0-9][0-9_]*)\s*)?'(?P<signed>s?)(?P<base>[bodh])\s*(?P<digits>\S+)", re.I)
_DIGITS = {
    "b": re.compile(r"[01xz?][01xz?_]*"),
    "o": re.compile(r"[0-7xz?][0-7xz?_]*"),
    "d": re.compile(r"(?:[0-9][0-9_]*|[xz?]_*)"),
    "h": re.compile(r"[0-9a-fxz?][0-9a-fxz?_]*"),
}


def validate_literal(value: str, width: int | None, language: str = "sv") -> tuple[bool, str]:
    """Validate one integral HDL literal and report sizing diagnostics."""
    if width is not None and (type(width) is not int or width <= 0):
        return False, "Destination width must be positive"
    if not isinstance(value, str) or not value.strip():
        return False, "Expected a Verilog integral literal"
    value = value.strip().lower()
    if re.fullmatch(r"'[01xz]", value):
        if language.lower() not in {"sv", "systemverilog"}:
            return False, "Unbased unsized literals require SystemVerilog"
        return True, ""

    negative = value.startswith("-")
    token = value[1:].lstrip() if value.startswith(("-", "+")) else value
    declared = None
    try:
        if match := _BASED.fullmatch(token):
            size, base, digits = match.group("size", "base", "digits")
            if not _DIGITS[base].fullmatch(digits):
                return False, f"Invalid base-{dict(b=2, o=8, d=10, h=16)[base]} digits in literal"
            declared = int(size.replace("_", "")) if size else None
            if declared is not None and declared <= 0:
                return False, "Literal width must be positive"
            digits = digits.replace("_", "")
            if any(digit in digits for digit in "xz?"):
                # A single leading X/Z digit may fill even a partial digit in a sized literal.
                radix_bits = {"b": 1, "o": 3, "d": 1, "h": 4}[base]
                required = max(1, (len(digits.lstrip("0")) - 1) * radix_bits + 1)
            else:
                radix = {"b": 2, "o": 8, "d": 10, "h": 16}[base]
                required = int(digits, radix).bit_length()
            if declared is not None and required > declared:
                return False, f"Literal value overflows its declared {declared}-bit width"
        elif _DECIMAL.fullmatch(token):
            number = int(token.replace("_", ""))
            required = (max(0, number - 1).bit_length() + 1) if negative else number.bit_length()
        else:
            return False, "Expected a single Verilog integral literal with a positive size"
    except ValueError:
        return False, "Literal is too large to validate"

    if width is not None and required > width:
        return False, f"Literal value overflows the {width}-bit destination"
    if width is not None and declared is not None and declared != width:
        return True, f"Literal declares {declared} bits for a {width}-bit destination"
    return True, ""


def allowed_width_mappings(source, target):
    """Return selectable mappings for a resolved directional width mismatch."""
    if (source is None or target is None or not source.type_ok or not target.type_ok
            or source.direction == "INOUT" or target.direction == "INOUT"
            or source.width == target.width):
        return []
    if source.width < target.width:
        return [WidthMapping.EXTEND_ZERO, WidthMapping.EXTEND_SIGN, WidthMapping.EXTEND_CUSTOM]
    mappings = [WidthMapping.TRUNCATE, WidthMapping.PART_SELECT]
    if target.width == 1:
        mappings.append(WidthMapping.BIT_SELECT)
    return mappings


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


def render_mapping_expression(base_name, mapping, sw, dw, msb=None, lsb=None, custom_pad="", *, source_range=None) -> str:
    ok, message, pad = validate_width_mapping(mapping, sw, dw, msb, lsb, custom_pad)
    if not ok:
        raise ValueError(message)

    def index(offset):
        if source_range is None:
            return offset
        left, right = source_range
        return right + offset if left >= right else right - offset

    match mapping:
        case WidthMapping.FULL:
            return base_name
        case WidthMapping.EXTEND_ZERO:
            return f"{{{{{dw - sw}{{1'b0}}}}, {base_name}}}"
        case WidthMapping.EXTEND_SIGN:
            sign = base_name if sw == 1 and source_range is None else f"{base_name}[{index(sw - 1)}]"
            return f"{{{{{dw - sw}{{{sign}}}}}, {base_name}}}"
        case WidthMapping.EXTEND_CUSTOM:
            return f"{{{pad}, {base_name}}}"
        case WidthMapping.TRUNCATE:
            return f"{base_name}[{index(dw - 1)}:{index(0)}]"
        case WidthMapping.PART_SELECT:
            return f"{base_name}[{index(msb)}:{index(lsb)}]"
        case WidthMapping.BIT_SELECT:
            idx = lsb if lsb is not None else msb
            return f"{base_name}[{index(idx)}]"
