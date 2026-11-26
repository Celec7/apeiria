"""Inspect application prerequisites without starting or repairing the application."""

from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Literal

from nonebot.config import Config as NativeConfig
from pydantic import BaseModel, ConfigDict, ValidationError

from apeiria import config, db
from apeiria.admin import AuthError, read_credentials
from apeiria.extensions import ExtensionError
from apeiria.extensions.environment.environment import Environment
from apeiria.extensions.inventory.presence import present_modules
from apeiria.frontend import LOCAL_BUILD


class Check(BaseModel):
    """Expose a fixed check identity and a safe, actionable result."""

    model_config = ConfigDict(frozen=True)
    name: str
    status: Literal["passed", "warning", "failed", "blocked"]
    detail: str


class Report(BaseModel):
    """Return independent observations, rather than a startup readiness guarantee."""

    model_config = ConfigDict(frozen=True)
    checked_at: datetime
    version: str
    checks: tuple[Check, ...]

    @property
    def ok(self) -> bool:
        """Indicate that no checked prerequisite failed or could not be checked."""
        return all(item.status in {"passed", "warning"} for item in self.checks)


def inspect(root: Path) -> Report:
    """Collect independent checks without imports, installs or automatic repairs.

    Plugin and adapter modules are never imported. Files may change between
    observations; the report does not predict native loading or connectivity.
    """
    checks = []
    settings = None
    try:
        snapshot = config.load(root / "data/config.yaml")
        native = NativeConfig.model_validate(
            config.native(
                snapshot.config,
                present=present_modules(snapshot.config, root),
            )
        )
        settings = snapshot.config.apeiria
        checks.append(
            Check(
                name="configuration",
                status="passed",
                detail=(
                    "配置结构、字段合并及 NoneBot 基础配置有效；插件配置由原生加载校验"
                ),
            )
        )
        checks.append(
            Check(
                name="superusers",
                status="passed" if native.superusers else "warning",
                detail="已配置 NoneBot 超级用户"
                if native.superusers
                else "未配置 NoneBot superusers，依赖超级用户的管理命令不可用",
            )
        )
    except config.ConfigError, ExtensionError, ValidationError, OSError:
        checks.append(
            Check(
                name="configuration",
                status="failed",
                detail="配置不可读或字段无效，请检查 data/config.yaml 及跨模块字段冲突",
            )
        )
    try:
        read_credentials(root / "data/admin.json")
        checks.append(
            Check(
                name="credentials",
                status="passed",
                detail=("管理员凭据文件结构可读；未尝试登录"),
            )
        )
    except AuthError, OSError:
        checks.append(
            Check(
                name="credentials",
                status="failed",
                detail=(
                    "管理员凭据不可读或结构无效，请运行 apeiria password；"
                    "首次使用请运行 apeiria init"
                ),
            )
        )
    if settings is None:
        checks.append(
            Check(
                name="database",
                status="blocked",
                detail=("配置无效，无法确定数据库路径；请先修复配置再检查"),
            )
        )
    else:
        checks.append(_database(root / settings.database))
    try:
        Environment(root).check()
        checks.append(
            Check(
                name="extensions",
                status="passed",
                detail=(
                    "扩展项目、锁文件及已安装共享版本检查通过；未导入插件或执行同步"
                ),
            )
        )
    except ExtensionError, OSError:
        checks.append(
            Check(
                name="extensions",
                status="failed",
                detail=(
                    "扩展环境未准备、文件无效或共享版本冲突；"
                    "首次运行 apeiria extensions init，已有依赖请通过"
                    "扩展状态或安装用例核对"
                ),
            )
        )
    checks.append(_frontend(root))
    return Report(
        checked_at=datetime.now(UTC),
        version=version("apeiria_bot"),
        checks=tuple(checks),
    )


def _database(path: Path) -> Check:
    """Separate recognized older schemas from unreadable or unknown databases."""
    try:
        schema = db.inspect(path)
    except db.DatabaseBusyError:
        return Check(
            name="database",
            status="blocked",
            detail="数据库正在执行 schema 操作，请等待结束后重新检查",
        )
    except db.DatabaseError, OSError:
        return Check(
            name="database",
            status="failed",
            detail=(
                "数据库不存在、不可读或无唯一已知 revision；"
                "请检查文件，首次运行 apeiria db init；不会自动接管已有文件"
            ),
        )
    if schema.revision != schema.head:
        return Check(
            name="database",
            status="warning",
            detail=(
                f"数据库 revision {schema.revision}，当前 head {schema.head}；"
                "启动时升级，亦可停机后运行 apeiria db upgrade"
            ),
        )
    return Check(
        name="database",
        status="passed",
        detail=(f"数据库 schema {schema.revision} 为当前 head；未检查完整性或业务数据"),
    )


def _frontend(root: Path) -> Check:
    """Report whether the local build entry exists."""
    del root
    if (LOCAL_BUILD / "index.html").is_file():
        return Check(
            name="frontend",
            status="warning",
            detail="使用本地 webui/dist；仅确认入口存在，未验证构建完整性",
        )
    return Check(
        name="frontend",
        status="failed",
        detail="没有本地前端构建；请在 webui 运行 pnpm build",
    )
