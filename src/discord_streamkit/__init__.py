"""Bounded incremental message replies for discord.py."""

from .destination import Destination, DiscordDestination
from .errors import (
    DeliveryUnknown,
    LimitExceeded,
    MessageDeleted,
    PermissionDenied,
    RateLimited,
    StreamClosed,
    StreamError,
)
from .render import length, split_text
from .stream import StreamReply

__all__ = [
    "DeliveryUnknown",
    "Destination",
    "DiscordDestination",
    "LimitExceeded",
    "MessageDeleted",
    "PermissionDenied",
    "RateLimited",
    "StreamClosed",
    "StreamError",
    "StreamReply",
    "length",
    "split_text",
]
