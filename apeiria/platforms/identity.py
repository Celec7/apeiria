"""Represent a physical platform identity without inferring aliases."""

from dataclasses import dataclass

_ADAPTER_PLATFORMS = {
    "OneBot V11": "onebot.v11",
    "OneBot V12": "onebot.v12",
    "Milky": "milky",
    "WebChat": "webchat",
    "Discord": "discord",
    "Feishu": "feishu",
    "QQ": "qq",
}


def adapter_namespace(adapter: str) -> str:
    """Normalize an adapter display name into its protocol namespace.

    Args:
        adapter: Native NoneBot adapter display name.

    Returns:
        The lowercase, dot-separated adapter namespace.
    """
    return adapter.lower().replace(" ", ".")


def platform_for_adapter(adapter: str, platform: str | None = None) -> str:
    """Resolve an adapter name through explicit platform mappings.

    Args:
        adapter: Native NoneBot adapter display name.
        platform: Underlying platform reported by an adapter such as Satori.

    Returns:
        The canonical protocol-qualified platform namespace.

    Raises:
        ValueError: If the adapter has no explicit platform mapping.
    """
    if adapter == "Satori" and platform:
        return f"satori.{platform}"
    try:
        return _ADAPTER_PLATFORMS[adapter]
    except KeyError as exc:
        raise ValueError from exc


def supports_adapter(adapter: str) -> bool:
    """Return whether this build has a platform package for an adapter display name."""
    return adapter == "Satori" or adapter in _ADAPTER_PLATFORMS


def is_registered_platform(platform: str) -> bool:
    """Return whether a namespace belongs to an explicitly known Adapter map."""
    known = set(_ADAPTER_PLATFORMS.values())
    return platform in known or (
        platform.startswith("satori.") and len(platform) > len("satori.")
    )


@dataclass(frozen=True, slots=True)
class PlatformIdentity:
    """Identify one physical subject in one exact platform namespace.

    Args:
        platform: Canonical platform and protocol name.
        subject: Physical subject identifier assigned by that platform.
    """

    platform: str
    subject: str

    def __post_init__(self) -> None:
        """Reject incomplete identities without guessing a platform alias."""
        if not self.platform or ":" in self.platform:
            raise ValueError
        if not self.subject or ":" in self.subject:
            raise ValueError

    @classmethod
    def parse(cls, value: str) -> PlatformIdentity:
        """Parse one fully qualified ``platform:subject`` identity."""
        platform, separator, subject = value.partition(":")
        if not separator or ":" in subject:
            raise ValueError
        return cls(platform=platform, subject=subject)

    @classmethod
    def parse_registered(cls, value: object) -> PlatformIdentity:
        """Require a string principal in an explicitly registered namespace."""
        if not isinstance(value, str):
            raise TypeError
        identity = cls.parse(value)
        if not is_registered_platform(identity.platform):
            raise ValueError
        return identity

    def __str__(self) -> str:
        """Return the canonical platform-qualified identity."""
        return f"{self.platform}:{self.subject}"
