"""Requester-only stop button for an existing bot. Running this file uses mocks."""

import asyncio
from collections.abc import AsyncIterable, AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import discord

from discord_streamkit import DiscordDestination, StreamReply


class StopView(discord.ui.View):
    def __init__(self, owner_id: int) -> None:
        super().__init__(timeout=180)
        self.owner_id = owner_id
        self.producer: asyncio.Task[None] | None = None
        self.requested = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message(
            "Only the requester can stop this reply.",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        return False

    @discord.ui.button(label="Stop", style=discord.ButtonStyle.danger)
    async def stop_reply(
        self, interaction: discord.Interaction, button: discord.ui.Button["StopView"]
    ) -> None:
        # discord.py runs interaction_check before dispatching this callback.
        if self.producer and not self.producer.done():
            self.requested = True
            self.producer.cancel()
        self.stop()
        await interaction.response.defer()


class WithButton(DiscordDestination):
    first: discord.Message | None = None

    async def send(self, text: str) -> discord.Message:
        sent = await super().send(text)
        if self.first is None:
            self.first = sent
        return sent


async def respond(message: discord.Message, deltas: AsyncIterable[str]) -> None:
    """Call from a bot handler with a cancellable text generator."""
    view = StopView(message.author.id)
    target = WithButton(message, view=view)

    async def generate() -> None:
        async with StreamReply(target) as reply:
            async for delta in deltas:
                await reply.write(delta)

    view.producer = asyncio.create_task(generate())
    try:
        await view.producer
    except asyncio.CancelledError:
        current = asyncio.current_task()
        if not view.requested or (current and current.cancelling()):
            raise
    finally:
        view.stop()
        if target.first is not None:
            try:
                await target.first.edit(
                    view=None, allowed_mentions=discord.AllowedMentions.none()
                )
            except discord.HTTPException:
                # A deleted post or lost permission must not trigger a replacement.
                pass


async def check_offline() -> None:
    message = MagicMock(spec=discord.Message)
    message.author.id = 101
    message.reply = AsyncMock(return_value=MagicMock(spec=discord.Message))
    waiting = asyncio.Event()

    async def deltas() -> AsyncIterator[str]:
        yield "Started"
        waiting.set()
        await asyncio.Event().wait()
        yield "Unexpected"

    async with asyncio.timeout(3):
        task = asyncio.create_task(respond(message, deltas()))
        await waiting.wait()
        view = message.reply.await_args.kwargs["view"]
        for user_id in (202, 101):
            interaction = MagicMock()
            interaction.user.id = user_id
            interaction.response = AsyncMock()
            if await view.interaction_check(interaction):
                await view.stop_reply.callback(interaction)
            else:
                interaction.response.send_message.assert_awaited_once()
                assert not view.requested
        await task
        assert view.requested and view.producer.cancelled()
        message.reply.assert_awaited_once()
        message.reply.return_value.edit.assert_awaited_once()
        print("Denied visitor, stopped owner stream, removed button.")


if __name__ == "__main__":
    asyncio.run(check_offline())
