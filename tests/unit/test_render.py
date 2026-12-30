"""Regression cases for segmentation and line-oriented formatting."""

import pytest
import regex

from discord_streamkit import LimitExceeded, length, split_text


def test_lengths_and_no_partial_codepoints():
    assert length("a🇯🇵e\u0301\n") == 8
    assert split_text("🐇🐇", limit=2) == ["🐇", "🐇"]
    assert split_text("", limit=1) == []
    with pytest.raises(LimitExceeded):
        split_text("🇯🇵", limit=3)


@pytest.mark.parametrize(
    "line,expected",
    [
        ("aaaaa\n\nbb\nccc", "aaaaa\n\n"),
        ("aaaaa\nbb。cccc", "aaaaa\n"),
        ("aaaaaa。b cccc", "aaaaaa。"),
        ("abcde fghijkl", "abcde "),
        ("a bbbbbbbbbbb", "a bbbbbbbb"),
    ],
)
def test_break_priorities(line, expected):
    parts = split_text(line, limit=10)
    assert parts[0] == expected
    assert "".join(parts) == line


def test_backtick_clusters_with_crlf_and_flag():
    text = "a`\u0301b``\u0301\r\n🇯🇵e\u0301" * 10
    for n in range(4, 12):
        parts = split_text(text, limit=n)
        assert all(0 < length(part) <= n for part in parts)
        assert [
            g for part in parts for g in regex.findall(r"\X", part)
        ] == regex.findall(r"\X", text)


@pytest.mark.parametrize("language", ["py", "c++", "python", "c#", "日本語"])
def test_exact_fence_fit_and_one_character_more(language):
    opener, closer = f"```{language}\n", "\n```"
    body = "x" * (20 - length(opener + closer))
    full = opener + body + closer
    assert split_text(full, limit=20) == [full]
    assert split_text(opener + body + "y" + closer, limit=20) == [
        full,
        opener + "y" + closer,
    ]


def test_unfit_fence_is_an_error():
    with pytest.raises(LimitExceeded, match="code fence"):
        split_text("```python\nx", limit=10)


@pytest.mark.parametrize(
    "line",
    [
        "A|B\n---|---\n",
        "A|B\n---|---\nno rows",
        "A|B\n---|---\n1|2|3",
        "A|B\n---|---|---\n1|2",
        "```md\nA|B\n---|---\n1|2\n```",
    ],
)
def test_incomplete_or_fenced_tables_pass_through(line):
    assert split_text(line, tables=True) == [line]


def test_simple_tables_have_readable_labelled_values():
    source = "設問|答え\n---|:---:\n日付|明日\n時刻|10:00"
    assert split_text(source, tables=True) == [
        "- 設問: 日付 / 答え: 明日\n- 設問: 時刻 / 答え: 10:00"
    ]


def test_table_keeps_empty_first_and_last_cells():
    source = "|A|B|\n|---|---|\n||right|\n|left||"
    assert split_text(source, tables=True) == ["- A:  / B: right\n- A: left / B: "]


@pytest.mark.parametrize(
    "source,limit,expected",
    [
        ("``", 1, ["`", "`"]),
        ("``\u0301", 2, ["`", "`\u0301"]),
        ("```\u0301", 2, ["``", "`\u0301"]),
    ],
)
def test_literal_backticks_fit_one_grapheme_at_a_time(source, limit, expected):
    assert split_text(source, limit=limit) == expected
