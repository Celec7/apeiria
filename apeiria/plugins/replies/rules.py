"""Load standalone reply rules from the plugin's fixed LocalStore data directory."""

import asyncio
from pathlib import Path

import nonebot
import nonebot_plugin_localstore as store
import yaml
from nonebot.log import logger
from pydantic import ValidationError

from .config import Rule, Rules

DIRECTORY = store.get_plugin_data_dir() / "rules"
MAX_FILE_SIZE = 1024 * 1024
EXAMPLE = """# 示例文件不会被加载。复制为 .yaml 后按需修改。
rules:
  - match: 你好
    reply: 你好！
  - match:
      contains: [早安, 早上好]
    reply: 早上好，{user_name}！
  # 图片位于插件数据目录，先放入 images/cat.png 再启用。
  # - match: 看猫
  #   reply: {text: 看这里, image: images/cat.png}
  # 使用 /sid 查看当前会话的规则标识。
  # - match: 晚安
  #   reply: 晚安！
  #   groups: ["onebot:group:123456"]
"""
_current: tuple[Rule, ...] | None = None
_lock = asyncio.Lock()


class RulesError(ValueError):
    """Reject one complete candidate while preserving the active rule snapshot."""


def current() -> tuple[Rule, ...] | None:
    """Return an immutable active snapshot, or unknown after initial load failure."""
    return _current


def _unreadable(error: OSError) -> None:
    """Stop a directory traversal rather than silently dropping unreadable rules."""
    reason = f"规则目录无法读取：{error.filename}"
    raise RulesError(reason) from error


def _document(path: Path, directory: Path) -> Rules:
    """Report a bounded file's parse or field error without echoing its body."""
    name = path.relative_to(directory)
    try:
        if not path.is_file():
            reason = f"{name}：规则文件不是普通文件"
            raise RulesError(reason)
        with path.open("rb") as source:
            raw = source.read(MAX_FILE_SIZE + 1)
    except OSError as exc:
        reason = f"{name}：规则文件无法读取"
        raise RulesError(reason) from exc
    if len(raw) > MAX_FILE_SIZE:
        reason = f"{name}：规则文件超过 1 MiB"
        raise RulesError(reason)
    try:
        parsed = yaml.safe_load(raw.decode("utf-8"))
    except UnicodeError as exc:
        reason = f"{name}：规则文件需要 UTF-8 编码"
        raise RulesError(reason) from exc
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        position = f" 第 {mark.line + 1} 行、第 {mark.column + 1} 列" if mark else ""
        reason = f"{name}{position}：YAML 格式错误"
        raise RulesError(reason) from exc
    try:
        return Rules.model_validate({} if parsed is None else parsed)
    except ValidationError as exc:
        fields = "; ".join(
            ".".join(str(item) for item in error["loc"]) + ": " + error["msg"]
            for error in exc.errors(include_input=False)
        )
        reason = f"{name}：{fields}"
        raise RulesError(reason) from exc


def read(directory: Path) -> tuple[Rule, ...]:
    """Validate every YAML document before producing one stable ordered snapshot."""
    if not directory.is_dir():
        reason = f"规则目录不存在或不可读：{directory}"
        raise RulesError(reason)
    paths = sorted(
        root / name
        for root, _, names in directory.walk(on_error=_unreadable)
        for name in names
        if Path(name).suffix.lower() in {".yaml", ".yml"}
    )
    result: list[Rule] = []
    for path in paths:
        for index, rule in enumerate(_document(path, directory).rules, start=1):
            source = f"{path.relative_to(directory)}:{index}"
            for reply in rule.reply:
                if reply.image is not None:
                    try:
                        path_to_image = image_path(directory.parent, reply.image)
                        with path_to_image.open("rb") as image:
                            if not image.read(1):
                                raise ValueError("图片为空")  # noqa: TRY301
                    except (OSError, RuntimeError, ValueError) as exc:
                        raise RulesError(f"{source}：图片不可读取或路径无效") from exc
            result.append(rule.model_copy(update={"source": source}))
    return tuple(result)


def image_path(root: Path, name: str) -> Path:
    """Resolve an existing file inside the plugin data directory."""
    candidate = Path(name)
    if candidate.is_absolute():
        raise ValueError("图片路径必须是相对路径")
    base = root.resolve()
    path = (base / candidate).resolve(strict=True)
    if not path.is_relative_to(base) or not path.is_file():
        raise ValueError("图片不在插件数据目录内")
    return path


async def reload() -> tuple[Rule, ...]:
    """Serialize complete loads and settle read workers before releasing ownership."""
    global _current  # noqa: PLW0603 - one immutable rule snapshot per native plugin.
    async with _lock:
        worker = asyncio.create_task(asyncio.to_thread(read, DIRECTORY))
        cancelled = False
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                cancelled = True
        candidate = worker.result()
        if cancelled:
            raise asyncio.CancelledError
        _current = candidate
        return candidate


@nonebot.get_driver().on_startup
async def start() -> None:
    """Prepare the fixed directory and retain the reload command after a bad load."""
    try:
        DIRECTORY.mkdir(parents=True, exist_ok=True)
        example = DIRECTORY / "example.yaml.example"
        if not example.exists():
            try:
                with example.open("x", encoding="utf-8") as output:
                    output.write(EXAMPLE)
            except FileExistsError:
                pass
            except OSError:
                logger.warning("Cannot create reply rule example in {}", DIRECTORY)
        values = await reload()
    except (RulesError, OSError) as exc:
        logger.warning(
            "Reply rules unavailable in {}: {}; fix files and run replies reload",
            DIRECTORY,
            exc,
        )
    else:
        logger.info("Loaded {} reply rules from {}", len(values), DIRECTORY)
