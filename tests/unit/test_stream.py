"""Check bounded input, cancellation and publication as deltas arrive."""

import asyncio
from unittest.mock import AsyncMock, Mock

import discord
import pytest

from discord_streamkit import (
    DeliveryUnknown,
    DiscordDestination,
    LimitExceeded,
    RateLimited,
    StreamClosed,
    StreamReply,
    length,
)


class Recorder:
    def __init__(self):
        self.posts = []
        self.files = []

    async def send(self, text):
        self.posts.append(text)
        return len(self.posts) - 1

    async def edit(self, handle, text):
        self.posts[handle] = text

    async def attach(self, data):
        self.files.append(data)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"limit": 0},
        {"limit": 2001},
        {"update_interval": float("nan")},
        {"max_retry_after": float("inf")},
        {"max_retries": -1},
        {"max_messages": 0},
        {"overflow": "drop"},
        {"max_bytes": 0},
        {"attachment_limit": 0},
    ],
)
def test_invalid_limits(kwargs):
    with pytest.raises(ValueError):
        StreamReply(Recorder(), **kwargs)


@pytest.mark.parametrize("language", ["", "py", "python"])
@pytest.mark.parametrize("size", [1, 2, 4, 5, 6, 7, 10, 13, 15])
async def test_split_ticks_and_language_at_every_update(language, size):
    opener, closer = f"```{language}\n", "\n```"
    raw = opener + "x" * size + closer
    dest = Recorder()
    async with StreamReply(dest, update_interval=0, limit=20) as reply:
        for char in raw:
            await reply.write(char)
            assert all(length(text) <= 20 for text in dest.posts)
    assert all(text.startswith(opener) and text.endswith(closer) for text in dest.posts)
    payloads = [text[len(opener) : -len(closer)] for text in dest.posts]
    assert all(payloads)
    assert "".join(payloads) == "x" * size


async def test_concurrent_writes_preserve_lock_order():
    dest = Recorder()
    async with StreamReply(dest) as reply:
        await asyncio.gather(*(reply.write(str(i)) for i in range(20)))
    assert "".join(dest.posts) == "".join(str(i) for i in range(20))


async def test_table_preview_and_finished_row():
    dest = Recorder()
    async with StreamReply(dest, tables=True, update_interval=0) as reply:
        await reply.write("A|B")
        assert dest.posts == ["A|B"]
        await reply.write("\n---|---\n1|")
        await reply.write("2\n")
        assert dest.posts == ["- A: 1 / B: 2\n"]
    assert dest.posts == ["- A: 1 / B: 2\n"]


async def test_input_and_expanded_size_caps():
    dest = Recorder()
    reply = StreamReply(dest, max_bytes=4)
    await reply.write("🍎")
    with pytest.raises(LimitExceeded, match="Input"):
        await reply.write("x")
    assert reply.closed
    text = ("A" * 100 + "|B\n---|---\n") + "1|2\n" * 40
    reply = StreamReply(dest, tables=True, max_bytes=len(text))
    with pytest.raises(LimitExceeded, match="Formatted"):
        await reply.write(text)
    assert reply.closed and dest.posts == ["🍎"]


async def test_post_cap_and_file_cap_do_not_send_extra_posts():
    dest = Recorder()
    reply = StreamReply(dest, limit=5, max_messages=1)
    with pytest.raises(LimitExceeded, match="max_messages"):
        await reply.write("1234567")
    await reply.finish()
    assert dest.posts == ["12345"]
    reply = StreamReply(
        dest, limit=5, max_messages=1, overflow="attach", attachment_limit=3
    )
    await reply.write("abcde1")
    await reply.write("🍎")
    with pytest.raises(LimitExceeded, match="attachment_limit"):
        await reply.finish()
    assert reply.closed and not dest.files


async def test_retry_with_safe_rejection_then_success():
    dest, sleep = Recorder(), AsyncMock()
    dest.send = AsyncMock(side_effect=[RateLimited(0.5), 0])
    async with StreamReply(dest, sleep=sleep) as reply:
        await reply.write("once")
    sleep.assert_awaited_once_with(0.5)
    assert dest.send.await_count == 2


async def test_task_cancelled_while_sending():
    dest, started = Recorder(), asyncio.Event()

    async def slow_send(text):
        started.set()
        await asyncio.Event().wait()

    dest.send = AsyncMock(side_effect=slow_send)
    reply = StreamReply(dest)
    async with asyncio.timeout(2):
        task = asyncio.create_task(reply.write("first"))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await reply.finish()
        with pytest.raises(StreamClosed):
            await reply.write("late")
    dest.send.assert_awaited_once()


async def test_failed_file_upload_is_never_duplicated():
    dest = Recorder()
    dest.attach = AsyncMock(side_effect=TimeoutError)
    reply = StreamReply(dest, max_messages=1, limit=3, overflow="attach")
    await reply.write("abcdef")
    with pytest.raises(DeliveryUnknown):
        await reply.finish()
    await reply.finish()
    dest.attach.assert_awaited_once_with(b"def")


async def test_view_only_on_first_and_whitespace_placeholder_within_limit():
    source = Mock(spec=discord.Message)
    source.reply.return_value = Mock(spec=discord.Message)
    source.channel.send = AsyncMock(return_value=Mock(spec=discord.Message))
    view = discord.ui.View(timeout=30)
    async with StreamReply(DiscordDestination(source, view=view), limit=10) as reply:
        await reply.write(" " * 10)
    view.stop()
    assert source.reply.await_args.kwargs["view"] is view
    source.channel.send.assert_awaited_once()
    assert "view" not in source.channel.send.await_args.kwargs
    texts = [source.reply.await_args.args[0], source.channel.send.await_args.args[0]]
    assert all(text.strip() and length(text) <= 10 for text in texts)
    assert "".join(text.removeprefix("\u200b") for text in texts) == " " * 10
