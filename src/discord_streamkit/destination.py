"""Transport boundary and notification-safe discord.py adapter."""

from __future__ import annotations

import io
from collections.abc import Iterator
from contextlib import closing, contextmanager
from typing import Protocol, TypedDict

import discord

from .errors import (
    DeliveryUnknown,
    LimitExceeded,
    MessageDeleted,
    PermissionDenied,
    RateLimited,
    StreamError,
)


class _Options(TypedDict, total=False):
    view: discord.ui.View


class Destination(Protocol):
    """An ordered, single-reply transport. Custom transports own mention safety."""

    async def send(self, text: str) -> object:
        """Post new text and return a handle for subsequent edits."""
        ...

    async def edit(self, handle: object, text: str) -> None:
        """Replace a previously sent message."""
        ...

    async def attach(self, data: bytes) -> None:
        """Send the UTF-8 overflow as a text attachment."""
        ...


@contextmanager
def _discord_errors() -> Iterator[None]:
    try:
        yield
    except discord.RateLimited as exc:
        raise RateLimited(exc.retry_after) from exc
    except discord.HTTPException as exc:
        if exc.status == 403:
            raise PermissionDenied(str(exc)) from exc
        if exc.status == 404:
            raise MessageDeleted(str(exc)) from exc
        if exc.status == 429:
            try:
                delay = float(exc.response.headers["Retry-After"])
            except (KeyError, ValueError, TypeError, AttributeError):
                delay = None
            raise RateLimited(delay) from exc
        if exc.status == 413 or exc.code == 40005:
            raise LimitExceeded("Attachment rejected by Discord") from exc
        if exc.status >= 500 or exc.status == 408:
            raise DeliveryUnknown(str(exc)) from exc
        raise StreamError(str(exc)) from exc


class DiscordDestination:
    """Reply once, then post continuations to the same channel with no pings.

    An optional discord.ui.View is attached only to the first reply. Let
    discord.py manage rate limits; a propagated 429 is terminal.
    """

    def __init__(
        self, message: discord.Message, *, view: discord.ui.View | None = None
    ) -> None:
        self._message = message
        self._view = view
        self._first = True

    async def send(self, text: str) -> discord.Message:
        """Send a silent reply or a silent continuation."""
        with _discord_errors():
            mentions = discord.AllowedMentions.none()
            if self._first:
                options: _Options = {} if self._view is None else {"view": self._view}
                sent = await self._message.reply(
                    text,
                    allowed_mentions=mentions,
                    mention_author=False,
                    silent=True,
                    **options,
                )
                self._first = False
                return sent
            return await self._message.channel.send(
                text, allowed_mentions=mentions, silent=True
            )

    async def edit(self, handle: object, text: str) -> None:
        """Replace the text while explicitly suppressing parsed mentions."""
        if not isinstance(handle, discord.Message):
            raise TypeError("Expected a discord.Message returned by send()")
        with _discord_errors():
            await handle.edit(
                content=text, allowed_mentions=discord.AllowedMentions.none()
            )

    async def attach(self, data: bytes) -> None:
        """Send only the continuation, checking the guild upload limit if known."""
        guild = self._message.guild
        if guild is not None and len(data) > guild.filesize_limit:
            raise LimitExceeded("Attachment exceeds the guild upload limit")
        with (
            _discord_errors(),
            closing(
                discord.File(io.BytesIO(data), filename="continuation.txt")
            ) as file,
        ):
            await self._message.channel.send(
                file=file, allowed_mentions=discord.AllowedMentions.none(), silent=True
            )
