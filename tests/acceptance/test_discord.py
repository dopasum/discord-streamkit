"""Use discord.py's signatures, errors and mention serialization without a network."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, create_autospec

import discord
import pytest

from discord_streamkit import (
    LimitExceeded,
    MessageDeleted,
    PermissionDenied,
    RateLimited,
    StreamReply,
)


def make_discord():
    source = create_autospec(discord.Message, instance=True)
    source.guild = None
    source.channel = create_autospec(discord.TextChannel, instance=True)
    source.reply.return_value = create_autospec(discord.Message, instance=True)
    source.channel.send.return_value = create_autospec(discord.Message, instance=True)
    return source


async def test_no_ping_for_send_edit_continuation_and_attachment():
    source = make_discord()
    hostile = "@everyone @here <@123456789012345678> <@&123456789012345678>"
    async with StreamReply(
        source, limit=80, max_messages=2, overflow="attach"
    ) as reply:
        await reply.write(hostile)
        await reply.write("!")
        await reply.flush()
        await reply.write(hostile * 3)

    source.reply.assert_awaited_once()
    assert source.reply.await_args.kwargs["mention_author"] is False
    edits = source.reply.return_value.edit.await_args_list
    continued = source.channel.send.await_args_list
    assert edits and len(continued) == 2
    assert isinstance(continued[-1].kwargs["file"], discord.File)
    for call in [source.reply.await_args, *continued]:
        assert call.kwargs["silent"] is True
    for call in [source.reply.await_args, *edits, *continued]:
        mentions = call.kwargs["allowed_mentions"]
        assert mentions.to_dict() == {"parse": []}


def http_error(status):
    response = SimpleNamespace(
        status=status, reason="offline", headers={"Retry-After": "0.25"}
    )
    return discord.HTTPException(response, "offline")


@pytest.mark.parametrize(
    "status, error",
    [(403, PermissionDenied), (404, MessageDeleted), (429, RateLimited)],
)
async def test_discord_http_failures_are_terminal(status, error):
    source = make_discord()
    source.reply.return_value.edit.side_effect = http_error(status)
    sleep = AsyncMock()
    reply = StreamReply(source, sleep=sleep, max_retries=3)
    await reply.write("keep this")
    await reply.write(" extra")
    with pytest.raises(error) as exc:
        await reply.finish()
    if status == 429:
        assert exc.value.retry_after == 0.25
    sleep.assert_not_awaited()
    await reply.finish()
    source.reply.assert_awaited_once()
    source.reply.return_value.edit.assert_awaited_once()
    source.channel.send.assert_not_awaited()


@pytest.mark.parametrize("too_large", [True, False])
async def test_file_permissions_and_guild_limits(too_large):
    source = make_discord()
    if too_large:
        source.guild = SimpleNamespace(filesize_limit=2)
    else:
        source.channel.send.side_effect = http_error(403)
    with pytest.raises(LimitExceeded if too_large else PermissionDenied):
        async with StreamReply(
            source, max_messages=1, overflow="attach", limit=20
        ) as reply:
            await reply.write("x" * 20 + "🍎")
    assert source.channel.send.await_count == (0 if too_large else 1)
