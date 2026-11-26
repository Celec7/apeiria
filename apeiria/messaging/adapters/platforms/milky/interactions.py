"""Prepare Milky reaction targets from persisted native identities."""

import re

from apeiria.messaging.adapters.contracts import ReactionPlan
from apeiria.messaging.types import Channel, Message, ReactionRequest
from apeiria.platforms.values import MessageAnchor, ReactionSpec, SceneRef

_IDENTITY = re.compile(r"([0-9]+)@group:([^:]+)")
_REACTION = re.compile(r"qq:([0-9]{1,6})")


def prepare_reaction(
    channel: Channel, target: Message, request: ReactionRequest
) -> ReactionPlan | None:
    """Validate Milky's sequence scope and QQ face namespace."""
    if channel.kind != "group" or not channel.target.isascii():
        return None
    if not channel.target.isdecimal() or target.external_id is None:
        return None
    identity = _IDENTITY.fullmatch(target.external_id)
    reaction = _REACTION.fullmatch(request.reaction)
    if identity is None or identity.group(2) != channel.target or reaction is None:
        return None
    scene = SceneRef(channel.kind, channel.target, channel.parent)
    return ReactionPlan(
        MessageAnchor(target.external_id, scene, sequence=int(identity.group(1))),
        ReactionSpec(namespace="qq", value=reaction.group(1), remove=request.remove),
    )
