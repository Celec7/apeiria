"""Inspect native entry files without importing their parent packages."""

import json
import sys
from collections.abc import Iterable, Sequence
from importlib.machinery import PathFinder
from importlib.metadata import distributions
from pathlib import Path
from urllib.parse import unquote, urlsplit

from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.types import ExtensionError

__all__ = ["available_modules", "module_files"]


def available_modules(root: Path, modules: Iterable[str]) -> frozenset[str]:
    """Return entries discoverable on disk without executing extension code.

    The application, isolated environment and installed editable sources are
    inspected independently of sys.modules. Presence does not prove package
    ownership, dependency completeness, or successful native loading.

    Args:
        root: Instance directory containing local plugins and the extension project.
        modules: Fully qualified native entry names to inspect.

    Raises:
        ExtensionError: Installed editable provenance cannot be read safely.
    """
    return frozenset(module_files(root, modules))


def module_files(root: Path, modules: Iterable[str]) -> dict[str, Path]:
    """Resolve existing entry files without importing code or trusting sys.modules."""
    environment = Environment(root)
    paths = [str(root.resolve()), *sys.path, str(environment.site_packages)]
    paths.extend(_editable_paths(environment))
    PathFinder.invalidate_caches()
    return {
        module: path
        for module in modules
        if (path := _entry_file(module, paths)) is not None
    }


def _editable_paths(environment: Environment) -> list[str]:
    """Read installed editable roots without activating their import hooks."""
    result = []
    try:
        for distribution in distributions(path=[str(environment.site_packages)]):
            origin = json.loads(distribution.read_text("direct_url.json") or "{}")
            if not origin.get("dir_info", {}).get("editable"):
                continue
            url = urlsplit(origin.get("url", ""))
            if url.scheme != "file" or url.netloc not in {"", "localhost"}:
                raise ValueError  # noqa: TRY301 - unsupported editable provenance.
            source = Path(unquote(url.path))
            result.extend(
                str(base) for base in (source / "src", source) if base.is_dir()
            )
    except (ValueError, TypeError, AttributeError) as exc:
        message = "扩展 editable 来源无效，无法检查入口文件，请核对环境"
        raise ExtensionError(message) from exc
    return result


def _entry_file(module: str, paths: Sequence[str]) -> Path | None:
    """Resolve each package component without importing any parent initializer."""
    search = paths
    parts = module.split(".")
    for index in range(len(parts)):
        spec = PathFinder.find_spec(parts[index], search)
        if spec is None:
            return None
        if index < len(parts) - 1:
            if spec.submodule_search_locations is None:
                return None
            search = tuple(spec.submodule_search_locations)
    if spec.origin is not None and (path := Path(spec.origin)).is_file():
        return path.resolve()
    return None
