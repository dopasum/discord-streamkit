"""Run a small stream without Discord credentials or an AI SDK."""

import asyncio
from collections.abc import AsyncIterator

from discord_streamkit import StreamReply


class Recorder:
    """Record a separate history and a final view for each response."""

    def __init__(self) -> None:
        self.posts: dict[object, str] = {}
        self.history: list[tuple[str, object, str]] = []
        self.files: list[bytes] = []

    async def send(self, text: str) -> object:
        handle = len(self.posts) + 1
        self.posts[handle] = text
        self.history.append(("send", handle, text))
        return handle

    async def edit(self, handle: object, text: str) -> None:
        assert handle == len(self.posts) and text != self.posts[handle]
        self.posts[handle] = text
        self.history.append(("edit", handle, text))

    async def attach(self, data: bytes) -> None:
        self.files.append(data)


async def generate_text() -> AsyncIterator[str]:
    for delta in ["Hello", ", ", "world!"]:
        yield delta


async def main() -> None:
    message = Recorder()
    async with StreamReply(message, update_interval=1.0, clock=lambda: 0.0) as reply:
        async for delta in generate_text():
            await reply.write(delta)
    assert message.posts == {1: "Hello, world!"}
    print(message.history)


if __name__ == "__main__":
    asyncio.run(main())
