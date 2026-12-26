"""Analyze sources and select the boundary module of an imported IP."""

from pathlib import Path

from pyslang.ast import InstanceSymbol

from rtl_studio.parser.dependency import collect_rtl_files
from rtl_studio.parser.filelist import parse_filelist
from rtl_studio.parser.slang_parser import ParseResult, _compile, _read_sources, parse_files

from .models import IpPackage

__all__ = ["IpPackage", "read_ip_package"]


def _find_candidate_tops(package: IpPackage) -> list[str]:
    if not package.module_names:
        return []
    _, trees, _, _ = _read_sources(package.rtl_files, package.include_paths, package.defines)
    compilation = _compile(trees)
    roots = {
        instance.definition.name for instance in compilation.getRoot().topInstances
        if isinstance(instance, InstanceSymbol) and instance.isModule
    }
    return [name for name in package.module_names if name in roots] or list(package.module_names)


def read_ip_package(source, *, ip_name="", top_module="") -> tuple[IpPackage, ParseResult]:
    """Parse one IP in isolation and return its package and module definitions."""
    if isinstance(source, (str, Path)):
        path = Path(source).resolve()
        if path.is_dir():
            package = IpPackage(ip_name or path.name, "folder", rtl_files=collect_rtl_files([path]))
        elif path.suffix.lower() == ".f":
            filelist = parse_filelist(path)
            package = IpPackage(
                ip_name or (path.parent.name if path.stem == "filelist" else path.stem),
                "filelist",
                filelist_path=filelist.filelist_path,
                rtl_files=list(dict.fromkeys([*filelist.rtl_files, *filelist.resolve_library_files()])),
                include_paths=filelist.include_paths,
                defines=filelist.defines,
                diagnostics=filelist.warnings,
            )
        elif path.suffix.lower() in (".v", ".sv", ".vh", ".svh"):
            package = IpPackage(ip_name, "files", rtl_files=[str(path)])
        else:
            raise ValueError("IP source must be a .f filelist, a directory, or a list of RTL files")
    else:
        files = list(dict.fromkeys(str(Path(path).resolve()) for path in source))
        package = IpPackage(ip_name, "files", rtl_files=files)

    parsed = parse_files(package.rtl_files, package.include_paths, package.defines)
    package.diagnostics.extend(parsed.diagnostics)
    package.module_names = list(parsed.modules)
    package.candidate_tops = _find_candidate_tops(package)
    if top_module:
        package.top_module = top_module
        if top_module not in parsed.modules:
            package.diagnostics.append(f"Requested top module {top_module!r} was not found")
    elif package.candidate_tops:
        package.top_module = (
            package.ip_name if package.ip_name in package.candidate_tops else package.candidate_tops[0]
        )
    package.ip_name = package.ip_name or package.top_module or "ip"
    package.internal_modules = [name for name in package.module_names if name != package.top_module]
    return package, parsed
