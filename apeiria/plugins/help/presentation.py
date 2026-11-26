"""Combine discovered native entries with explicitly marked menu overrides."""

from collections import Counter
from dataclasses import dataclass

from nonebot.plugin import Plugin

from .discover import Trigger
from .overrides import Plugin as Override
from .render import Block, Document

_MENU_ENTRY_LIMIT = 4


@dataclass(frozen=True)
class Item:
    """Describe one visible plugin without changing its runtime behavior."""

    plugin: Plugin
    name: str
    description: str
    group: str | None
    order: int
    entries: tuple[str, ...]
    search: tuple[str, ...]
    custom: bool

    @property
    def names(self) -> set[str]:
        """Return searchable plugin and displayed entry identities."""
        values = {self.plugin.id_, self.plugin.module_name, self.name}
        if self.plugin.metadata:
            values.add(self.plugin.metadata.name)
        values.update(self.search)
        return values


def item(plugin: Plugin, entries: list[Trigger], override: Override | None) -> Item:
    """Apply a single plugin's presentation settings to its discovered entries."""
    metadata = plugin.metadata
    name = metadata.name if metadata else plugin.module_name
    description = metadata.description if metadata else ""
    if override is None:
        return Item(
            plugin,
            name,
            description,
            None,
            0,
            tuple("、".join(entry.forms) for entry in entries),
            tuple(name for entry in entries for name in (entry.key, *entry.forms)),
            custom=False,
        )
    rendered: list[str] = []
    searchable: list[str] = []
    if not override.replace:
        for entry in entries:
            setting = override.entries.get(entry.key)
            if setting is None:
                rendered.append("、".join(entry.forms))
                searchable.extend((entry.key, *entry.forms))
            elif not setting.hidden:
                value = setting.name or "、".join(entry.forms)
                searchable.extend((entry.key, *entry.forms, value))
                if setting.description:
                    value += f"：{setting.description}"
                rendered.append(value + "（自定义）")
    for extra in override.extra:
        if extra.name and not extra.hidden:
            value = extra.name
            searchable.append(value)
            if extra.description:
                value += f"：{extra.description}"
            rendered.append(value + "（自定义）")
    return Item(
        plugin,
        override.name or name,
        override.description if override.description is not None else description,
        override.group,
        override.order,
        tuple(rendered),
        tuple(searchable),
        custom=True,
    )


def menu(title: str, plugins: list[Item], prefix: str) -> Document:
    """Describe a compact index for both text and image outputs."""
    hint = f"发送 {prefix}help <功能> 查看详情"
    blocks: list[Block] = []
    grouped = any(value.group for value in plugins)
    previous = None
    counts = Counter(value.name.casefold() for value in plugins)
    for value in plugins:
        group = value.group or "其他"
        if grouped and group != previous:
            blocks.append(Block("group", group + "（自定义分组）"))
            previous = group
        mark = "（自定义）" if value.custom else ""
        identity = (
            f"（{value.plugin.module_name}）"
            if counts[value.name.casefold()] > 1
            else ""
        )
        blocks.append(Block("item", value.name + mark + identity))
        if value.description:
            blocks.append(Block("description", value.description))
        if value.entries:
            entries = "、".join(value.entries[:_MENU_ENTRY_LIMIT])
            if len(value.entries) > _MENU_ENTRY_LIMIT:
                entries += " …"
            blocks.append(Block("entries", entries))
    blocks.append(Block("hint", hint))
    lines = [title]
    for block in blocks:
        if block.kind in {"item", "group"}:
            lines.append("\n" + block.text)
        elif block.kind == "hint":
            lines.append("\n  " + block.text)
        else:
            lines.append("  " + block.text)
    return Document(title, "\n".join(lines), tuple(blocks))


def detail(value: Item, native_usage: str) -> Document:
    """Present discovered entries and author-provided usage as separate sections."""
    metadata = value.plugin.metadata
    mark = "（自定义）" if value.custom else ""
    usage = metadata.usage if metadata else ""
    title = f"{value.name}{mark}"
    content = (
        f"{title}\n{value.description}\n模块：{value.plugin.module_name}"
        f"\n入口：{'、'.join(value.entries)}"
        f"\n已注册命令：\n{native_usage or '无可识别的详细命令。'}"
        f"\n作者用法：\n{usage or '该插件未提供用法说明。'}"
    )
    blocks = [Block("description", value.description)]
    if value.entries:
        blocks.extend(
            (Block("section", "入口"), Block("entries", "、".join(value.entries)))
        )
    if native_usage:
        blocks.extend((Block("section", "已注册命令"), Block("body", native_usage)))
    if usage:
        blocks.extend((Block("section", "作者用法"), Block("body", usage)))
    blocks.append(Block("hint", f"模块：{value.plugin.module_name}"))
    return Document(title, content, tuple(blocks))
