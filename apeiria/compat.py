"""Validate the private framework surface Apeiria intentionally adapts."""

from importlib.metadata import PackageNotFoundError, version

import nonebot
from nonebot.matcher import DEFAULT_PROVIDER_CLASS, Matcher, matchers
from nonebot.permission import SuperUser
from packaging.version import InvalidVersion, Version

MINIMUM_NONEBOT = Version("2.5.0")
MAXIMUM_NONEBOT = Version("2.6.0")


class CompatibilityError(RuntimeError):
    """Report an unsupported framework version or missing private seam."""


def _require(*, condition: bool, message: str) -> None:
    """Reject an absent private seam before any application hook is installed."""
    if not condition:
        raise CompatibilityError(message)


def verify_nonebot() -> None:
    """Reject an unknown NoneBot version or missing private integration points.

    Raises:
        CompatibilityError: The installed NoneBot does not expose the attributes
            currently adapted by Apeiria, or the version is outside the tested range.
    """
    try:
        installed = Version(version("nonebot2"))
    except (InvalidVersion, PackageNotFoundError) as exc:
        reason = "无法确认 NoneBot 版本，请检查 nonebot2 安装"
        raise CompatibilityError(reason) from exc
    if not MINIMUM_NONEBOT <= installed < MAXIMUM_NONEBOT:
        reason = (
            "当前 Apeiria 只支持 nonebot2>=2.5.0,<2.6；"
            f"检测到 {installed}。升级前请运行兼容测试并更新 compat 边界"
        )
        raise CompatibilityError(reason)

    _require(
        condition=callable(getattr(nonebot, "require", None)),
        message="nonebot.require 不可用",
    )
    for name in ("check_perm", "check_rule"):
        descriptor = Matcher.__dict__.get(name)
        _require(
            condition=isinstance(descriptor, classmethod)
            and callable(descriptor.__func__),
            message=f"Matcher.{name} 不是可调用的 classmethod",
        )
    _require(
        condition=callable(Matcher.__dict__.get("simple_run")),
        message="Matcher.simple_run 不是可调用函数",
    )
    _require(
        condition=callable(SuperUser.__dict__.get("__call__")),
        message="SuperUser.__call__ 不是可调用函数",
    )
    _require(
        condition=isinstance(
            getattr(matchers, "provider", None), DEFAULT_PROVIDER_CLASS
        ),
        message="matchers.provider 不是默认 MatcherProvider",
    )
    _require(
        condition=callable(getattr(matchers, "set_provider", None)),
        message="matchers.set_provider 不可用",
    )
