"""Keep native protocol supplements separate from shared Messaging behavior."""

from apeiria.messaging.adapters.base import (
    BasePlatform,
    Confirmation,
    message_id,
)
from apeiria.messaging.adapters.contracts import (
    NativeHandles,
    OperationContext,
    PlatformActions,
    Receipt,
    ResolvedContent,
    RoleView,
    SendContext,
    SendResult,
)
from apeiria.messaging.adapters.platforms import actions_for, spec_for
from apeiria.messaging.adapters.registry import (
    ObservationOps,
    Platform,
    PlatformRegistry,
    RequestOps,
    RevokeOps,
    platform_key,
)
from apeiria.messaging.adapters.spec import (
    ActionKind,
    ActionSpec,
    AdapterSpec,
    ContentSpec,
    Implementation,
    SupportContext,
)

__all__ = [
    "ActionKind",
    "ActionSpec",
    "AdapterSpec",
    "BasePlatform",
    "Confirmation",
    "ContentSpec",
    "Implementation",
    "NativeHandles",
    "ObservationOps",
    "OperationContext",
    "Platform",
    "PlatformActions",
    "PlatformRegistry",
    "Receipt",
    "RequestOps",
    "ResolvedContent",
    "RevokeOps",
    "RoleView",
    "SendContext",
    "SendResult",
    "SupportContext",
    "actions_for",
    "message_id",
    "platform_key",
    "spec_for",
]
