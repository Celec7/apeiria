"""Escalate repeated background maintenance failures without stopping work."""

from nonebot.log import logger

FAILURE_ESCALATION = 5


def report_failure(owner: str, failures: int, error: BaseException) -> None:
    """Log a warning until one failure streak reaches the shared threshold."""
    if failures >= FAILURE_ESCALATION:
        logger.opt(exception=error).error(
            "{} failed {} consecutive times", owner, failures
        )
        return
    logger.warning(
        "{} failed {} consecutive times ({}); retrying",
        owner,
        failures,
        type(error).__name__,
    )
