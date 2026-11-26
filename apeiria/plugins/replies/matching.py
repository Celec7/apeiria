"""Match concise rules and render bounded literal text templates."""

import random
from string import Formatter

from .config import Rule

MAX_REPLY_LENGTH = 65536


def eligible(rule: Rule, scene: str, target: str, user: str) -> bool:
    """Combine scene and sender inclusion with independent exclusions."""
    return (
        rule.enabled
        and (not rule.scenes or scene in rule.scenes)
        and (not rule.groups or target in rule.groups)
        and target not in rule.exclude_groups
        and (not rule.users or user in rule.users)
        and user not in rule.exclude_users
    )


def select(rule: Rule, text: str, *, to_me: bool) -> tuple[str, dict[str, str]] | None:
    """Match plain text and select the rule at most once after a probability draw."""
    if rule.to_me and not to_me:
        return None
    condition = rule.match
    text = text.strip() if condition.strip else text
    left = text.casefold() if condition.ignore_case else text
    for index, raw in enumerate(condition.patterns):
        pattern = raw.strip() if condition.strip else raw
        right = pattern.casefold() if condition.ignore_case else pattern
        captures: dict[str, str] = {}
        if condition.kind == "regex":
            found = condition.expressions[index].search(text)
            if not found:
                continue
            trigger = found.group()
            captures = {
                name: value
                for name, value in found.groupdict().items()
                if value is not None
            }
        else:
            hit = (
                (condition.kind == "full" and left == right)
                or (condition.kind == "contains" and right in left)
                or (condition.kind == "start" and left.startswith(right))
                or (condition.kind == "end" and left.endswith(right))
            )
            if not hit:
                continue
            trigger = text
        return (trigger, captures) if random.random() < rule.chance else None
    return None


def render(template: str, context: dict[str, str]) -> str:
    """Render present flat variables and refuse missing or oversized results."""
    parts = []
    size = 0
    for literal, name, _, _ in Formatter().parse(template):
        if name is not None and name not in context:
            message = f"模板变量 {name} 在当前场景不可用"
            raise ValueError(message)
        value = context[name] if name is not None else ""
        size += len(literal) + len(value)
        if size > MAX_REPLY_LENGTH:
            message = "回复展开后超过 65536 个字符"
            raise ValueError(message)
        parts.extend((literal, value))
    return "".join(parts)
