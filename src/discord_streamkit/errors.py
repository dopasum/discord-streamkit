"""Failures that close a stream without retrying an ambiguous post."""


class StreamError(Exception):
    """Base class for stream delivery and rendering errors."""


class StreamClosed(StreamError):
    """A delta was written after completion, cancellation, or failure."""


class LimitExceeded(StreamError):
    """The next grapheme, post, input or attachment would exceed a limit."""


class DeliveryUnknown(StreamError):
    """Discord may already have received the last request. Do not blindly retry."""


class MessageDeleted(StreamError):
    """The reply target, edited message, or channel no longer exists."""


class PermissionDenied(StreamError):
    """The bot cannot post, edit, or attach a file here."""


class RateLimited(StreamError):
    """A destination explicitly rejected the operation before delivery."""

    def __init__(self, retry_after: float | None = None) -> None:
        self.retry_after = retry_after
        super().__init__(f"Rate limited (retry after {retry_after!r} seconds)")
