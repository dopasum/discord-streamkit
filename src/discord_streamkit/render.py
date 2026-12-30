"""Render one mutable tail at a time, keeping inserted fences out of the source."""

from __future__ import annotations

import re
from dataclasses import dataclass

import regex

from .errors import LimitExceeded

# The last backtick in a run can itself carry combining characters.
_UNITS = regex.compile(r"`{1,2}(?=`)\X|\X")
_LANGUAGE = re.compile(r"([\w.+#-]{0,32})(?:\r?\n|\Z)")
_CLOSE = "\n```"
_DIVIDER = re.compile(r":?-{3,}:?")


def length(text: str) -> int:
    """Measure UTF-16 code units without a byte order mark."""
    return len(text.encode("utf-16-le")) // 2


def _cells(line: str) -> list[str]:
    return [
        cell.strip()
        for cell in line.strip().removeprefix("|").removesuffix("|").split("|")
    ]


class TableFormatter:
    """Convert simple pipe tables outside fences, with one line of lookahead."""

    def __init__(self) -> None:
        self.partial = ""
        self.header = ""
        self.divider = ""
        self.columns: list[str] = []
        self.in_code = False

    @property
    def preview(self) -> str:
        """Uncommitted source that may still become a table on the next write."""
        return self.header + self.divider + self.partial

    def feed(self, delta: str, *, final: bool, budget: int | None = None) -> str:
        """Return only lines whose table interpretation can no longer change."""
        lines = (self.partial + delta).split("\n")
        self.partial = lines.pop()
        output: list[str] = []
        for line in lines:
            rendered = self._line(line + "\n")
            if budget is not None:
                budget -= len(rendered.encode())
                if budget < 0:
                    raise LimitExceeded("Formatted output exceeds max_bytes")
            output.append(rendered)
        if final:
            output.append(self._line(self.partial))
            output.append(self.header + self.divider)
            self.partial = self.header = self.divider = ""
        return "".join(output)

    def _line(self, line: str) -> str:
        prefix = self.header + self.divider
        self.header = self.divider = ""
        if self.in_code or "```" in line:
            self.columns = []
            if line.count("```") % 2:
                self.in_code = not self.in_code
            return prefix + line
        if "|" not in line:
            self.columns = []
            return prefix + line
        cells = _cells(line)
        if (
            prefix
            and not self.columns
            and all(_DIVIDER.fullmatch(cell) for cell in cells)
        ):
            columns = _cells(prefix)
            # Bound expansion when one short row repeats very long headings.
            if len(columns) == len(cells) and len(cells) >= 2 and len(prefix) <= 512:
                self.columns = columns
                self.header, self.divider = prefix, line
                return ""
        if self.columns and len(self.columns) == len(cells):
            ending = "\n" if line.endswith("\n") else ""
            row = " / ".join(
                f"{key}: {value}"
                for key, value in zip(self.columns, cells, strict=True)
            )
            return f"- {row}{ending}"
        self.columns = []
        self.header = line
        return prefix


@dataclass(frozen=True, slots=True)
class Part:
    text: str
    end: int
    fence: str | None


def _priority(source: str, end: int) -> int:
    if source[end - 1] == "\n":
        return 4 if source.endswith(("\n\n", "\r\n\r\n"), 0, end) else 3
    if source[end - 1] in "。！？、.!?":
        return 2
    return int(source[end - 1].isspace())


def first_part(
    source: str,
    start: int,
    fence: str | None,
    limit: int,
    *,
    provisional: bool = False,
    visible_end: int = 0,
) -> Part:
    """Find a safe source offset and render the page including fence overhead."""
    prefix = fence or ""
    used = length(prefix)
    if len(source) - start <= limit and "```" not in source[start:]:
        display = prefix + source[start:] + (_CLOSE if fence else "")
        if length(display) <= limit:
            return Part(display, len(source), fence)
    pos = start
    best: tuple[int, int, str | None] | None = None
    while pos < len(source):
        match = _UNITS.match(source, pos)
        assert match is not None
        unit = match.group()
        end = match.end()
        # Keep partial delimiters together across updates whenever possible.
        # A literal run may still need to split before its last grapheme.
        if unit.startswith("``") and unit != "```":
            overhead = length(prefix) + (len(_CLOSE) if fence else 0)
            if overhead + length(unit) > limit:
                unit, end = "`", pos + 1
        after = fence
        if (
            provisional
            and fence
            and pos > start
            and len(source) - pos <= 4
            and source[pos:] in ("\r", "\n", "\r\n", "\n`", "\r\n`", "\n``", "\r\n``")
        ):
            # A real closing line may fit exactly. Leave its incomplete
            # suffix in the editable source, rendering the usual placeholder.
            return Part(prefix + source[start:pos] + _CLOSE, len(source), fence)
        if fence and unit in ("\n", "\r\n") and source.startswith("```", end):
            # Count the real closing line as a single token. Reserving a
            # synthetic closing fence as well would split an exact fit.
            closer = _UNITS.match(source, end)
            if closer and closer.group() == "```":
                unit, end = "```", closer.end()
        if unit == "```":
            if fence is None:
                info = _LANGUAGE.match(source, end)
                language = info[1] if info else ""
                if info:
                    end = info.end()
                after = f"```{language}\n"
            else:
                after = None
        used += end - pos if source[pos:end].isascii() else length(source[pos:end])
        if used + (len(_CLOSE) if after else 0) > limit:
            if best is None:
                raise LimitExceeded(
                    "A grapheme or code fence cannot fit. Increase limit."
                )
            _, pos, fence = best
            break
        pos, fence = end, after
        if pos == len(source):
            break
        # Keep an opening fence with its first body grapheme. Splitting
        # immediately after the opener would insert an empty block.
        if unit == "```" and fence is not None:
            continue
        # Prefer useful breaks in the second half. A short first line should
        # not consume a whole post in front of a long word or URL.
        if pos < visible_end:
            # A new combining mark or fence can invalidate the previous end.
            # Keep the latest safe fallback, ignoring earlier paragraph breaks.
            score = -1
        else:
            score = _priority(source, pos) if used * 2 >= limit and unit != "```" else 0
        if best is None or score >= best[0]:
            best = score, pos, fence
    return Part(prefix + source[start:pos] + (_CLOSE if fence else ""), pos, fence)


def validate_limit(limit: int) -> None:
    if not isinstance(limit, int) or not 1 <= limit <= 2000:
        raise ValueError("limit must be an integer between 1 and 2000")


def split_text(text: str, *, limit: int = 2000, tables: bool = False) -> list[str]:
    """Split text at graphemes and balance triple-backtick code fences.

    Set tables=True to render simple pipe tables as labelled bullet points.
    Raises LimitExceeded when a grapheme or its required markers cannot fit.
    """
    validate_limit(limit)
    if tables:
        text = TableFormatter().feed(text, final=True)
    parts = []
    start = 0
    fence = None
    while start < len(text):
        part = first_part(text, start, fence, limit)
        parts.append(part.text)
        start, fence = part.end, part.fence
    return parts
