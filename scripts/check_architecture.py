#!/usr/bin/env python3
"""Enforce architecture budgets, import direction, casts and public API manifests."""

import ast
import importlib
import inspect
import json
import subprocess
import sys
import typing
from collections.abc import Iterator
from pathlib import Path

from apeiria import harness, messaging, models, webtools

ROOT = Path(__file__).resolve().parents[1]
METHOD_BUDGET = 20
FUNCTION_BUDGET = 150
CAPABILITY_DEPTH = 3
PACKAGE = ROOT / "apeiria"
ROUTES = PACKAGE / "web" / "routes"
FAILURES: list[str] = []

OWNER_METHOD_EXEMPTIONS = {
    ("messaging/messages/service.py", "Messages"),
    ("harness/runtime/service.py", "Harness"),
}
FUNCTION_LENGTH_EXEMPTIONS = {
    ("harness/execution/runner.py", "_loop"),
    ("harness/context/contexts.py", "_prepare_heuristic"),
    ("harness/attention/service.py", "_begin"),
    ("retrieval/search.py", "search"),
    ("messaging/attachments/store.py", "collect"),
    ("messaging/sender/service.py", "__call__"),
}
ROUTE_AUTH_EXEMPTIONS = {"__init__.py", "auth.py", "common.py"}
VALUE_ENTRIES = frozenset({"apeiria.harness.types", "apeiria.harness.ports"})
CAPABILITIES = frozenset(
    path.name
    for path in (PACKAGE / "harness").iterdir()
    if path.is_dir() and (path / "__init__.py").exists()
)
CAST_BOUNDARIES = (
    PACKAGE / "models" / "protocols",
    PACKAGE / "models" / "pricing",
    PACKAGE / "messaging" / "adapters",
    PACKAGE / "messaging" / "native",
)
PUBLIC_ENTRIES = (
    "apeiria/models/__init__.py",
    "apeiria/models/config/__init__.py",
    "apeiria/models/catalog/__init__.py",
    "apeiria/models/embedding/__init__.py",
    "apeiria/models/ledger/__init__.py",
    "apeiria/models/pricing/__init__.py",
    "apeiria/messaging/__init__.py",
    "apeiria/messaging/attachments/__init__.py",
    "apeiria/messaging/sender/__init__.py",
    "apeiria/messaging/subjects/__init__.py",
    "apeiria/messaging/traits/__init__.py",
    "apeiria/access/__init__.py",
    "apeiria/memory/__init__.py",
    "apeiria/retrieval/__init__.py",
    "apeiria/superusers/__init__.py",
    "apeiria/reminders/__init__.py",
    "apeiria/text/__init__.py",
    "apeiria/webtools/__init__.py",
)
FORBIDDEN_ROOTS = (
    "apeiria.harness.execution.runner",
    "apeiria.harness.runtime.service",
    "apeiria.models.service",
    "apeiria.messaging.sender",
    "apeiria.messaging.messages",
    "apeiria.messaging.sender.service",
    "apeiria.messaging.attachments.store",
    "apeiria.access.service",
    "apeiria.memory.service",
    "apeiria.memory.maintenance",
    "apeiria.retrieval.index",
    "apeiria.superusers.service",
    "apeiria.reminders.service",
    "apeiria.webtools.service",
    "apeiria.extensions.service",
    "apeiria.updates.inspect.releases",
    "httpx",
    "sqlalchemy",
)
RUNTIME_OWNERS = {
    "apeiria.messaging.messages": {
        "apeiria/assembly/build.py",
        "apeiria/assembly/state.py",
        "apeiria/cli/attachments.py",
    },
    "apeiria.models.service": {
        "apeiria/assembly/build.py",
        "apeiria/assembly/state.py",
    },
    "apeiria.messaging.attachments.store": {
        "apeiria/app.py",
        "apeiria/assembly/build.py",
        "apeiria/assembly/state.py",
        "apeiria/cli/attachments.py",
        "apeiria/messaging/factory.py",
    },
}


def fail(message: str) -> None:
    """Record one contract violation."""
    FAILURES.append(message)


def relative(path: Path) -> str:
    """Return a stable package-relative path."""
    return path.relative_to(PACKAGE).as_posix()


def trees() -> Iterator[tuple[Path, ast.Module]]:
    """Yield every non-migration package module and its tree."""
    for path in sorted(PACKAGE.rglob("*.py")):
        if "migrations" not in path.parts:
            yield path, ast.parse(path.read_text())


def package_imports(body: list[ast.stmt]) -> Iterator[ast.ImportFrom]:
    """Yield module-level imports, including TYPE_CHECKING and class bodies."""
    for node in body:
        if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test):
            yield from package_imports(node.body)
            continue
        if isinstance(node, ast.ClassDef):
            yield from package_imports(node.body)
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(node, ast.ImportFrom) and not node.level and node.module:
            yield node


def runtime_imports(body: list[ast.stmt]) -> Iterator[ast.ImportFrom]:
    """Yield imports that execute outside TYPE_CHECKING."""
    for node in body:
        if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test):
            continue
        if isinstance(node, ast.ClassDef):
            yield from runtime_imports(node.body)
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(node, ast.ImportFrom) and not node.level and node.module:
            yield node


def modules() -> dict[str, Path]:
    """Map every importable package module to its source."""
    return {
        ".".join(path.with_suffix("").relative_to(ROOT).parts).removesuffix(
            ".__init__"
        ): path
        for path in PACKAGE.rglob("*.py")
    }


def administrator_dependency(path: Path) -> bool:
    """Return whether a router installs the administrator dependency."""
    for node in ast.parse(path.read_text()).body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(
            isinstance(target, ast.Name) and target.id == "router"
            for target in node.targets
        ):
            continue
        value = node.value
        if not isinstance(value, ast.Call):
            continue
        for keyword in value.keywords:
            if keyword.arg == "dependencies" and "administrator" in ast.unparse(
                keyword.value
            ):
                return True
    return False


def check_owner_methods() -> None:
    """Reject unreviewed forwarding facades."""
    seen = set()
    for path, tree in trees():
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            methods = [
                item
                for item in node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                and not item.name.startswith("_")
            ]
            if len(methods) <= METHOD_BUDGET:
                continue
            key = (relative(path), node.name)
            seen.add(key)
            if key not in OWNER_METHOD_EXEMPTIONS:
                fail(f"{path}:{node.lineno}: {node.name} has {len(methods)} methods")
    for key in set(OWNER_METHOD_EXEMPTIONS) - seen:
        fail(f"stale owner exemption: {key}")


def check_function_lengths() -> None:
    """Reject unreviewed functions longer than 150 lines."""
    seen = set()
    for path, tree in trees():
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            end = node.end_lineno
            if end is None:
                continue
            length = end - node.lineno + 1
            if length < FUNCTION_BUDGET:
                continue
            key = (relative(path), node.name)
            seen.add(key)
            if key not in FUNCTION_LENGTH_EXEMPTIONS:
                fail(f"{path}:{node.lineno}: {node.name} is {length} lines")
    for key in set(FUNCTION_LENGTH_EXEMPTIONS) - seen:
        fail(f"stale function exemption: {key}")


def check_route_auth() -> None:
    """Require every management route module to install administrator auth."""
    for path in sorted(ROUTES.glob("*.py")):
        if (
            path.name not in ROUTE_AUTH_EXEMPTIONS
            and "@router." in path.read_text()
            and not administrator_dependency(path)
        ):
            fail(f"route without administrator dependency: {path}")


def check_web_settings() -> None:
    """Keep web settings orchestration independent from FastAPI."""
    tree = ast.parse((PACKAGE / "web" / "settings.py").read_text())
    for node in ast.walk(tree):
        names = (
            [alias.name for alias in node.names]
            if isinstance(node, ast.Import)
            else [node.module]
            if isinstance(node, ast.ImportFrom) and node.module
            else []
        )
        if any(name == "fastapi" or name.startswith("fastapi.") for name in names):
            fail("web settings imports FastAPI")


def check_route_lifecycle() -> None:
    """Keep owner lifecycle calls out of route modules."""
    for path in sorted(ROUTES.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"start", "close", "apply_settings"}
            ):
                fail(f"{path}:{node.lineno}: route calls {node.func.attr}")


def check_import_direction() -> None:  # noqa: C901, PLR0912
    """Reject package-entry hops, assembly imports and capability entry imports."""
    known = modules()
    for name, path in sorted(known.items()):
        for node in package_imports(ast.parse(path.read_text()).body):
            for alias in node.names:
                if (
                    alias.name != "*"
                    and f"{node.module}.{alias.name}" not in known
                    and node.module != name
                    and name.startswith(f"{node.module}.")
                ):
                    fail(f"{path}:{node.lineno}: import {alias.name} from entry")
    for name, path in sorted(known.items()):
        if name.startswith(("apeiria.assembly", "apeiria.app")):
            continue
        for node in runtime_imports(ast.parse(path.read_text()).body):
            if node.module == "apeiria.assembly" or (
                node.module and node.module.startswith("apeiria.assembly.")
            ):
                fail(f"{path}:{node.lineno}: imports the composition root")
    for name, path in sorted(known.items()):
        if not name.startswith("apeiria.harness."):
            continue
        for node in package_imports(ast.parse(path.read_text()).body):
            if not node.module or node.module in VALUE_ENTRIES:
                continue
            parts = node.module.split(".")
            if len(parts) != CAPABILITY_DEPTH or parts[2] not in CAPABILITIES:
                continue
            if parts[2] == name.split(".")[2]:
                continue
            target = PACKAGE / "harness" / parts[2]
            for alias in node.names:
                if alias.name == "*":
                    continue
                if (target / f"{alias.name}.py").exists():
                    continue
                if (target / alias.name / "__init__.py").exists():
                    continue
                fail(
                    f"{path}:{node.lineno}: imports {alias.name} through {node.module}"
                )


def inside(path: Path, roots: tuple[Path, ...]) -> bool:
    """Return whether a path is inside one declared boundary."""
    return any(path == root or root in path.parents for root in roots)


def check_casts() -> None:
    """Reject unchecked casts and assert narrowing outside declared boundaries."""
    for package in (PACKAGE / "models", PACKAGE / "messaging"):
        for path in package.rglob("*.py"):
            if inside(path, CAST_BOUNDARIES):
                continue
            for node in ast.walk(ast.parse(path.read_text())):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "cast"
                ):
                    fail(f"{path}: unchecked cast")
                if (
                    isinstance(node, ast.Assert)
                    and isinstance(node.test, ast.Call)
                    and isinstance(node.test.func, ast.Name)
                    and node.test.func.id == "isinstance"
                ):
                    fail(f"{path}: assert-based narrowing")


def check_public_entries() -> None:
    """Keep public entries as import/export manifests."""
    for entry in PUBLIC_ENTRIES:
        tree = ast.parse((ROOT / entry).read_text())
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                fail(f"{entry}: contains executable definitions")
            if isinstance(node, ast.Assign):
                targets = [
                    target.id for target in node.targets if isinstance(target, ast.Name)
                ]
                if targets != ["__all__"]:
                    fail(f"{entry}: assigns {targets}")
            if "__getattr__" in ast.unparse(node):
                fail(f"{entry}: dynamic __getattr__")


def check_runtime_owners() -> None:
    """Reject concrete owner imports outside the composition allowlist."""
    for path in PACKAGE.rglob("*.py"):
        module = path.relative_to(ROOT).as_posix()
        for node in ast.walk(ast.parse(path.read_text())):
            names = (
                (node.module,)
                if isinstance(node, ast.ImportFrom)
                else tuple(alias.name for alias in node.names)
                if isinstance(node, ast.Import)
                else ()
            )
            for name in names:
                if name in RUNTIME_OWNERS and module not in RUNTIME_OWNERS[name]:
                    fail(f"{module}: imports concrete owner {name}")


def subprocess_json(script: str) -> object:
    """Run one isolated interpreter check and decode its JSON result."""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def check_import_weight() -> None:
    """Keep root and management entries free of runtime owners."""
    root_script = f"""
import json
import sys
import apeiria.config
import apeiria.access
import apeiria.extensions
import apeiria.memory
import apeiria.messaging
import apeiria.messaging.attachments
import apeiria.messaging.subjects
import apeiria.models
import apeiria.models.catalog
import apeiria.models.embedding
import apeiria.models.ledger
import apeiria.models.pricing
import apeiria.reminders
import apeiria.retrieval
import apeiria.superusers
import apeiria.text
import apeiria.updates
import apeiria.webtools
forbidden = {FORBIDDEN_ROOTS!r}
print(json.dumps({{name: name in sys.modules for name in forbidden}}))
"""
    if subprocess_json(root_script) != dict.fromkeys(FORBIDDEN_ROOTS, False):
        fail("root imports load runtime owners")
    management = (
        "apeiria.extensions.environment.environment",
        "apeiria.extensions.inventory",
        "apeiria.extensions.service",
        "apeiria.updates.inspect.releases",
        "httpx",
    )
    management_script = f"""
import json
import sys
import apeiria.extensions
import apeiria.updates
forbidden = {management!r}
print(json.dumps({{name: name in sys.modules for name in forbidden}}))
"""
    if subprocess_json(management_script) != dict.fromkeys(management, False):
        fail("management roots load owners or clients")


def check_cycles() -> None:  # noqa: C901
    """Reject module cycles in settled capability packages."""
    for package in (
        "models",
        "messaging",
        "access",
        "memory",
        "retrieval",
        "reminders",
        "extensions",
        "updates",
    ):
        base = PACKAGE / package
        graph = {
            ".".join(path.with_suffix("").relative_to(ROOT).parts).removesuffix(
                ".__init__"
            ): path
            for path in base.rglob("*.py")
        }
        edges = {name: set() for name in graph}

        def top_level(nodes: list[ast.stmt], graph: dict[str, Path]) -> Iterator[str]:
            for node in nodes:
                if isinstance(node, ast.ImportFrom) and node.module in graph:
                    yield node.module
                elif isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(
                    node.test
                ):
                    yield from top_level(node.body, graph)

        def visit(
            name: str,
            edges: dict[str, set[str]],
            visiting: set[str],
            visited: set[str],
            package: str,
        ) -> None:
            if name in visiting:
                fail(f"import cycle through {package}.{name}")
                return
            if name in visited:
                return
            visiting.add(name)
            for target in edges[name]:
                visit(target, edges, visiting, visited, package)
            visiting.remove(name)
            visited.add(name)

        for name, path in graph.items():
            edges[name].update(top_level(ast.parse(path.read_text()).body, graph))
        visiting: set[str] = set()
        visited: set[str] = set()
        for name in graph:
            visit(name, edges, visiting, visited, package)


def check_exports() -> None:
    """Require __all__ names to resolve at runtime."""
    script = """
import ast
import importlib
from collections.abc import Iterator
import json
import pathlib
missing = {}
for path in pathlib.Path("apeiria").rglob("__init__.py"):
    tree = ast.parse(path.read_text())
    names = next(
        (
            ast.literal_eval(node.value)
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "__all__"
                for target in node.targets
            )
        ),
        None,
    )
    if not names:
        continue
    module = ".".join(path.parent.parts)
    loaded = importlib.import_module(module)
    absent = [name for name in names if not hasattr(loaded, name)]
    if absent:
        missing[module] = absent
print(json.dumps(missing))
"""
    if subprocess_json(script) != {}:
        fail("public __all__ entries do not resolve")


def check_import_surface() -> None:  # noqa: C901
    """Keep public exports and accessors bound to one owner."""
    for package in (harness, models, messaging, webtools):
        names = package.__all__
        if len(names) != len(set(names)):
            fail(f"{package.__name__}: duplicate __all__")
        if set(getattr(package, "_LAZY", {})) - set(names):
            fail(f"{package.__name__}: lazy export outside __all__")
        for name in names:
            value = getattr(package, name)
            if inspect.isclass(value) or inspect.isfunction(value):
                owner = importlib.import_module(value.__module__)
                if getattr(owner, value.__name__, None) is not value:
                    fail(f"{package.__name__}.{name}: not canonical")
    if typing.get_type_hints(harness.get_harness)["return"] is not harness.AgentSurface:
        fail("harness accessor no longer returns AgentSurface")
    if typing.get_type_hints(models.get_models)["return"] is not models.ModelService:
        fail("models accessor no longer returns ModelService")
    if (
        typing.get_type_hints(messaging.get_messages)["return"]
        is not messaging.MessageService
    ):
        fail("messaging accessor no longer returns MessageService")
    origin_module = importlib.import_module("apeiria.messaging.origin")

    if not (
        inspect.isfunction(messaging.origin)
        and origin_module.origin is messaging.origin
    ):
        fail("messaging.origin is not the defining function")


def main() -> None:
    """Run every architecture check and exit non-zero on violations."""
    check_owner_methods()
    check_function_lengths()
    check_route_auth()
    check_web_settings()
    check_route_lifecycle()
    check_import_direction()
    check_casts()
    check_public_entries()
    check_runtime_owners()
    check_import_weight()
    check_cycles()
    check_exports()
    check_import_surface()
    if FAILURES:
        sys.stdout.write("\n".join(FAILURES) + "\n")
        raise SystemExit(1)
    sys.stdout.write("Architecture checks passed.\n")


if __name__ == "__main__":
    main()
