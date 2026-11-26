"""Associate committed message identity with one native event-processing state."""

from collections.abc import Mapping, MutableMapping

from nonebot.matcher import current_matcher

from apeiria.messaging.types import MessageRef

_REFERENCE = "apeiria.messaging.reference"


def message_ref(state: Mapping[str, object]) -> MessageRef | None:
    """Read the observer's association without interpreting or persisting an Event.

    This is an identity reference, not an authorization token. Consumers must
    resolve its current validity and apply their own access policy.
    """
    value = state.get(_REFERENCE)
    return value if isinstance(value, MessageRef) else None


def remember(state: MutableMapping[str, object], reference: MessageRef | None) -> None:
    """Bind the current result, including absence, over any saved Matcher state."""
    state[_REFERENCE] = reference


def current_source() -> MessageRef | None:
    """Read the native Matcher's observed source without granting authority."""
    from apeiria.messaging.origin import is_internal_input

    if is_internal_input():
        return None
    try:
        state = current_matcher.get().state
    except LookupError:
        return None
    return message_ref(state)
