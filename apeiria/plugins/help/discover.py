"""Discover recognizable entries from the live NoneBot matcher registry."""

import contextlib
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

import nonebot
from arclet.alconna import Alconna, command_manager
from arclet.alconna.formatter import TextFormatter
from nonebot.log import logger
from nonebot.matcher import Matcher, matchers
from nonebot.permission import SUPERUSER
from nonebot.rule import (
    CommandRule,
    EndswithRule,
    FullmatchRule,
    KeywordsRule,
    StartswithRule,
)
from nonebot_plugin_alconna.rule import AlconnaRule


@dataclass(frozen=True)
class Trigger:
    """Retain a stable override key and actual recognizable input forms."""

    key: str
    forms: tuple[str, ...]


def _forms(key: str, prefixes: list[str] | tuple[str, ...]) -> Trigger:
    """Build distinct literal trigger forms without inventing a prefix."""
    return Trigger(key, tuple(sorted({prefix + key for prefix in prefixes})))


def _entries(matcher: type[Matcher], *, hidden: bool) -> set[Trigger]:
    """Extract only recognizable native rules and their registered prefixes."""
    entries: set[Trigger] = set()
    for checker in matcher.rule.checkers:
        rule = checker.call
        if isinstance(rule, CommandRule):
            config = nonebot.get_driver().config
            starts = config.command_start
            for command in rule.cmds:
                separators = config.command_sep if len(command) > 1 else {""}
                key = " ".join(command)
                entries.add(
                    Trigger(
                        key,
                        tuple(
                            sorted(
                                {
                                    start + separator.join(command)
                                    for start in starts
                                    for separator in separators
                                }
                            )
                        ),
                    )
                )
        elif isinstance(rule, (FullmatchRule, StartswithRule, EndswithRule)):
            entries.update(_forms(value, ("",)) for value in rule.msg)
        elif isinstance(rule, KeywordsRule):
            entries.update(_forms(value, ("",)) for value in rule.keywords)
        elif isinstance(rule, AlconnaRule):
            entries.update(_alconna_entries(rule, hidden=hidden))
    return {entry for entry in entries if entry.key and entry.forms}


def _alconna_entries(rule: AlconnaRule, *, hidden: bool) -> set[Trigger]:
    """Read literal Alconna command and shortcut prefixes from its registration."""
    command = rule.command()
    if command is None or command_manager.is_disable(command):
        return set()
    if command.meta.hide and not hidden:
        return set()
    prefixes = tuple(value for value in command.prefixes if isinstance(value, str))
    entries: set[Trigger] = set()
    if not command.prefixes or prefixes:
        for name in {str(command.command), *(str(alias) for alias in command.aliases)}:
            if name and not name.startswith("re:"):
                entries.add(_forms(name, prefixes or ("",)))
    if hidden or not command.meta.hide_shortcut:
        with contextlib.suppress(ValueError):
            for name, shortcut in command_manager.get_shortcut(command).items():
                shortcut_prefixes = getattr(shortcut, "prefixes", None) or [""]
                entries.add(_forms(name, shortcut_prefixes))
    return entries


def active_matchers() -> Iterator[type[Matcher]]:
    """Yield live, nontemporary message matchers from the current registry."""
    for group in list(matchers.values()):
        for matcher in list(group):
            if (
                matcher.type not in {"", "message"}
                or matcher.temp
                or not matcher.plugin_id
            ):
                continue
            expiry = matcher.expire_time
            if expiry and expiry <= datetime.now(expiry.tzinfo):
                continue
            yield matcher


def has_visible_entries(matcher: type[Matcher]) -> bool:
    """Exclude hidden native commands from plugin-level visibility decisions."""
    return bool(_entries(matcher, hidden=False))


def _entry_order(value: Trigger) -> tuple[bool, str]:
    """Prefer human-readable CJK triggers before technical Latin aliases."""
    chinese = any("\u3400" <= character <= "\u9fff" for character in value.key)
    return not chinese, value.key.casefold()


def discover(*, owner: bool, hidden: bool = False) -> dict[str, list[Trigger]]:
    """Return current recognizable entries grouped by their native plugin identity."""
    result: dict[str, set[Trigger]] = defaultdict(set)
    for matcher in active_matchers():
        plugin_id = matcher.plugin_id
        if plugin_id is None:
            continue
        if not owner and matcher.permission.checkers == SUPERUSER.checkers:
            continue
        result[plugin_id].update(_entries(matcher, hidden=hidden))
    return {
        plugin: sorted(entries, key=_entry_order) for plugin, entries in result.items()
    }


def details(
    plugin_id: str,
    *,
    owner: bool,
    hidden: bool = False,
    excluded: set[str] | None = None,
) -> list[str]:
    """Return native Alconna usage for the plugin's eligible active commands."""
    result: set[str] = set()
    for matcher in active_matchers():
        if matcher.plugin_id != plugin_id:
            continue
        if not owner and matcher.permission.checkers == SUPERUSER.checkers:
            continue
        if excluded and excluded.intersection(
            entry.key for entry in _entries(matcher, hidden=hidden)
        ):
            continue
        for checker in matcher.rule.checkers:
            rule = checker.call
            if not isinstance(rule, AlconnaRule):
                continue
            command = rule.command()
            if command is None or command_manager.is_disable(command):
                continue
            if command.meta.hide and not hidden:
                continue
            try:
                result.add(_help_text(command))
            except Exception:  # noqa: BLE001 - third-party formatters are arbitrary code.
                logger.exception("Failed to format Alconna help from {}", plugin_id)
    return sorted(result, key=str.casefold)


def _help_text(command: Alconna) -> str:
    """Remove Alconna's default placeholder without altering authored usage."""
    text = command.get_help()
    if (
        type(command.formatter) is TextFormatter
        and command.meta.description == "Unknown"
    ):
        lines = text.splitlines()
        if len(lines) > 1 and lines[1].strip() == "Unknown":
            del lines[1]
            text = "\n".join(lines)
    return text
