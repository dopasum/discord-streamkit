# Changelog

## 0.1.2 — 2026-12-30

- Keep visible prose in place when a streaming reply crosses the message limit.

## 0.1.1 — 2026-12-30

- Stop follow-up sends when cancellation interrupts a pending finish.
- Move opening fences with their first code character at a message boundary.
- Allow literal backtick runs to wrap at grapheme boundaries under tiny limits.

## 0.1.0 — 2026-12-30

- Add asynchronous, serialized streaming replies for discord.py.
- Respect grapheme boundaries and code fences, optionally convert simple tables.
- Suppress mentions, cap message and attachment sizes and distinguish delivery failures.
- Include fictional offline demos and a requester-only stop button example.
