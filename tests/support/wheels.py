"""Build minimal importable wheels without invoking a packaging backend."""

from collections.abc import Mapping
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

__all__ = ["build_wheel", "build_wheel_from_source"]


def build_wheel(
    destination: Path,
    *,
    name: str = "fixture-plugin",
    version: str = "0.1.0",
    modules: Mapping[str, str],
) -> Path:
    """Write one deterministic wheel containing the given module initializers.

    Args:
        destination: Directory that receives the wheel.
        name: Distribution name.
        version: Distribution version.
        modules: Mapping of importable module name to its ``__init__.py`` source.

    Returns:
        The written wheel path.
    """
    distribution = name.replace("-", "_")
    info = f"{distribution}-{version}.dist-info"
    files = {
        f"{module.replace('.', '/')}/__init__.py": source
        for module, source in modules.items()
    }
    files[f"{info}/METADATA"] = (
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
    )
    files[f"{info}/WHEEL"] = (
        "Wheel-Version: 1.0\n"
        "Generator: apeiria-tests\n"
        "Root-Is-Purelib: true\n"
        "Tag: py3-none-any\n"
    )
    files[f"{info}/RECORD"] = "".join(f"{path},,\n" for path in files) + (
        f"{info}/RECORD,,\n"
    )
    destination.mkdir(parents=True, exist_ok=True)
    wheel = destination / f"{distribution}-{version}-py3-none-any.whl"
    with ZipFile(wheel, "w", ZIP_DEFLATED) as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    return wheel


def build_wheel_from_source(
    source: Path,
    destination: Path,
    *,
    name: str = "fixture-plugin",
    version: str = "0.1.0",
) -> Path:
    """Build a wheel from the top-level package directories under ``source``."""
    modules = {
        package.name: (package / "__init__.py").read_text()
        for package in sorted(source.iterdir())
        if package.is_dir()
        and not package.name.startswith(".")
        and (package / "__init__.py").is_file()
    }
    return build_wheel(
        destination,
        name=name,
        version=version,
        modules=modules,
    )
