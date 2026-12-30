"""Drive discord.py's actual HTTP transport against a loopback-only endpoint."""

import asyncio
import json

import discord
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from discord_streamkit import StreamClosed, StreamReply


@pytest.fixture
async def local_discord(monkeypatch):
    bot = {"id": "1", "username": "bot", "avatar": None, "discriminator": "0"}
    user = {**bot, "id": "2", "username": "requester"}
    app_info = {
        "id": "1",
        "name": "offline",
        "description": "",
        "icon": None,
        "bot_public": False,
        "bot_require_code_grant": False,
        "owner": user,
        "verify_key": "",
    }
    history = []
    received = asyncio.Event()
    resume = asyncio.Event()
    resume.set()

    def response(data):
        # discord.py expects the exact MIME type, without a charset suffix.
        return web.Response(
            body=json.dumps(data).encode(), content_type="application/json"
        )

    async def handle(request):
        if request.path == "/users/@me":
            return response(bot)
        if request.path == "/oauth2/applications/@me":
            return response(app_info)
        if request.method == "GET" and request.path == "/channels/3/messages/4":
            return response(
                {
                    "id": "4",
                    "type": 0,
                    "content": "question",
                    "author": user,
                }
            )
        if request.method not in {"POST", "PATCH"}:
            raise web.HTTPNotFound()
        file = None
        if request.content_type == "multipart/form-data":
            fields = await request.post()
            data = json.loads(fields["payload_json"])
            file = fields["files[0]"].file.read()
        else:
            data = await request.json()
        history.append((request.method, request.path, data, file))
        received.set()
        await resume.wait()
        message_id = (
            request.path.rsplit("/", 1)[1]
            if request.method == "PATCH"
            else str(100 + len(history))
        )
        return response(
            {
                "id": message_id,
                "type": 0,
                "content": data.get("content", ""),
                "author": bot,
            }
        )

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", handle)
    async with TestServer(app, host="127.0.0.1") as server:
        monkeypatch.setattr(
            discord.http.Route, "BASE", str(server.make_url("/")).rstrip("/")
        )
        async with discord.Client(
            intents=discord.Intents.none(),
            allowed_mentions=discord.AllowedMentions.all(),
        ) as client:
            await client.login("local-only")
            message = await client.get_partial_messageable(3).fetch_message(4)
            try:
                yield message, history, received, resume
            finally:
                resume.set()


async def test_http_serialization_of_reply_edit_continuation_and_file(local_discord):
    message, history, _, _ = local_discord
    prefix = "@everyone @here <@123> <@&456> "
    body = prefix + "日" * 4100
    async with StreamReply(
        message, max_messages=2, overflow="attach", clock=lambda: 0
    ) as reply:
        await reply.write(prefix)
        await reply.write(body[len(prefix) :])
    assert [(method, path) for method, path, _, _ in history] == [
        ("POST", "/channels/3/messages"),
        ("PATCH", "/channels/3/messages/101"),
        ("POST", "/channels/3/messages"),
        ("POST", "/channels/3/messages"),
    ]
    assert str(history[0][2]["message_reference"]["message_id"]) == "4"
    for method, _, data, _ in history:
        mentions = data["allowed_mentions"]
        assert mentions["parse"] == []
        assert not any(mentions.get(key) for key in ("replied_user", "users", "roles"))
        if method == "POST":
            assert (
                data["flags"] & discord.MessageFlags(suppress_notifications=True).value
            )
    assert history[0][2]["content"] == prefix
    assert history[1][2]["content"] == body[:2000]
    assert history[2][2]["content"] == body[2000:4000]
    assert history[3][3] == body[4000:].encode()
    print("HTTP: reply, edit, continuation, UTF-8 attachment; mentions disabled")


async def test_http_stop_during_first_request(local_discord):
    message, history, received, resume = local_discord
    resume.clear()
    reply = StreamReply(message)
    async with asyncio.timeout(5):
        writing = asyncio.create_task(reply.write("x" * 5000))
        await received.wait()
        await reply.cancel()
        resume.set()
        with pytest.raises(StreamClosed):
            await writing
        await reply.finish()
    assert [method for method, *_ in history] == ["POST"]
    print("HTTP: stopped after the in-flight POST, no continuation")


async def test_split_keeps_the_visible_paragraph_in_the_first_post(local_discord):
    message, history, _, _ = local_discord
    # The live stream showed 1,968 units before crossing the Discord limit.
    visible = "庭" * 1586 + "\n\n" + "花" * 380
    delta = "つづき。" + "次" * 78
    async with StreamReply(message, clock=lambda: 0) as reply:
        await reply.write(visible)
        await reply.write(delta)
    assert [(method, data["content"]) for method, _, data, _ in history] == [
        ("POST", visible),
        ("PATCH", visible + "つづき。"),
        ("POST", "次" * 78),
    ]
