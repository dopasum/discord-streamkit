"""End-to-end checks of the public reply protocol with a virtual destination."""

import asyncio
import random

import pytest
import regex

from discord_streamkit import (
    DeliveryUnknown,
    LimitExceeded,
    RateLimited,
    StreamClosed,
    StreamReply,
    split_text,
)


class Screen:
    def __init__(self, limit=2000):
        self.limit = limit
        self.history = []
        self.messages = []
        self.files = []
        self.time = 0.0
        self.waits = []

    def clock(self):
        return self.time

    async def sleep(self, seconds):
        self.waits.append(seconds)
        self.time += seconds

    def record(self, action, text):
        assert 0 < len(text.encode("utf-16-le")) // 2 <= self.limit
        self.history.append((action, text))

    async def send(self, text):
        self.record("send", text)
        self.messages.append(text)
        return len(self.messages) - 1

    async def edit(self, handle, text):
        assert handle == len(self.messages) - 1, "editing a finalized message"
        assert text != self.messages[handle], "unchanged edit"
        self.record("edit", text)
        self.messages[handle] = text

    async def attach(self, data):
        assert data and not self.files
        self.files.append(data)

    def open(self, **options):
        return StreamReply(
            self, limit=self.limit, clock=self.clock, sleep=self.sleep, **options
        )


def deltas(text, mode):
    if mode == "whole":
        yield text
    elif mode == "characters":
        yield from text
    else:
        rng = random.Random(129)
        start = 0
        while start < len(text):
            end = start + rng.randint(1, 53)
            yield text[start:end]
            start = end


@pytest.mark.parametrize("mode", ["whole", "characters", "random"])
@pytest.mark.parametrize("size", [0, 1, 1999, 2000, 2001, 10555])
async def test_plain_text_and_no_duplicate_finalization(mode, size):
    text = ("0123456789abcdef" * 660)[:size]
    screen = Screen()
    async with screen.open() as reply:
        for delta in deltas(text, mode):
            await reply.write(delta)
    assert "".join(screen.messages) == text
    assert len(screen.messages) == (size + 1999) // 2000
    before = screen.history.copy()
    await reply.finish()
    await reply.cancel()
    assert screen.history == before
    assert reply.closed


@pytest.mark.parametrize("mode", ["whole", "characters", "random"])
@pytest.mark.parametrize(
    "text",
    [
        "🇯🇵🇺🇸👩‍👩‍👦‍👦e\u0301日本語👍🏻。hello!\n" * 25,
        "https://example.invalid/" + "a" * 500,
        "xyz." * 30 + "\r\n\r\n更新情報" * 15,
    ],
)
async def test_grapheme_boundaries(mode, text):
    screen = Screen(39)
    async with screen.open(max_messages=100) as reply:
        for delta in deltas(text, mode):
            await reply.write(delta)
    assert "".join(screen.messages) == text
    expected = regex.findall(r"\X", text)
    actual = [g for part in screen.messages for g in regex.findall(r"\X", part)]
    assert actual == expected


def test_one_grapheme_too_large():
    with pytest.raises(LimitExceeded):
        split_text("a" + "\u0301" * 2000)


@pytest.mark.parametrize("mode", ["whole", "characters", "random"])
@pytest.mark.parametrize("closed", [True, False])
async def test_fragmented_code_and_inserted_markers(mode, closed):
    opener = "```python\n"
    closer = "\n```"
    code = 'print("こんにちは🍎")\n' * 20 + "# " + "a" * 121
    text = opener + code + (closer if closed else "")
    screen = Screen(50)
    async with screen.open(max_messages=100) as reply:
        for delta in deltas(text, mode):
            await reply.write(delta)
            if mode == "characters" and delta == "`":
                await reply.flush()
    parts = screen.messages
    assert len(parts) > 1
    assert all(p.startswith(opener) and p.endswith(closer) for p in parts)
    assert "".join(p[len(opener) : -len(closer)] for p in parts) == code
    assert all(body.count("```") % 2 == 0 for _, body in screen.history)


@pytest.mark.parametrize("mode", ["whole", "characters", "random"])
async def test_table_is_converted_only_outside_code(mode):
    table = "| 場所 | 人数 |\n| :--- | ---: |\n| 村 | 2 |\n| 港 | 3 |\n"
    code = "```md\n" + table + "```"
    text = table + "\n" + code
    expected = "- 場所: 村 / 人数: 2\n- 場所: 港 / 人数: 3\n\n" + code
    screen = Screen()
    async with screen.open(tables=True) as reply:
        for delta in deltas(text, mode):
            await reply.write(delta)
    assert screen.messages == [expected]


async def test_clock_and_independent_concurrent_sessions():
    async def drive(screen, prefix):
        async with screen.open(update_interval=1.0) as reply:
            await reply.write(prefix)
            assert screen.messages == [prefix]
            for _ in range(20):
                await reply.write(".")
            assert screen.messages == [prefix]
            screen.time = 1.5
            await reply.write("!")
            assert screen.messages == [prefix + "." * 20 + "!"]
            await asyncio.sleep(0)
            await reply.write("?")
        assert screen.messages == [prefix + "." * 20 + "!?"]
        assert [kind for kind, _ in screen.history] == ["send", "edit", "edit"]

    await asyncio.gather(drive(Screen(), "A"), drive(Screen(), "B"))


async def test_finish_racing_inflight_edit():
    started, release = asyncio.Event(), asyncio.Event()

    class Paused(Screen):
        async def edit(self, handle, text):
            started.set()
            await release.wait()
            await super().edit(handle, text)

    screen = Paused()
    reply = screen.open()
    await reply.write("a")
    await reply.write("b")
    async with asyncio.timeout(3):
        flushing = asyncio.create_task(reply.flush())
        await started.wait()
        finishing = asyncio.create_task(reply.finish())
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(flushing, finishing, reply.finish())
    assert screen.history == [("send", "a"), ("edit", "ab")]
    with pytest.raises(StreamClosed):
        await reply.write("forbidden")


@pytest.mark.parametrize("error", [asyncio.CancelledError, LookupError])
async def test_producer_interrupted(error):
    screen = Screen()
    existing = asyncio.all_tasks()
    with pytest.raises(error):
        async with screen.open() as reply:
            await reply.write("first")
            await reply.write("pending")
            raise error
    await asyncio.sleep(0)
    assert reply.closed and screen.messages == ["first"]
    assert not asyncio.all_tasks() - existing


@pytest.mark.parametrize("exc", [TimeoutError, ConnectionResetError])
async def test_post_accepted_but_acknowledgement_lost(exc):
    class Lost(Screen):
        async def send(self, text):
            await super().send(text)
            raise exc

    screen = Lost()
    reply = screen.open()
    with pytest.raises(DeliveryUnknown):
        await reply.write("once")
    assert reply.closed
    await reply.finish()
    assert screen.history == [("send", "once")]


@pytest.mark.parametrize("delay, attempts, waits", [(0.75, 2, [0.75]), (15, 1, [])])
async def test_definitive_rejection_retry_is_bounded(delay, attempts, waits):
    class Busy(Screen):
        calls = 0

        async def send(self, text):
            self.calls += 1
            if self.calls > 2:
                pytest.fail("retry loop")
            raise RateLimited(delay)

    screen = Busy()
    with pytest.raises(RateLimited):
        async with screen.open(max_retries=1, max_retry_after=1) as reply:
            await reply.write("retry")
    assert screen.calls == attempts and screen.waits == waits


async def test_attachment_is_exact_remaining_text():
    text = "abcdef日本語" * 27
    screen = Screen(25)
    async with screen.open(overflow="attach", max_messages=2) as reply:
        for delta in deltas(text, "random"):
            await reply.write(delta)
    assert len(screen.messages) == 2
    assert "".join(screen.messages) + screen.files[0].decode() == text


def test_backtick_with_combining_accent_is_indivisible():
    assert split_text("x" * 9 + "`\u0301y", limit=10) == ["x" * 9, "`\u0301y"]


async def test_cancel_during_inflight_post_blocks_remaining_posts():
    started, release = asyncio.Event(), asyncio.Event()

    class Paused(Screen):
        async def send(self, text):
            started.set()
            await release.wait()
            return await super().send(text)

    screen = Paused(10)
    reply = screen.open()
    async with asyncio.timeout(3):
        posting = asyncio.create_task(reply.write("x" * 40))
        await started.wait()
        await reply.cancel()
        release.set()
        with pytest.raises(StreamClosed):
            await posting
    assert screen.messages == ["x" * 10]
    assert reply.closed


async def test_write_queued_behind_finish_cannot_reopen_stream():
    started, release = asyncio.Event(), asyncio.Event()

    class Paused(Screen):
        async def edit(self, handle, text):
            started.set()
            await release.wait()
            await super().edit(handle, text)

    screen = Paused()
    reply = screen.open()
    await reply.write("original")
    await reply.write(" final")
    async with asyncio.timeout(3):
        finishing = asyncio.create_task(reply.finish())
        await started.wait()
        late = asyncio.create_task(reply.write(" late"))
        await asyncio.sleep(0)
        release.set()
        await finishing
        with pytest.raises(StreamClosed):
            await late
    assert screen.messages == ["original final"]


async def test_single_retry_only_when_rejected_before_posting():
    class Slow(Screen):
        calls = 0

        async def send(self, text):
            self.calls += 1
            if self.calls == 1:
                raise RateLimited(0.4)
            return await super().send(text)

    screen = Slow()
    async with screen.open() as reply:
        await reply.write("start")
        await reply.write(" end")
    assert screen.waits == [0.4]
    assert screen.history == [("send", "start"), ("edit", "start end")]


@pytest.mark.parametrize(
    "options, text",
    [
        ({"max_bytes": 5}, "日本"),
        ({"max_messages": 1}, "a" * 21),
        (
            {"max_messages": 1, "overflow": "attach", "attachment_limit": 3},
            "a" * 20 + "🍎",
        ),
    ],
)
async def test_local_limits_prevent_excess_posts_and_files(options, text):
    screen = Screen(20)
    reply = screen.open(**options)
    with pytest.raises(LimitExceeded):
        async with reply:
            await reply.write(text)
    assert reply.closed
    assert len(screen.messages) <= 1 and not screen.files


async def test_exact_fit_closing_fence_arrives_one_character_at_a_time():
    text = "```py\n0123456789\n```"
    screen = Screen(len(text))
    async with screen.open(update_interval=0, max_messages=1) as reply:
        for ch in text:
            await reply.write(ch)
    assert screen.messages == [text]


@pytest.mark.parametrize("mode", ["whole", "characters"])
@pytest.mark.parametrize("limit", [18, 2000])
async def test_move_opener_to_next_post_when_no_body_fits(mode, limit):
    prefix = "a" * (limit - 10)
    code = "```py\nx\n```"
    screen = Screen(limit)
    async with screen.open(update_interval=0, max_messages=2) as reply:
        for delta in deltas(prefix + code, mode):
            await reply.write(delta)
    assert screen.messages == [prefix, code]


async def test_context_cancelled_while_waiting_for_a_writer_stops_followups():
    started, release = asyncio.Event(), asyncio.Event()

    class Paused(Screen):
        async def send(self, text):
            started.set()
            await release.wait()
            return await super().send(text)

    screen = Paused(4)
    reply = screen.open()
    exiting = asyncio.Event()
    writes = []

    async def respond():
        async with reply:
            writes.append(asyncio.create_task(reply.write("abcdefgh")))
            await started.wait()
            exiting.set()

    async with asyncio.timeout(3):
        task = asyncio.create_task(respond())
        await exiting.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release.set()
        with pytest.raises(StreamClosed):
            await writes[0]
    assert reply.closed
    assert screen.messages == ["abcd"]


@pytest.mark.parametrize("tables", [False, True])
async def test_repeated_splits_never_move_already_visible_prose(tables):
    text = "".join(f"第{i}章\n\n" + "庭" * 31 + "。\n" for i in range(30))
    screen = Screen(43)
    async with screen.open(update_interval=0, tables=tables, max_messages=60) as reply:
        for i in range(0, len(text), 5):
            await reply.write(text[i : i + 5])
    assert "".join(screen.messages) == text
    previous = ""
    for action, body in screen.history:
        if action == "edit":
            assert body.startswith(previous)
        previous = body


async def test_existing_fence_padding_is_excluded_from_split_boundary():
    opener, closer = "```py\n", "\n```"
    visible = "abcdefg\n\n" + "x" * 8
    screen = Screen(30)
    async with screen.open(update_interval=0) as reply:
        await reply.write(opener + visible)
        await reply.write("!abcdef" + closer)
    assert screen.messages == [
        opener + visible + "!" + closer,
        opener + "abcdef" + closer,
    ]


async def test_extend_last_grapheme_only_moves_the_incomplete_character():
    prefix = "庭園案内です\n\nabc"
    screen = Screen(12)
    async with screen.open(update_interval=0) as reply:
        await reply.write(prefix + "e")
        await reply.write("\u0301次")
    assert screen.messages == [prefix, "e\u0301次"]


@pytest.mark.parametrize("overflow", ["attach", "error"])
async def test_full_post_is_not_shortened_before_continuation(overflow):
    visible = "庭園案内です\n\n1234"
    screen = Screen(12)
    async with screen.open(
        max_messages=1 if overflow == "attach" else 2, overflow=overflow
    ) as reply:
        await reply.write(visible)
        await reply.write("次の章")
        await reply.flush()
    assert screen.history[0] == ("send", visible)
    if overflow == "attach":
        assert len(screen.history) == 1
        assert screen.files == ["次の章".encode()]
    else:
        assert screen.history[1:] == [("send", "次の章")]
