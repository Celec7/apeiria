"""Resolve platform packages and their declarations."""

import importlib
from functools import cache
from types import ModuleType
from typing import TYPE_CHECKING

from apeiria.platforms.values import PlatformKey

if TYPE_CHECKING:
    from apeiria.messaging.adapters.content import ContentReader
    from apeiria.messaging.adapters.contracts import PlatformActions
    from apeiria.messaging.adapters.spec import AdapterSpec

_PACKAGES = {
    "onebot.v11": "onebot11",
    "onebot.v12": "onebot12",
    "milky": "milky",
    "qq": "qq",
    "satori": "satori",
    "discord": "discord",
    "feishu": "feishu",
    "webchat": "webchat",
}


def package_for(family: str) -> str:
    """Return the platform package name for one canonical family."""
    try:
        return _PACKAGES[family]
    except KeyError as exc:
        raise LookupError(family) from exc


def _platform_module(package: str, name: str) -> ModuleType | None:
    """Import one optional platform module without hiding its own failures."""
    module_name = f"{__package__}.{package}.{name}"
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name == module_name:
            return None
        raise


@cache
def spec_for(key: PlatformKey) -> AdapterSpec:
    """Build one platform's AdapterSpec from its own package."""
    try:
        package = package_for(key.family)
    except LookupError:
        from .spec_helpers import build

        return build(key)
    module = _platform_module(package, "spec")
    if module is None:
        from .spec_helpers import build

        return build(key)
    return module.spec(key)


@cache
def actions_for(key: PlatformKey) -> PlatformActions:
    """Build one platform's native actions from its own package."""
    from apeiria.messaging.adapters.base import BasePlatform

    try:
        package = package_for(key.family)
    except LookupError:
        return BasePlatform(spec_for(key))
    module = _platform_module(package, "actions")
    if module is None:
        return BasePlatform(spec_for(key))
    return module.build(key)


@cache
def content_for(key: PlatformKey) -> ContentReader | None:
    """Resolve one platform's optional native content readers."""
    try:
        package = package_for(key.family)
    except LookupError:
        return None
    module = _platform_module(package, "content")
    return None if module is None else module.READER


__all__ = ["actions_for", "content_for", "package_for", "spec_for"]
