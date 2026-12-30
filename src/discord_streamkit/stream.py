"""A serialized, write-driven reply with exactly one editable tail."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from types import TracebackType
from typing import Literal, Self, TypeVar

import aiohttp
import discord

from .destination import Destination, DiscordDestination
from .errors import DeliveryUnknown, LimitExceeded, RateLimited, StreamClosed
from .render import Part, TableFormatter, first_part, length, validate_limit

_T = TypeVar("_T")


class StreamReply:
    """Accumulate *deltas* and periodically update the last visible message.

    Writes drive updates using a monotonic clock; no timer task remains
    between writes. A successful context exit calls finish(), while an
    exception cancels pending changes. Treat each instance as single-use.

    max_bytes caps UTF-8 input and table-expanded output separately. With
    overflow="attach", text beyond max_messages is posted as one UTF-8 file
    on finish. Only custom destinations are retried on explicit RateLimited.
    """

    def __init__(
        self,
        message: discord.Message | Destination,
        *,
        update_interval: float = 1.0,
        limit: int = 2000,
        tables: bool = False,
        max_messages: int = 10,
        max_bytes: int = 1_000_000,
        overflow: Literal["error", "attach"] = "error",
        attachment_limit: int = 8_000_000,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        max_retries: int = 1,
        max_retry_after: float = 5.0,
    ) -> None:
        validate_limit(limit)
        if not all(
            math.isfinite(v) and v >= 0 for v in (update_interval, max_retry_after)
        ):
            raise ValueError("Timing limits must be finite and nonnegative")
        if not all(
            isinstance(n, int) and n > 0
            for n in (max_messages, max_bytes, attachment_limit)
        ):
            raise ValueError("Size and message limits must be positive integers")
        if not isinstance(max_retries, int) or max_retries < 0:
            raise ValueError("max_retries must be a nonnegative integer")
        if overflow not in ("error", "attach"):
            raise ValueError("Expected overflow='error' or 'attach'")
        self._dest: Destination = (
            DiscordDestination(message)
            if isinstance(message, discord.Message)
            else message
        )
        self._clock, self._sleep = clock, sleep
        self._interval, self._limit = update_interval, limit
        self._tables = TableFormatter() if tables else None
        self._max_messages, self._max_bytes = max_messages, max_bytes
        self._overflow, self._attachment_limit = overflow, attachment_limit
        self._retries = 0 if isinstance(self._dest, DiscordDestination) else max_retries
        self._max_wait = max_retry_after
        self._lock = asyncio.Lock()
        self._closed = False
        self._last_update = -math.inf
        self._input_size = self._output_size = self._posted = 0
        self._pending: list[str] = []
        self._tail = ""
        self._fence: str | None = None
        self._handle: object = None
        self._shown = ""
        self._visible_chars = 0
        self._attaching = False

    @property
    def closed(self) -> bool:
        """True if the stream has finished, failed or been cancelled."""
        return self._closed

    async def __aenter__(self) -> Self:
        self._check_open()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if exc_type is None:
            await self.finish()
        else:
            await self.cancel()

    def _check_open(self) -> None:
        if self._closed:
            raise StreamClosed("Stream has ended")

    async def write(self, delta: str) -> None:
        """Append new text only; repeated cumulative input will be duplicated."""
        async with self._lock:
            self._check_open()
            if not isinstance(delta, str):
                raise TypeError("Expected a text delta")
            if not delta:
                return
            self._input_size += len(delta.encode())
            if self._input_size > self._max_bytes:
                self._closed = True
                raise LimitExceeded("Input exceeds max_bytes")
            self._pending.append(delta)
            if (
                not self._attaching
                and self._clock() - self._last_update >= self._interval
            ):
                await self._update(final=False)

    async def flush(self) -> None:
        """Immediately publish pending text, leaving the stream open."""
        async with self._lock:
            if not self._closed:
                await self._update(final=False)

    async def finish(self) -> None:
        """Publish remaining text and close. Repeated calls do nothing."""
        try:
            async with self._lock:
                if not self._closed:
                    await self._update(final=True)
                    self._closed = True
        except asyncio.CancelledError:
            # Cancellation may arrive while a writer still holds the lock.
            # Stop it before it starts a second request.
            await self.cancel()
            raise

    async def cancel(self) -> None:
        """Stop before the next request; an in-flight request may still arrive."""
        self._closed = True
        self._pending.clear()

    async def _deliver(self, request: Callable[[], Awaitable[_T]]) -> _T:
        retries = self._retries
        while True:
            self._check_open()
            try:
                return await request()
            except RateLimited as exc:
                wait = exc.retry_after
                if not retries or wait is None or not 0 <= wait <= self._max_wait:
                    raise
                retries -= 1
                await self._sleep(wait)
            except (OSError, aiohttp.ClientError) as exc:
                raise DeliveryUnknown(
                    "Request outcome uncertain; inspect before retrying"
                ) from exc

    async def _show(self, text: str) -> None:
        if isinstance(self._dest, DiscordDestination) and text.isspace():
            # Discord rejects whitespace-only messages. Keep the original
            # characters and reserve space for a non-whitespace marker.
            text = "\u200b" + text
        if not self._shown:
            self._handle = await self._deliver(lambda: self._dest.send(text))
            self._posted += 1
        elif self._shown != text:
            await self._deliver(lambda: self._dest.edit(self._handle, text))
        self._shown = text

    def _part(self, source: str, start: int, *, final: bool) -> Part:
        visible_end = start + self._visible_chars
        part = first_part(
            source,
            start,
            self._fence,
            self._limit,
            provisional=not final,
            visible_end=visible_end,
        )
        if (
            isinstance(self._dest, DiscordDestination)
            and part.text.isspace()
            and length(part.text) == self._limit
        ):
            part = first_part(
                source, start, self._fence, self._limit - 1, visible_end=visible_end
            )
        return part

    async def _update(self, *, final: bool) -> None:
        try:
            await self._render(final=final)
        except BaseException:
            # Includes CancelledError. Unknown outcomes are never replayed.
            self._closed = True
            raise

    async def _render(self, *, final: bool) -> None:
        delta = "".join(self._pending)
        self._pending.clear()
        preview = ""
        if self._tables is not None:
            delta = self._tables.feed(
                delta, final=final, budget=self._max_bytes - self._output_size
            )
            preview = self._tables.preview
            self._output_size += len(delta.encode())
            if self._output_size > self._max_bytes:
                raise LimitExceeded("Formatted output exceeds max_bytes")
        if not delta and not preview and not final:
            return
        source = self._tail + delta
        start = 0
        while (start < len(source) or preview) and not self._attaching:
            part = self._part(source, start, final=final)
            if part.end == len(source):
                if preview:
                    # Never commit a page boundary inside a possible table.
                    part = self._part(source + preview, start, final=final)
                await self._show(part.text)
                # Track source characters, excluding synthetic code fences.
                self._visible_chars = part.end - start
                break
            await self._show(part.text)
            # This message is now immutable. Only advance by original text,
            # excluding any markers added to balance code fences.
            start, self._fence = part.end, part.fence
            self._shown = ""
            self._visible_chars = 0
            if self._posted >= self._max_messages:
                if self._overflow == "error":
                    raise LimitExceeded("Reply exceeds max_messages")
                self._attaching = True
        self._tail = source[start:]
        if self._attaching:
            data = self._tail.encode()
            if len(data) > self._attachment_limit:
                raise LimitExceeded("Continuation exceeds attachment_limit")
            if final:
                await self._deliver(lambda: self._dest.attach(data))
        self._last_update = self._clock()
