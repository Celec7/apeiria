"""Declare native command matchers and handle their input."""

import asyncio

import nonebot
from arclet.alconna import Alconna, Args, Arparma, CommandMeta, MultiVar, Option
from nonebot.adapters import Bot, Event
from nonebot.log import logger
from nonebot.permission import SUPERUSER
from nonebot_plugin_alconna import AlconnaMatches, Match, on_alconna
from nonebot_plugin_alconna.uniseg import UniMessage

from apeiria.plugins.commands import NativeInput

from .config import Config
from .discover import details, discover
from .menu import _visible, permitted, policy
from .overrides import OverlayError, current, reload
from .presentation import detail, item, menu
from .render import Document, images

help_command = on_alconna(
    Alconna(
        "help",
        Args["query", MultiVar(str, "*"), ()],
        Option("--text", help_text="以文字显示"),
        Option("--hidden", help_text="查看隐藏命令（超级用户）"),
        meta=CommandMeta(description="查看已加载插件的功能和用法"),
    ),
    aliases={"帮助", "菜单", "功能"},
    use_cmd_start=True,
    extensions=[NativeInput],
    use_origin=False,
    use_cmd_sep=False,
    priority=nonebot.get_plugin_config(Config).help.priority,
    block=True,
)


@help_command.handle()
async def show_help(
    bot: Bot,
    event: Event,
    query: Match[tuple[str, ...]],
    result: Arparma = AlconnaMatches(),
) -> None:
    """Render a deterministic menu or an unambiguous loaded plugin detail."""
    owner = await SUPERUSER(bot, event)
    text = " ".join(query.result).strip().casefold()
    if text == "reload" and owner:
        try:
            reload()
        except OverlayError as exc:
            await help_command.finish(f"菜单重载失败，保留当前菜单：{exc}")
        await help_command.finish("已重载帮助菜单。")
    snapshot = await policy()
    options = nonebot.get_plugin_config(Config).help
    overlay = current()
    entries = discover(owner=owner, hidden=owner and result.find("hidden"))
    plugins = []
    for plugin in nonebot.get_loaded_plugins():
        setting = overlay.plugins.get(plugin.module_name)
        if setting and setting.hidden:
            continue
        if not plugin.metadata and not entries.get(plugin.id_):
            continue
        if not permitted(plugin, bot, event, snapshot) or not _visible(
            plugin, bot, owner=owner, hidden=set(options.hidden)
        ):
            continue
        plugins.append(item(plugin, entries.get(plugin.id_, []), setting))
    plugins.sort(
        key=lambda value: (value.group or "", value.order, value.name.casefold())
    )
    if not text:
        prefixes = nonebot.get_driver().config.command_start
        prefix = (
            min(prefixes, key=lambda value: (len(value), value)) if prefixes else ""
        )
        await output(
            bot, menu(options.title, plugins, prefix), text=result.find("text")
        )
        return
    exact = [value for value in plugins if text in {n.casefold() for n in value.names}]
    matches = exact or [
        value for value in plugins if any(text in n.casefold() for n in value.names)
    ]
    if not matches:
        await help_command.finish("未找到可见插件，请使用 help 查看功能菜单。")
    if len(matches) != 1:
        await help_command.finish(
            "匹配到多个插件，请使用完整模块名：\n"
            + "\n".join(value.plugin.module_name for value in matches)
        )
    value = matches[0]
    setting = overlay.plugins.get(value.plugin.module_name)
    discovered_details = (
        []
        if setting and setting.replace
        else details(
            value.plugin.id_,
            owner=owner,
            hidden=owner and result.find("hidden"),
            excluded={key for key, entry in setting.entries.items() if entry.hidden}
            if setting
            else None,
        )
    )
    native_usage = "\n\n".join(discovered_details)
    await output(bot, detail(value, native_usage), text=result.find("text"))


_render_slots = asyncio.Semaphore(2)


async def output(bot: Bot, content: Document, *, text: bool) -> None:
    """Send rendered pages once; use text if rendering is unavailable before sending."""
    if text or bot.adapter.get_name() == "Console":
        await help_command.finish(content.text)
    try:
        async with _render_slots:
            pages = await asyncio.to_thread(images, content)
    except Exception:  # noqa: BLE001 - fallback occurs before any image is sent.
        logger.exception("Help image rendering failed; using text")
        await help_command.finish(content.text)
    for page in pages:
        await UniMessage.image(raw=page).send(bot=bot, fallback=False)
