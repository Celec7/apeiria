"""Resolve which configured native entries exist in the installed instance."""

from pathlib import Path

from apeiria.app_dependencies import BUILTINS
from apeiria.config.extensions import extension_modules, extension_records
from apeiria.config.models import Config
from apeiria.extensions.inventory.availability import available_modules
from apeiria.extensions.inventory.modules import owners as package_owners

__all__ = ["present_modules"]


def present_modules(settings: Config, root: Path) -> frozenset[str]:
    """Require existing files and installed ownership evidence for every entry."""
    present = available_modules(root, extension_modules(settings))
    ownership = package_owners(root, present)
    result = set()
    for section in ("plugins", "adapters"):
        for module, (owner, _) in extension_records(settings, section).items():
            if module not in present:
                continue
            if owner == "@builtin":
                if any(
                    module == name or module.startswith(f"{name}.") for name in BUILTINS
                ):
                    result.add(module)
            elif owner == "@local":
                source = root / module.replace(".", "/")
                if (
                    source.with_suffix(".py").is_file()
                    or (source / "__init__.py").is_file()
                ):
                    result.add(module)
            elif ownership.get(module) == (owner,):
                result.add(module)
    return frozenset(result)
