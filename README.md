# Discord StreamKit

[日本語](https://github.com/dopasum/discord-streamkit/blob/main/README.ja.md) · Python 3.11+ · MIT

Turn a stream of text deltas into a reply in an existing discord.py bot. Show the first
text immediately, edit just the last post and split long responses at readable boundaries.
No AI SDK or provider key is required.

## Installation

```sh
python -m pip install discord-streamkit
```

The development version is available from [GitHub](https://github.com/dopasum/discord-streamkit).

```sh
python -m pip install https://github.com/dopasum/discord-streamkit/archive/refs/heads/main.zip
```

## Usage

Use this function inside a message handler. Pass the incoming `discord.Message` and
your provider's async iterable of **new text only**.

```python
from discord_streamkit import StreamReply


async def answer(message, deltas):
    async with StreamReply(message, update_interval=1.0) as reply:
        async for delta in deltas:
            await reply.write(delta)
```

For “Hello”, feed “Hel” then “lo”. Feeding “Hel” then “Hello” yields “HelHello”.
Use one stream per request, validate the requester and ignore the bot's own messages.

Run the `python examples/...` commands below from the project root of the extracted [source ZIP](https://github.com/dopasum/discord-streamkit/archive/refs/heads/main.zip).

## Lifecycle

- The first nonempty write triggers a send. Later writes coalesce until a write arrives
  after the interval. No timer or background delivery task runs. Call `await reply.flush()`
  to display queued text during a pause. Unchanged content is never edited.
- `await reply.finish()` publishes the remainder and closes the stream. The context manager
  does this on success. `await reply.cancel()` stops future requests and drops pending text.
  Producer exceptions and task cancellation take the cancellation path. Already visible text
  remains and a request in flight can still arrive. Repeated terminal calls do nothing.
- Writes and delivery are serialized per instance. A write after closure raises `StreamClosed`.
  Use `reply.closed` to check state. Cancelling the stream does not itself interrupt an idle
  generator. [The stop button](https://github.com/dopasum/discord-streamkit/blob/main/examples/stop_button.py) checks the requester's ID and cancels
  the producer task. Run `python examples/stop_button.py` to test it offline. The view times
  out after 180 seconds. This project targets ordinary messages and classic views. Components
  V2 is outside the supported surface.

## Rendering

[Discord documents a 2,000-character content limit](https://docs.discord.com/developers/resources/message).
`length(text)` conservatively counts UTF-16 code units. `limit` defaults to 2,000 and may
be reduced. `split_text(text, limit=2000, tables=False)` previews complete text locally.
The splitter keeps extended grapheme clusters together and looks for paragraphs, line breaks,
punctuation and spaces in the latter half of a post. Long URLs may wrap across messages.
One grapheme that cannot fit raises `LimitExceeded`.

While streaming, `StreamReply` prefers breaks at or after the end of the text already
shown. A new paragraph break never pulls earlier prose into the next post. This means
the split can differ from `split_text()` on the full input. A character or code fence
completed by a later delta may still need to move as a unit. Table previews can change
when a row is complete.

Triple-backtick code blocks are closed and reopened with a language label where possible.
Both inserted markers count toward the limit. Use a simple label of up to 32 word characters
or `. + # -` followed by a newline. An unfinished block receives a closing marker. Nested
fences, arbitrary Markdown extensions and clickable links across splits are unsupported.
Whitespace-only Discord posts receive a leading U+200B within the limit. Custom destinations
see the original whitespace. Discord may further normalize displayed text.

Set `tables=True` to convert simple pipe tables outside code blocks to labelled bullets
such as `- 場所: 港 / 人数: 3`. Use at least two columns, a header of at most 512 characters
including the newline and at least three hyphens per divider cell. Pending lines may be
previewed before conversion. Escaped pipes and multiline cells are unsupported.

## Limits and delivery

| Setting | Default | Behavior |
|---|---:|---|
| `max_messages` | 10 | Maximum text posts per reply |
| `max_bytes` | 1,000,000 | UTF-8 input and table-expanded text each have this cap |
| `overflow` | `"error"` | Raise `LimitExceeded` or choose `"attach"` for one additional file |
| `attachment_limit` | 8,000,000 | Byte cap on the UTF-8 continuation, also subject to guild limits |

With `overflow="attach"` only the remaining text is attached on finish. Ensure the bot can
attach files. Oversize content or a missing permission closes the stream and leaves any
earlier posts intact. Input limits bound buffered text, with additional Python object and
rendering overhead. The attachment option does not bypass `max_bytes`.

`DiscordDestination` disables mentions on every send, edit and attachment via
[discord.py's AllowedMentions](https://discordpy.readthedocs.io/en/stable/api.html#discord.AllowedMentions).
The first reply disables author mentions. New posts are silent. The adapter delegates rate
limits to discord.py and never adds a second retry loop. A propagated 429 raises `RateLimited`.
403 raises `PermissionDenied`, 404 raises `MessageDeleted`. A timeout, disconnect or uncertain
server failure raises `DeliveryUnknown`. Inspect the destination before resuming. StreamKit
never blindly retries an ambiguous new post. Lower-layer retries, late acknowledgements and
independent producers can still cause duplicates. These failures derive from `StreamError`.

For offline tests or a custom transport implement `Destination` with async `send(text) -> handle`,
`edit(handle, text) -> None` and `attach(data: bytes) -> None`. Supply a monotonic `clock` and
async `sleep` if needed. Custom transports own notification safety. Only an explicit
`RateLimited(retry_after)` confirming rejection is retryable, once by default, with a maximum
wait of five seconds per retry (`max_retries` and `max_retry_after`). Missing or excessive
delays fail immediately. See [Discord rate limits](https://docs.discord.com/developers/topics/rate-limits).

## Inspect the offline history

Run `python examples/offline.py` for every send, edit and final text. These DOPA TOWN
scenarios are fictional. The demo checks final text equality and every intermediate length
using a virtual clock and a recording destination.

| Scenario | Sends | Edits | Peak UTF-16 units |
|---|---:|---:|---:|
| Update notes | 2 | 7 | 1,981 |
| Operator FAQ | 2 | 9 | 1,974 |
| Game log summary | 3 | 15 | 1,998 |

[Development and checks](https://github.com/dopasum/discord-streamkit/blob/main/CONTRIBUTING.md) · [Offline recorder](https://github.com/dopasum/discord-streamkit/blob/main/examples/quickstart.py)
