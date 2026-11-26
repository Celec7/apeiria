"""Declare the native plugins and dependencies shipped with the application."""

__all__ = ["APP_DEPENDENCIES", "BUILTINS", "protects_application_dependency"]

BUILTINS = (
    "apeiria.plugins.help",
    "apeiria.plugins.ai",
    "apeiria.plugins.admin",
    "apeiria.plugins.requests",
    "apeiria.plugins.repeater",
    "apeiria.plugins.replies",
    "apeiria.plugins.relay",
    "apeiria.plugins.revoke",
    "apeiria.plugins.reminders",
    "apeiria.plugins.agent_tasks",
    "apeiria.plugins.sudo",
)


APP_DEPENDENCIES = ("nonebot_plugin_alconna", "nonebot_plugin_uninfo")


def protects_application_dependency(module: str) -> bool:
    """Return whether a disabled module rule overlaps an application dependency.

    Args:
        module: Native module path that a user wants to disable.
    """
    return any(
        module == required
        or module.startswith(f"{required}.")
        or required.startswith(f"{module}.")
        for required in APP_DEPENDENCIES
    )
