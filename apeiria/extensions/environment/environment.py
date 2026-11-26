"""Own the independent uv project used for native NoneBot extensions."""

import asyncio
import hashlib
import json
import re
import shutil
import sys
import tempfile
import tomllib
from collections.abc import Generator
from contextlib import contextmanager
from importlib.metadata import distributions
from pathlib import Path
from urllib.parse import unquote, urlsplit

from nonebot.log import logger
from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name

from apeiria.extensions.environment.distributions import (
    find_distribution,
    project_name,
    shared_versions,
)
from apeiria.extensions.environment.sources import github_url, package_name
from apeiria.extensions.types import (
    BusyError,
    ExtensionError,
    GitHubSource,
    IndexSource,
    LocalSource,
    PackageRef,
    PackageSource,
    Source,
    WheelSource,
)
from apeiria.files import locked, write
from apeiria.process import run


def project_revision(project: Path) -> str:
    """Identify a complete dependency manifest and lock without resolving packages."""
    content = [
        (project / name).read_bytes().hex() for name in ("pyproject.toml", "uv.lock")
    ]
    return hashlib.sha256(json.dumps(content).encode()).hexdigest()


class Environment:
    """Represent one extension project and the environment it manages."""

    def __init__(self, root: Path) -> None:
        """Bind paths without creating directories or installing packages."""
        self.root = root.resolve()
        self.path = self.root / ".apeiria"
        self.manifest = self.path / "pyproject.toml"
        self.lockfile = self.path / "uv.lock"
        python_version = f"{sys.version_info.major}.{sys.version_info.minor}"
        self.site_packages = (
            self.path / f".venv/lib/python{python_version}/site-packages"
        )

    @contextmanager
    def lock(self) -> Generator[int]:
        """Exclude environment writers and native loading without blocking the loop."""
        try:
            with locked(self.path / "environment", blocking=False) as descriptor:
                yield descriptor
        except BlockingIOError as exc:
            message = "扩展环境正在被其他操作使用，请稍后重试"
            raise BusyError(message) from exc

    def _expected_constraints(self, shared: dict[str, str] | None = None) -> list[str]:
        """Render exact shared dependency pins for the uv project."""
        values = shared_versions() if shared is None else shared
        return [f"{name}=={version}" for name, version in sorted(values.items())]

    def _manifest_constraints(self) -> list[str]:
        """Read the shared dependency pins from the current project manifest."""
        try:
            data = tomllib.loads(self.manifest.read_text(encoding="utf-8"))
        except (OSError, UnicodeError) as exc:
            message = "无法读取扩展项目清单"
            raise ExtensionError(message) from exc
        except tomllib.TOMLDecodeError as exc:
            message = "扩展项目配置无效，请检查 .apeiria/pyproject.toml"
            raise ExtensionError(message) from exc
        tool = data.get("tool")
        uv = tool.get("uv") if isinstance(tool, dict) else None
        values = uv.get("constraint-dependencies") if isinstance(uv, dict) else None
        if not isinstance(values, list) or not all(
            isinstance(value, str) for value in values
        ):
            message = "扩展项目缺少共享依赖约束，请保留现场并手工核对"
            raise ExtensionError(message)
        return values

    def refresh_constraints(self) -> None:
        """Rewrite shared dependency pins from the running application."""
        self._require_project()
        expected = self._expected_constraints()
        if self._manifest_constraints() == expected:
            return
        try:
            text = self.manifest.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            message = "无法读取扩展项目清单"
            raise ExtensionError(message) from exc
        pattern = re.compile(r"(?m)^constraint-dependencies\s*=\s*\[[^\n]*\]\s*$")
        replacement = f"constraint-dependencies = {json.dumps(expected)}"
        updated, count = pattern.subn(replacement, text)
        if count != 1:
            message = "扩展项目的共享依赖约束不是可更新的单行数组"
            raise ExtensionError(message)
        write(self.manifest, updated.encode(), replace=True)

    def matches(self, shared: dict[str, str]) -> bool:
        """Report whether constraints, lock and installed versions are aligned."""
        from apeiria.extensions.environment import project as project_ops

        try:
            if self._manifest_constraints() != self._expected_constraints(shared):
                return False
            project_ops.check_shared(self.path, shared=shared)
            self.check(shared=shared)
        except ExtensionError, OSError, ValueError:
            return False
        return True

    def _recover_interrupted_sync(self) -> None:
        """Restore manifest and lock files left by an interrupted sync."""
        backup = self.path / ".sync-rollback"
        if not backup.is_dir():
            return
        if not (backup / "complete").is_file():
            logger.warning(
                "Recovering extension project files from an interrupted sync"
            )
            self._restore_backup_files(backup)
        shutil.rmtree(backup, ignore_errors=True)

    def _restore_backup_files(self, backup: Path) -> None:
        """Restore the two project files retained before a sync."""
        for name, target in (
            ("pyproject.toml", self.manifest),
            ("uv.lock", self.lockfile),
        ):
            source = backup / name
            if source.is_file():
                write(target, source.read_bytes(), replace=True)

    def _backup_project(self) -> None:
        """Retain project files before a sync can rewrite them."""
        backup = self.path / ".sync-rollback"
        shutil.rmtree(backup, ignore_errors=True)
        backup.mkdir(parents=True)
        write(backup / "pyproject.toml", self.manifest.read_bytes(), replace=True)
        write(backup / "uv.lock", self.lockfile.read_bytes(), replace=True)

    def _restore_project(self) -> None:
        """Restore a failed sync's project files and remove the backup."""
        backup = self.path / ".sync-rollback"
        if not backup.is_dir():
            return
        self._restore_backup_files(backup)
        shutil.rmtree(backup, ignore_errors=True)

    def _complete_project(self) -> None:
        """Mark a successful sync before removing its backup."""
        backup = self.path / ".sync-rollback"
        if not backup.is_dir():
            return
        try:
            write(backup / "complete", b"1", replace=True)
        except OSError:
            logger.exception("Extension sync completion marker could not be written")
        shutil.rmtree(backup, ignore_errors=True)

    def _prepare_mutation(self) -> None:
        """Recover interrupted sync state and require an initialized project."""
        self._recover_interrupted_sync()
        self._require_project()

    async def initialize(self) -> None:
        """Explicitly create or synchronize an empty extension project."""
        uv = shutil.which("uv")
        if uv is None:
            message = "找不到 uv，请先安装 uv 并加入 PATH"
            raise ExtensionError(message)
        with self.lock() as descriptor:
            if not self.manifest.exists():
                if self.lockfile.exists() or self.site_packages.exists():
                    message = "扩展环境缺少项目清单，请保留现场并手工核对"
                    raise ExtensionError(message)
                constraints = self._expected_constraints()
                python_version = f"{sys.version_info.major}.{sys.version_info.minor}"
                source = (
                    '[project]\nname = "apeiria-extensions"\nversion = "0.0.0"\n'
                    f'requires-python = "=={python_version}.*"\n'
                    "dependencies = []\n\n[tool.uv]\npackage = false\n"
                    f"constraint-dependencies = {json.dumps(constraints)}\n"
                )
                write(self.manifest, source.encode(), replace=False)
            try:
                project = tomllib.loads(self.manifest.read_text())
            except (tomllib.TOMLDecodeError, UnicodeError) as exc:
                message = "扩展项目配置无效，请检查 .apeiria/pyproject.toml"
                raise ExtensionError(message) from exc
            if project.get("project", {}).get("dependencies"):
                message = (
                    "扩展项目已有依赖，请通过变更预览管理，不会由初始化命令重新安装"
                )
                raise ExtensionError(message)
            async with asyncio.timeout(300):
                result = await run(
                    [
                        uv,
                        "sync",
                        "--project",
                        str(self.path),
                        "--python",
                        sys.executable,
                    ],
                    cwd=self.root,
                    pass_fds=(descriptor,),
                    capture_stdout=False,
                )
            if result.returncode:
                raise ExtensionError(result.stderr)

    async def install(self, source: Source) -> PackageRef:
        """Install one validated source into the extension project."""
        from apeiria.extensions.environment import project as project_ops

        if isinstance(source, LocalSource) and source.mode == "copy":
            copy = Path(source.path).resolve()
            if not copy.is_dir():
                message = "本地项目目录不存在"
                raise ExtensionError(message)
            with self.lock() as descriptor:
                self._prepare_mutation()
                with tempfile.TemporaryDirectory(
                    prefix=".build-", dir=self.path
                ) as temporary:
                    wheel = await project_ops.build_wheel(copy, Path(temporary))
                    with wheel.open("rb") as handle:
                        digest = hashlib.file_digest(handle, "sha256").hexdigest()
                    archive = self.path / "wheels" / digest / wheel.name
                    archive.parent.mkdir(parents=True, exist_ok=True)
                    wheel.replace(archive)
                return await self._install_wheel_locked(archive, descriptor)
        with self.lock() as descriptor:
            self._prepare_mutation()
            self.refresh_constraints()
            if isinstance(source, WheelSource):
                return await self._install_wheel_locked(Path(source.path), descriptor)
            target, expected_source = self._source_target(source)
            arguments = ["add", target, "--no-sync"]
            if isinstance(source, LocalSource):
                arguments.insert(1, "--editable")
            await project_ops.uv(self, self.path, arguments, descriptor)
            project_ops.check_shared(self.path)
            await project_ops.uv(
                self,
                self.path,
                ["sync", "--locked"],
                descriptor,
            )
            await project_ops.verify(self, descriptor)
            name = self._installed_name(source, target)
            version = self._installed_version(name)
        return PackageRef(
            name=canonicalize_name(name),
            version=version,
            source=expected_source,
            requirement=target if isinstance(source, IndexSource) else None,
        )

    async def _install_wheel_locked(self, path: Path, descriptor: int) -> PackageRef:
        """Install a wheel while the caller owns the environment writer lock."""
        from apeiria.extensions.environment import project as project_ops

        source = path.resolve()
        if source.suffix != ".whl" or not source.is_file():
            message = "请提供存在的 wheel 文件"
            raise ExtensionError(message)
        self.refresh_constraints()
        name, version = project_ops.wheel_metadata(source)
        await project_ops.uv(
            self,
            self.path,
            ["add", str(source), "--no-sync"],
            descriptor,
        )
        project_ops.check_shared(self.path)
        await project_ops.uv(
            self,
            self.path,
            ["sync", "--locked"],
            descriptor,
        )
        await project_ops.verify(self, descriptor)
        requirement = self._direct_requirement(name)
        return PackageRef(
            name=canonicalize_name(name),
            version=version,
            source="archive",
            requirement=requirement,
        )

    def _source_target(self, source: Source) -> tuple[str, PackageSource]:
        """Translate one source value into its uv target and package source kind."""
        if isinstance(source, IndexSource):
            return source.requirement, "index"
        if isinstance(source, GitHubSource):
            target = source.repository + (
                f"@{source.revision}" if source.revision is not None else ""
            )
            return github_url(target), "git"
        if isinstance(source, LocalSource):
            return str(Path(source.path).resolve()), "editable"
        message = "不支持此安装来源"
        raise ExtensionError(message)

    def _installed_name(self, source: Source, target: str) -> str:
        """Resolve the distribution name after uv has updated the project."""
        from apeiria.extensions.environment import project as project_ops

        if isinstance(source, IndexSource):
            return package_name(target)
        if isinstance(source, GitHubSource):
            return project_ops.git_package(self.path, target)
        if isinstance(source, LocalSource):
            name = project_name(Path(source.path).resolve())
            if name is None:
                message = "无法从本地项目确认发行包名称"
                raise ExtensionError(message)
            return name
        message = "无法确认发行包名称"
        raise ExtensionError(message)

    def _installed_version(self, name: str) -> str | None:
        """Read the installed version after a successful sync."""
        distribution = find_distribution(self.site_packages, name)
        return distribution.version if distribution is not None else None

    async def sync(self) -> None:
        """Refresh shared constraints, relock, and synchronize the environment."""
        with self.lock() as descriptor:
            self._prepare_mutation()
            await self._sync_locked(descriptor)

    async def reconcile(self) -> None:
        """Align the extension environment with the running application."""
        if not self.manifest.is_file():
            return
        with self.lock() as descriptor:
            self._prepare_mutation()
            shared = shared_versions()
            if self.matches(shared):
                return
            logger.info(
                "Extension environment is out of sync with the application; "
                "refreshing shared constraints and dependencies"
            )
            await self._sync_locked(descriptor)

    async def _sync_locked(self, descriptor: int) -> None:
        """Relock and synchronize while the caller owns the environment lock."""
        from apeiria.extensions.environment import project as project_ops

        self._backup_project()
        try:
            self.refresh_constraints()
            await project_ops.uv(self, self.path, ["lock"], descriptor)
            project_ops.check_shared(self.path)
            await project_ops.uv(
                self,
                self.path,
                ["sync", "--locked"],
                descriptor,
            )
            await project_ops.verify(self, descriptor)
        except BaseException:
            try:
                self._restore_project()
            except OSError:
                logger.exception("Extension project files could not be restored")
            raise
        else:
            self._complete_project()

    async def uninstall(self, package: str) -> str:
        """Remove one direct requirement from the project and environment."""
        from apeiria.extensions.environment import project as project_ops

        name = canonicalize_name(package)
        with self.lock() as descriptor:
            self._prepare_mutation()
            self.refresh_constraints()
            if self._direct_requirement(name) is None:
                message = "只能移除直接声明的发行包"
                raise ExtensionError(message)
            await project_ops.uv(
                self,
                self.path,
                ["remove", name, "--no-sync"],
                descriptor,
            )
            await project_ops.uv(
                self,
                self.path,
                ["sync", "--locked"],
                descriptor,
            )
            await project_ops.verify(self, descriptor)
        return name

    async def update(self, package: str) -> None:
        """Upgrade one direct requirement within its current constraints."""
        from apeiria.extensions.environment import project as project_ops

        name = canonicalize_name(package)
        with self.lock() as descriptor:
            self._prepare_mutation()
            self.refresh_constraints()
            if self._direct_requirement(name) is None:
                message = "只能更新直接声明的发行包"
                raise ExtensionError(message)
            await project_ops.uv(
                self,
                self.path,
                ["lock", "--upgrade-package", name],
                descriptor,
            )
            await project_ops.uv(
                self,
                self.path,
                ["sync", "--locked"],
                descriptor,
            )
            await project_ops.verify(self, descriptor)

    async def set_version(self, package: str, version: str) -> None:
        """Pin one direct index requirement to an exact version."""
        await self._rewrite_requirement(
            package,
            specifier=f"=={version}",
        )

    async def follow(self, package: str) -> None:
        """Remove a pin or range while retaining extras and markers."""
        name = canonicalize_name(package)
        if self._git_url(name) is not None:
            await self._set_git_ref(name, None)
            return
        await self._rewrite_requirement(package, specifier="")

    async def set_requirement(
        self,
        package: str,
        *,
        specifier: str | None = None,
        extras: tuple[str, ...] | None = None,
    ) -> None:
        """Edit one index requirement while preserving omitted fields."""
        await self._rewrite_requirement(
            package,
            specifier=specifier,
            extras=extras,
        )

    async def set_source(self, package: str, source: Source) -> None:
        """Replace one direct package source after confirming its identity."""
        expected = self._source_name(source)
        if expected is not None and canonicalize_name(expected) != canonicalize_name(
            package
        ):
            message = "新来源提供的发行包与目标不一致"
            raise ExtensionError(message)
        installed = await self.install(source)
        if canonicalize_name(installed.name) != canonicalize_name(package):
            message = "新来源提供的发行包与目标不一致"
            raise ExtensionError(message)

    async def set_revision(self, package: str, revision: str) -> None:
        """Switch one existing Git source to a branch, tag or commit."""
        await self._set_git_ref(canonicalize_name(package), revision)

    async def _set_git_ref(self, name: str, revision: str | None) -> None:
        """Re-resolve one Git source at an explicit revision or default branch."""
        from apeiria.extensions.environment import project as project_ops

        with self.lock() as descriptor:
            self._prepare_mutation()
            self.refresh_constraints()
            url = self._git_url(name)
            if url is None:
                message = "只有 GitHub 来源可以切换引用"
                raise ExtensionError(message)
            target = f"{name} @ git+{url}" + (
                f"@{revision}" if revision is not None else ""
            )
            await project_ops.uv(
                self,
                self.path,
                ["remove", name, "--no-sync"],
                descriptor,
            )
            await project_ops.uv(
                self,
                self.path,
                ["add", target, "--no-sync"],
                descriptor,
            )
            await project_ops.uv(
                self,
                self.path,
                ["lock", "--upgrade-package", name],
                descriptor,
            )
            project_ops.check_shared(self.path)
            await project_ops.uv(
                self,
                self.path,
                ["sync", "--locked"],
                descriptor,
            )
            await project_ops.verify(self, descriptor)

    def _git_url(self, name: str) -> str | None:
        """Read the declared Git URL for one direct package."""
        try:
            data = tomllib.loads(self.manifest.read_text(encoding="utf-8"))
        except OSError, UnicodeError, tomllib.TOMLDecodeError:
            return None
        sources = data.get("tool", {}).get("uv", {}).get("sources", {})
        for package, source in sources.items():
            if canonicalize_name(package) != canonicalize_name(name):
                continue
            if isinstance(source, dict) and isinstance(source.get("git"), str):
                return source["git"]
        return None

    def _source_name(self, source: Source) -> str | None:
        """Resolve a source's distribution name when it is locally knowable."""
        from apeiria.extensions.environment import project as project_ops

        if isinstance(source, IndexSource):
            return package_name(source.requirement)
        if isinstance(source, WheelSource):
            return project_ops.wheel_metadata(Path(source.path))[0]
        if isinstance(source, LocalSource):
            return project_name(Path(source.path).resolve())
        return None

    async def _rewrite_requirement(
        self,
        package: str,
        *,
        specifier: str | None,
        extras: tuple[str, ...] | None = None,
    ) -> None:
        """Rewrite only the requested requirement fields and resync."""
        from apeiria.extensions.environment import project as project_ops

        name = canonicalize_name(package)
        with self.lock() as descriptor:
            self._prepare_mutation()
            self.refresh_constraints()
            current = self._direct_requirement(name)
            if current is None:
                message = "只能修改直接声明的发行包"
                raise ExtensionError(message)
            if not self._is_index_distribution(name):
                message = "本地或 Git 来源请使用来源切换，不支持版本约束编辑"
                raise ExtensionError(message)
            target = _rewrite_requirement(current, specifier=specifier, extras=extras)
            await project_ops.uv(
                self,
                self.path,
                ["remove", name, "--no-sync"],
                descriptor,
            )
            await project_ops.uv(
                self,
                self.path,
                [
                    "add",
                    target,
                    "--no-sync",
                ],
                descriptor,
            )
            await project_ops.uv(
                self,
                self.path,
                ["lock", "--upgrade-package", name],
                descriptor,
            )
            project_ops.check_shared(self.path)
            await project_ops.uv(
                self,
                self.path,
                ["sync", "--locked"],
                descriptor,
            )
            await project_ops.verify(self, descriptor)

    def _is_index_distribution(self, name: str) -> bool:
        """Return whether an installed distribution has index provenance."""
        distribution = find_distribution(self.site_packages, name)
        if distribution is None:
            return False
        try:
            origin = json.loads(distribution.read_text("direct_url.json") or "{}")
        except TypeError, ValueError, AttributeError:
            return False
        return not any(
            key in origin for key in ("vcs_info", "dir_info", "archive_info")
        )

    def _require_project(self) -> None:
        """Reject installation or sync before the project is explicitly initialized."""
        if not self.manifest.is_file() or not self.lockfile.is_file():
            message = "扩展环境未准备，请先运行 apeiria ext init"
            raise ExtensionError(message)

    def _direct_requirement(self, name: str) -> str | None:
        """Read the direct requirement text for one installed distribution."""
        try:
            data = tomllib.loads(self.manifest.read_text(encoding="utf-8"))
        except OSError, UnicodeError, tomllib.TOMLDecodeError:
            return None
        for text in data.get("project", {}).get("dependencies", []):
            if not isinstance(text, str):
                continue
            try:
                requirement = Requirement(text)
            except InvalidRequirement:
                continue
            if canonicalize_name(requirement.name) == canonicalize_name(name):
                return text
        return None

    def attach(self) -> None:
        """Expose an initialized environment without executing ``.pth`` imports."""
        self.check()
        for path in (
            self.site_packages,
            *self._pth_directories(),
            *self._editable_roots(),
        ):
            value = str(path)
            if value not in sys.path:
                sys.path.append(value)

    def _pth_directories(self) -> tuple[Path, ...]:
        """Read only directory entries from ``.pth`` files without importing them."""
        result: set[Path] = set()
        for path in sorted(self.site_packages.glob("*.pth")):
            try:
                content = path.read_text(encoding="utf-8")
            except OSError, UnicodeError:
                continue
            for line in content.splitlines()[:1024]:
                value = line.strip()
                if not value or value.startswith(("#", "import ")):
                    continue
                candidate = Path(value)
                if not candidate.is_absolute():
                    candidate = self.site_packages / candidate
                if candidate.is_dir():
                    result.add(candidate.resolve())
        return tuple(sorted(result))

    def _editable_roots(self) -> tuple[Path, ...]:
        """Resolve installed editable roots without executing ``.pth`` lines."""
        result: set[Path] = set()
        try:
            for distribution in distributions(path=[str(self.site_packages)]):
                raw = distribution.read_text("direct_url.json")
                if not raw:
                    continue
                origin = json.loads(raw)
                if not origin.get("dir_info", {}).get("editable"):
                    continue
                url = urlsplit(str(origin.get("url", "")))
                if url.scheme != "file" or url.netloc not in {"", "localhost"}:
                    raise ValueError  # noqa: TRY301 - unsupported editable provenance.
                source = Path(unquote(url.path))
                for candidate in (source / "src", source):
                    if candidate.is_dir():
                        result.add(candidate.resolve())
        except (ValueError, TypeError, AttributeError, json.JSONDecodeError) as exc:
            message = "扩展 editable 来源无效，无法安全挂载源码"
            raise ExtensionError(message) from exc
        return tuple(sorted(result))

    def check(self, *, shared: dict[str, str] | None = None) -> None:
        """Validate existing files and shared versions without attaching or syncing.

        Args:
            shared: Expected normalized versions; defaults to this interpreter.
        """
        if (
            not self.manifest.is_file()
            or not self.site_packages.is_dir()
            or not self.lockfile.is_file()
        ):
            message = "扩展环境未准备，请显式运行 apeiria extensions init"
            raise ExtensionError(message)
        try:
            tomllib.loads(self.manifest.read_text())
            tomllib.loads(self.lockfile.read_text())
        except (tomllib.TOMLDecodeError, UnicodeError) as exc:
            message = "扩展项目或锁文件无效，请保留现场并检查"
            raise ExtensionError(message) from exc
        shared = shared_versions() if shared is None else shared
        for distribution in distributions(path=[str(self.site_packages)]):
            name = canonicalize_name(distribution.metadata["Name"])
            if name in shared and shared[name] != distribution.version:
                message = f"扩展依赖 {name} 与应用版本不一致，请重新预览并同步环境"
                raise ExtensionError(message)

    def editable_paths(self) -> tuple[Path, ...]:
        """Return locked editable source roots for development monitoring."""
        if not self.lockfile.exists():
            return ()
        try:
            lock = tomllib.loads(self.lockfile.read_text())
        except (tomllib.TOMLDecodeError, UnicodeError) as exc:
            message = "扩展锁文件无效，请检查 .apeiria/uv.lock"
            raise ExtensionError(message) from exc
        return tuple(
            sorted(
                {
                    (self.path / package["source"]["editable"]).resolve()
                    for package in lock.get("package", [])
                    if "editable" in package.get("source", {})
                }
            )
        )

    def revision(self) -> str | None:
        """Identify the saved dependency project without inspecting mutable imports."""
        if not self.manifest.exists() and not self.lockfile.exists():
            return None
        return project_revision(self.path)


def _rewrite_requirement(
    current: str,
    *,
    specifier: str | None,
    extras: tuple[str, ...] | None,
) -> str:
    """Rebuild one index requirement while preserving unspecified fields."""
    try:
        parsed = Requirement(current)
        version_specifier = (
            parsed.specifier if specifier is None else SpecifierSet(specifier)
        )
    except (InvalidRequirement, InvalidSpecifier) as exc:
        message = "当前发行包版本约束无效"
        raise ExtensionError(message) from exc
    selected_extras = parsed.extras if extras is None else set(extras)
    text = parsed.name
    if selected_extras:
        text += f"[{','.join(sorted(selected_extras))}]"
    text += str(version_specifier)
    if parsed.marker:
        text += f"; {parsed.marker}"
    try:
        Requirement(text)
    except InvalidRequirement as exc:
        message = "新的发行包版本约束无效"
        raise ExtensionError(message) from exc
    return text
