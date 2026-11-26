"""Identify Python modules owned by one installed extension distribution."""

import ast
import json
import os
import re
from collections.abc import Callable, Iterable
from importlib.metadata import Distribution, distributions
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.parse import unquote, urlsplit

from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.inventory.availability import module_files
from apeiria.extensions.inventory.naming import canonical_name
from apeiria.extensions.types import ExtensionError

__all__ = [
    "configuration_owner",
    "distribution_modules",
    "extension_entries",
    "owners",
    "owns_module",
]

_IGNORED_ROOTS = {
    "build",
    "dist",
    "docs",
    "example",
    "examples",
    "node_modules",
    "scripts",
    "test",
    "tests",
    "venv",
}
MAX_INITIALIZER_SIZE = 256 * 1024
MAX_EDITABLE_FILES = 4096


def distribution_modules(
    distribution: Distribution, *, kind: Literal["plugin", "adapter"] = "plugin"
) -> tuple[str, ...]:
    """List top-level importable modules from a distribution's own file manifest."""
    files = distribution.files
    if files is None:
        return ()
    if kind == "adapter":
        return _adapter_modules(
            (
                str(entry),
                lambda entry=entry: _read_initializer(
                    Path(str(distribution.locate_file(entry)))
                ),
            )
            for entry in files
            if str(entry).endswith("/__init__.py")
        )
    return _file_modules(str(entry) for entry in files)


def extension_entries(
    distribution: Distribution,
) -> tuple[tuple[Literal["plugin", "adapter"], str], ...]:
    """Find statically identifiable NoneBot entries in one distribution.

    Plugin entries must assign ``__plugin_meta__`` from NoneBot's
    ``PluginMetadata``. Adapter entries use the existing initializer-level
    Adapter evidence. Source files are read from the distribution manifest and
    never imported.
    """
    plugins: set[str] = set()
    adapters: set[str] = set()
    files = distribution.files
    if files is not None:
        for entry in files:
            relative = PurePosixPath(str(entry))
            module = _source_module(str(entry))
            if module is None:
                continue
            if relative.name != "__init__.py" and len(relative.parts) != 1:
                continue
            path = Path(str(distribution.locate_file(entry)))
            try:
                with path.open("rb") as file:
                    source = file.read(MAX_INITIALIZER_SIZE + 1)
                if len(source) > MAX_INITIALIZER_SIZE:
                    continue
                tree = ast.parse(source)
            except OSError, SyntaxError, UnicodeError, ValueError:
                continue
            if _declares_plugin_metadata(tree):
                plugins.add(module)
        adapters.update(distribution_modules(distribution, kind="adapter"))
    editable_plugins, editable_adapters = _editable_entries(distribution)
    plugins.update(editable_plugins)
    adapters.update(editable_adapters)
    entries: list[tuple[Literal["plugin", "adapter"], str]] = []
    entries.extend(("plugin", module) for module in plugins)
    entries.extend(("adapter", module) for module in adapters)
    return tuple(sorted(entries))


def _source_module(entry: str) -> str | None:
    """Map one safe Python file in a distribution to its import path."""
    path = PurePosixPath(entry)
    if path.is_absolute() or ".." in path.parts:
        return None
    parts = list(path.parts)
    if not parts:
        return None
    if parts[-1] == "__init__.py":
        parts.pop()
    elif path.suffix == ".py":
        parts[-1] = path.stem
    else:
        return None
    if not parts or not all(_module_name(part) for part in parts):
        return None
    return ".".join(parts)


def _declares_plugin_metadata(tree: ast.Module) -> bool:
    """Recognize the documented PluginMetadata assignment without execution."""
    names: set[str] = set()
    modules: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            if node.module == "nonebot.plugin":
                names.update(
                    item.asname or item.name
                    for item in node.names
                    if item.name == "PluginMetadata"
                )
            elif node.module == "nonebot":
                modules.update(
                    item.asname or item.name
                    for item in node.names
                    if item.name == "plugin"
                )
        elif isinstance(node, ast.Import):
            modules.update(
                item.asname or "nonebot"
                for item in node.names
                if item.name == "nonebot.plugin"
            )
    return any(
        _is_plugin_metadata_assignment(node, names, modules) for node in tree.body
    )


def _is_plugin_metadata_assignment(
    node: ast.stmt, names: set[str], modules: set[str]
) -> bool:
    """Check one module-level assignment for a known metadata constructor."""
    value = _plugin_metadata_value(node)
    return _is_metadata_constructor(value, names, modules)


def _plugin_metadata_value(node: ast.stmt) -> ast.expr | None:
    """Read a top-level assignment value only for the metadata variable."""
    match node:
        case ast.Assign(targets=targets, value=value) if any(
            isinstance(target, ast.Name) and target.id == "__plugin_meta__"
            for target in targets
        ):
            return value
        case ast.AnnAssign(target=ast.Name(id="__plugin_meta__"), value=value):
            return value
        case _:
            return None


def _is_metadata_constructor(
    value: ast.expr | None, names: set[str], modules: set[str]
) -> bool:
    """Match calls through direct NoneBot imports and module aliases."""
    if not isinstance(value, ast.Call):
        return False
    function = value.func
    if isinstance(function, ast.Name):
        return function.id in names
    dotted = _dotted_name(function)
    return dotted in {f"{module}.PluginMetadata" for module in modules}


def _dotted_name(node: ast.expr) -> str | None:
    """Return one dotted AST name without evaluating its expression."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted_name(node.value)
        return f"{base}.{node.attr}" if base else None
    return None


def _file_modules(entries: Iterable[str]) -> tuple[str, ...]:
    """Project archive paths into their direct importable top-level roots."""
    roots: dict[str, set[PurePosixPath]] = {}
    for entry in entries:
        path = PurePosixPath(entry)
        if not path.parts:
            continue
        root = path.parts[0]
        if root.endswith((".dist-info", ".data", ".egg-info")):
            continue
        if root.endswith(".py"):
            module = root[:-3]
            if module != "__init__" and _module_name(module):
                roots.setdefault(module, set()).add(path)
            continue
        if not _module_name(root) or root.lower() in _IGNORED_ROOTS:
            continue
        roots.setdefault(root, set()).add(path)

    candidates = []
    for root, paths in roots.items():
        if any(path == PurePosixPath(root, "__init__.py") for path in paths) or any(
            path.suffix == ".py" for path in paths
        ):
            candidates.append(root)
    return tuple(sorted(candidates))


def _read_initializer(path: Path) -> bytes:
    """Read at most one byte past the supported initializer size."""
    with path.open("rb") as source:
        return source.read(MAX_INITIALIZER_SIZE + 1)


def _adapter_modules(
    entries: Iterable[tuple[str, Callable[[], bytes]]],
) -> tuple[str, ...]:
    """Find package-level Adapter declarations without importing source files."""
    result = set()
    for name, read in entries:
        path = PurePosixPath(name)
        parts = path.parts[:-1]
        if not parts or not all(_module_name(part) for part in parts):
            continue
        try:
            source = read()
            if len(source) > MAX_INITIALIZER_SIZE:
                continue
            tree = ast.parse(source)
        except OSError, ValueError, SyntaxError, UnicodeError:
            continue
        if _declares_adapter(tree):
            result.add(".".join(parts))
    return tuple(sorted(result))


def _declares_adapter(tree: ast.Module) -> bool:
    """Recognize a package-level Adapter declaration without importing it."""
    return any(
        (isinstance(node, ast.ClassDef) and node.name == "Adapter")
        or (
            isinstance(node, ast.ImportFrom)
            and any((item.asname or item.name) == "Adapter" for item in node.names)
        )
        for node in tree.body
    )


def _editable_entries(
    distribution: Distribution,
) -> tuple[set[str], set[str]]:
    """Discover entries from an editable distribution's source tree."""
    root = _editable_root(distribution)
    if root is None:
        return set(), set()
    base = root / "src" if (root / "src").is_dir() else root
    plugins: set[str] = set()
    adapters: set[str] = set()
    seen = 0
    for current, directories, files in os.walk(base):
        directories[:] = _editable_directories(directories)
        for name in files:
            if not name.endswith(".py"):
                continue
            seen += 1
            if seen > MAX_EDITABLE_FILES:
                message = "editable 源码文件过多，无法发现入口"
                raise ExtensionError(message)
            module = _editable_module(Path(current), name, base)
            if module is None:
                continue
            tree = _module_tree(Path(current) / name)
            if tree is None:
                continue
            if _declares_plugin_metadata(tree):
                plugins.add(module)
            if name == "__init__.py" and _declares_adapter(tree):
                adapters.add(module)
    return plugins, adapters


def _editable_directories(names: list[str]) -> list[str]:
    """Exclude generated, test and distribution metadata directories."""
    return [
        name
        for name in names
        if name not in _IGNORED_ROOTS
        and name != "__pycache__"
        and not name.startswith(".")
        and not name.endswith((".dist-info", ".egg-info"))
    ]


def _editable_module(current: Path, name: str, base: Path) -> str | None:
    """Map one editable source file to its import path."""
    relative = (current / name).relative_to(base)
    if name == "__init__.py":
        parts = relative.parent.parts
    elif len(relative.parts) == 1:
        parts = (relative.stem,)
    else:
        return None
    if not parts or not all(_module_name(part) for part in parts):
        return None
    return ".".join(parts)


def _module_tree(path: Path) -> ast.Module | None:
    """Parse one bounded Python source file without executing it."""
    try:
        source = path.read_bytes()
        if len(source) > MAX_INITIALIZER_SIZE:
            return None
        return ast.parse(source)
    except OSError, SyntaxError, UnicodeError, ValueError:
        return None


def _editable_root(distribution: Distribution) -> Path | None:
    """Resolve one verified editable source root from distribution metadata."""
    try:
        raw = distribution.read_text("direct_url.json")
    except OSError, UnicodeError:
        return None
    if not raw:
        return None
    try:
        origin = json.loads(raw)
    except ValueError as exc:
        message = "editable 发行包来源无效，无法发现入口"
        raise ExtensionError(message) from exc
    if not isinstance(origin, dict) or not origin.get("dir_info", {}).get("editable"):
        return None
    url = urlsplit(str(origin.get("url", "")))
    if url.scheme != "file" or url.netloc not in {"", "localhost"}:
        message = "editable 发行包来源无效，无法发现入口"
        raise ExtensionError(message)
    root = Path(unquote(url.path))
    if not root.is_dir():
        message = "editable 发行包源码不存在，无法发现入口"
        raise ExtensionError(message)
    return root


def _module_name(value: str) -> bool:
    """Accept Python identifier roots while excluding distribution metadata."""
    return re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value) is not None


def _normalize(value: str) -> str:
    """Normalize project names according to the package index convention."""
    return canonical_name(value)


def owns_module(distribution: Distribution, module: str) -> bool:
    """Prove a configured module belongs to this distribution's own files."""
    prefix = module.replace(".", "/")
    files = distribution.files or ()
    if any(
        str(path) == f"{prefix}.py" or str(path).startswith(f"{prefix}/")
        for path in files
    ):
        return True
    origin = json.loads(distribution.read_text("direct_url.json") or "{}")
    if not origin.get("dir_info", {}).get("editable"):
        return False
    url = urlsplit(origin.get("url", ""))
    if url.scheme != "file" or url.netloc not in {"", "localhost"}:
        message = "无法核对 editable 发行包的本地源码"
        raise ExtensionError(message)
    root = Path(unquote(url.path))
    if not root.is_dir():
        message = "editable 发行包源码不存在，无法核对模块归属"
        raise ExtensionError(message)
    return any(
        (base / f"{prefix}.py").is_file() or (base / prefix).is_dir()
        for base in (root / "src", root)
    )


def owners(root: Path, modules: Iterable[str]) -> dict[str, tuple[str, ...]]:
    """Read distribution claims in both the extension and application environments.

    File manifests and installed editable source roots provide ownership evidence.
    Duplicate claims remain explicit; a caller must not pick an arbitrary owner.
    This function does not lock or mutate either environment.
    """
    candidates = module_files(root, modules)
    result: dict[str, set[str]] = {}
    environment = Environment(root)
    installed = [
        *distributions(path=[str(environment.site_packages)]),
        *distributions(),
    ]
    try:
        for distribution in installed:
            name = distribution.metadata.get("Name")
            if not name:
                continue
            records = {str(path): path for path in distribution.files or ()}
            origin = json.loads(distribution.read_text("direct_url.json") or "{}")
            editable = None
            if origin.get("dir_info", {}).get("editable"):
                url = urlsplit(origin.get("url", ""))
                if url.scheme != "file" or url.netloc not in {"", "localhost"}:
                    raise ValueError  # noqa: TRY301 - unsupported source identity.
                editable = Path(unquote(url.path))
            for module, actual in candidates.items():
                prefix = module.replace(".", "/")
                native_paths = (f"{prefix}.py", f"{prefix}/__init__.py")
                claimed = any(
                    name in records
                    and Path(str(distribution.locate_file(records[name]))).resolve()
                    == actual
                    for name in native_paths
                )
                if editable is not None:
                    claimed = claimed or any(
                        (base / name).resolve() == actual
                        for base in (editable / "src", editable)
                        for name in native_paths
                    )
                if claimed:
                    result.setdefault(module, set()).add(_normalize(name))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ExtensionError("无法核对扩展发行包归属，请检查已安装元数据") from exc
    return {module: tuple(sorted(names)) for module, names in result.items()}


def configuration_owner(root: Path, module: str) -> str:
    """Resolve an entry to a proven package, built-in or instance-local source."""
    from apeiria.plugins import BUILTINS

    if any(module == name or module.startswith(f"{name}.") for name in BUILTINS):
        return "@builtin"
    claims = owners(root, (module,)).get(module, ())
    if len(claims) == 1:
        return claims[0]
    if claims:
        raise ExtensionError("多个发行包提供此入口，无法登记配置归属")
    path = root / module.replace(".", "/")
    if path.with_suffix(".py").is_file() or (path / "__init__.py").is_file():
        return "@local"
    raise ExtensionError("无法确认此入口的来源，请先安装或核对扩展")
