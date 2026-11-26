"""Expose detached message trait projections."""

from apeiria.messaging.traits.projection import media, mentions, project, reply
from apeiria.messaging.traits.types import (
    Content,
    Media,
    Mention,
    Projection,
    ProjectionIssue,
    Reply,
)

__all__ = [
    "Content",
    "Media",
    "Mention",
    "Projection",
    "ProjectionIssue",
    "Reply",
    "media",
    "mentions",
    "project",
    "reply",
]
