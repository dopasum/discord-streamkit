"""Deterministic fictional DOPA TOWN examples with no external services."""

import asyncio
from argparse import ArgumentParser

from quickstart import Recorder

from discord_streamkit import StreamReply, length


def scenarios() -> dict[str, str]:
    return {
        "更新履歴": "DOPA TOWN｜架空の更新履歴 🌷\n\n"
        + "".join(
            f"第{i}週　広場の花壇に新しい色を追加しました。\n"
            "雨の日は噴水のそばで虹を探してみてください。\n\n"
            for i in range(1, 51)
        ),
        "運営FAQ": "DOPA TOWN｜架空の運営FAQ\n\n"
        + "".join(
            f"Q{i}. 展示室{i}の作品を入れ替えるには？\n"
            "受付で整理券を取り、自分の作品を選んでください。"
            "共同制作の場合は全員の確認が必要です。\n\n"
            for i in range(1, 46)
        ),
        "ログ要約": "DOPA TOWN｜架空のゲームログ要約\n\n"
        + "".join(
            f"区画 {i:03} ｜ 自動保存 {8 + i % 3} 回、再接続 {i % 2} 回。"
            "データの欠落はありません。\n"
            for i in range(1, 121)
        ),
    }


async def run(name: str, source: str, summary: bool) -> None:
    target = Recorder()
    now = 0.0
    async with StreamReply(target, clock=lambda: now, update_interval=1.0) as reply:
        for i in range(0, len(source), 43):
            await reply.write(source[i : i + 43])
            now += 0.125
    assert "".join(target.posts.values()) == source
    peak = max(length(text) for _, _, text in target.history)
    assert peak <= 2000 and not target.files
    sends = len(target.posts)
    print(f"{name} sends={sends} edits={len(target.history) - sends} max_utf16={peak}")
    if not summary:
        for event, handle, text in target.history:
            print(f"  {event} #{handle} length={length(text)}")
        for handle, text in target.posts.items():
            print(f"--- final #{handle} ---\n{text}")


async def main(summary: bool) -> None:
    for name, source in scenarios().items():
        await run(name, source, summary)


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument(
        "--summary", action="store_true", help="Hide history and final text"
    )
    asyncio.run(main(cli.parse_args().summary))
