"""Read and edit package-owned native extension declarations."""

from collections.abc import Mapping

from apeiria.extension_entries import Entry, entry_index, parse_groups

from .models import Config, ConfigError


def extension_records(
    settings: Config, section: str
) -> Mapping[str, tuple[str | None, Entry]]:
    """Read package-owned entries for one native extension section."""
    return entry_index(parse_groups(getattr(settings, section)))


def extension_modules(settings: Config) -> set[str]:
    """List configured native identities independently of their owning package."""
    return {
        *extension_records(settings, "plugins"),
        *extension_records(settings, "adapters"),
    }


def disabled_modules(settings: Config, section: str) -> tuple[str, ...]:
    """Derive native import restrictions from each entry's loading policy."""
    return tuple(
        module
        for module, (_, entry) in extension_records(settings, section).items()
        if entry.load == "disabled"
    )


def active_modules(settings: Config, section: str) -> set[str]:
    """Select explicit startup intent from configured entries."""
    return {
        module
        for module, (_, entry) in extension_records(settings, section).items()
        if entry.load == "enabled"
    }


def put_extension(
    settings: Config,
    section: str,
    module: str,
    entry: Entry,
    *,
    owner: str | None = None,
) -> None:
    """Replace one entry while preserving its parameters and configuration owner.

    New grouped entries need a proven owner. Moving an entry between
    distributions is rejected until its source is checked.
    """
    if section == "adapters" and entry.load == "dependency":
        message = "Adapter 必须明确选择启用或关闭"
        raise ConfigError(message)
    groups = parse_groups(getattr(settings, section))
    existing = entry_index(groups).get(module)
    previous = existing[0] if existing else None
    owner = owner or previous
    if owner is None:
        raise ConfigError("请先在扩展管理确认此入口的来源，再保存参数或加载策略")
    if previous is not None and previous != owner:
        raise ConfigError("入口已有其他配置归属，请先核对安装来源")
    raw = {name: group.model_dump(exclude_unset=True) for name, group in groups.items()}
    if previous is not None and previous != owner:
        del raw[previous]["entries"][module]
        if not raw[previous]["entries"]:
            del raw[previous]
    raw.setdefault(owner, {"entries": {}})["entries"][module] = entry.model_dump()
    validated = parse_groups(raw)
    setattr(
        settings,
        section,
        {
            name: group.model_dump(exclude_unset=True)
            for name, group in validated.items()
        },
    )
