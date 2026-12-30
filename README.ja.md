# Discord StreamKit

[English](https://github.com/dopasum/discord-streamkit/blob/main/README.md) · Python 3.11 以上 · MIT

既存の discord.py Bot に、生成中のテキストを逐次表示する返信機能を追加します。最初の文章をすぐ投稿し、続きは末尾の投稿だけを編集します。長文は読みやすい位置で分割します。実演にトークンや AI の SDK は不要です。

## インストール

```sh
python -m pip install discord-streamkit
```

開発版は [GitHub](https://github.com/dopasum/discord-streamkit) から直接インストールできます。

```sh
python -m pip install https://github.com/dopasum/discord-streamkit/archive/refs/heads/main.zip
```

## 使い方

既存のメッセージハンドラーから、受信した `discord.Message` と、**追記分だけ**を返す非同期イテラブルを渡します。

```python
from discord_streamkit import StreamReply


async def answer(message, deltas):
    async with StreamReply(message, update_interval=1.0) as reply:
        async for delta in deltas:
            await reply.write(delta)
```

「こんにちは」なら「こん」「にちは」の順に渡します。「こん」「こんにちは」と累積全文を渡すと「こんこんにちは」になります。要求ごとに別のインスタンスを作り、利用者の権限を確認し、Bot 自身の投稿は除外してください。

以下の `python examples/...` コマンドは、[ソース ZIP](https://github.com/dopasum/discord-streamkit/archive/refs/heads/main.zip) を展開したプロジェクトのルートで実行します。

## 更新と停止

- 最初の空でない入力をすぐに送信します。以降は更新間隔を過ぎて次の入力が来たときにまとめて反映します。タイマーや常駐タスクはありません。生成が止まっている間に表示したい場合は `await reply.flush()` を呼びます。同じ内容での再編集はしません。
- `await reply.finish()` は残りを送って終了します。正常なコンテキスト終了時は自動で呼ばれます。`await reply.cancel()` は未反映分を破棄し、今後の送信を止めます。生成元の例外やタスクのキャンセルでも同じ動作です。送信済みの投稿は残り、進行中の通信は届く可能性があります。終了処理を繰り返しても再送しません。
- 書き込みと送信はインスタンス内で直列化され、終了後の書き込みは `StreamClosed` になります。状態は `reply.closed` で確認できます。生成元の待機も止めたい場合は [停止ボタン例](https://github.com/dopasum/discord-streamkit/blob/main/examples/stop_button.py) のように要求者 ID を確認して生成タスクをキャンセルします。`python examples/stop_button.py` で第三者の拒否と本人の停止をオフライン検証できます。ボタンの受付は180秒間です。通常メッセージと従来の View が対象で、Components V2 は未対応です。

## 整形

`StreamReply` は表示済みの本文の末尾以降で区切りを探します。前の段落まで戻って文章を次の投稿に移すことはありません。このため、全文を一度に `split_text()` に渡したときと分割位置が異なる場合があります。追記で完成した絵文字やコードブロックの開始記号などは、まとまりを保つため次の投稿に移ることがあります。表のプレビューも行の確定時に変わります。

[Discord 公式仕様](https://docs.discord.com/developers/resources/message) の通常本文の上限は2,000文字です。`length(text)` は余裕を持って UTF-16 コード単位で数えます。`limit` は既定の2,000以下に設定できます。`split_text(text, limit=2000, tables=False)` で分割結果を試せます。結合文字、家族絵文字、国旗などの書記素を保ち、投稿後半の段落、改行、句読点、空白を優先します。長い URL は途中で分かれることがあります。1書記素が収まらない場合は `LimitExceeded` です。

バッククォート3個のコードブロックは分割時に閉じ、次の投稿で言語指定付きで再開します。補った記号も上限に含みます。言語名は英数字などの単語文字と `. + # -` の計32文字以内で、直後に改行を置きます。未完のブロックにも閉じ記号を補います。入れ子のフェンス、任意の Markdown 拡張、分割をまたぐリンクの維持には対応しません。空白だけの Discord 投稿には上限内で先頭に U+200B を補います。独自の送信先には元の空白を渡します。Discord 側で表示が正規化される可能性があります。

`tables=True` でコード外の単純なパイプ表を `- 場所: 港 / 人数: 3` のような箇条書きに変換します。2列以上、見出しは改行込みで512文字以内、区切りのハイフンは各列3個以上です。入力途中の行は変換前の状態で一時表示される場合があります。エスケープされたパイプや複数行のセルは対象外です。

## 上限と送信エラー

| 設定 | 既定値 | 動作 |
|---|---:|---|
| `max_messages` | 10 | 1応答の本文投稿数 |
| `max_bytes` | 1,000,000 | UTF-8 の入力と表の展開後それぞれの上限 |
| `overflow` | `"error"` | 超過時は `LimitExceeded`。`"attach"` なら追加の添付1件に切り替え |
| `attachment_limit` | 8,000,000 | 残りを UTF-8 で添付する際のバイト上限。サーバー上限も適用 |

`overflow="attach"` は終了時に残りの本文だけを添付します。ファイル添付権限を確認してください。権限不足や容量超過では既存の投稿を残して終了します。バッファの本文量には上限がありますが、Python オブジェクトや整形処理には別途メモリが必要です。添付時も `max_bytes` は有効です。

`DiscordDestination` は初回、編集、追加投稿、添付のすべてで [AllowedMentions](https://discordpy.readthedocs.io/en/stable/api.html#discord.AllowedMentions) を無効化し、初回の返信相手への通知も抑えます。新規投稿はサイレントです。レート制御は discord.py に任せ、二重に再試行しません。外に返った429は `RateLimited`、403は `PermissionDenied`、404は `MessageDeleted` です。タイムアウト、通信切断、結果が不明なサーバー障害は `DeliveryUnknown` です。新規投稿を無条件に再送しないため、再開前に送信先を確認してください。下位層の再試行、応答の遅れ、別の生成処理による重複までは防げません。例外の共通基底は `StreamError` です。

独自の `Destination` は非同期の `send(text) -> handle`、`edit(handle, text) -> None`、`attach(data: bytes) -> None` を実装します。通知抑止も送信先で行ってください。単調時計 `clock` と非同期の `sleep` を注入できます。独自送信先が明示的な拒否を `RateLimited(retry_after)` で返した場合だけ、既定で1回、待機は1回最大5秒まで再試行します。`max_retries` と `max_retry_after` で設定できます。待機時間が不明または超過なら即時に失敗します。[Discord レート制限](https://docs.discord.com/developers/topics/rate-limits)

## 履歴を確認する

`python examples/offline.py` は架空の DOPA TOWN の全送信・編集履歴と最終表示を出力します。仮想時計と記録用の送信先を使い、各時点の長さと最終本文の完全一致を検証します。

| 題材 | 送信 | 編集 | 最大 UTF-16 コード単位 |
|---|---:|---:|---:|
| 更新履歴 | 2 | 7 | 1,981 |
| 運営FAQ | 2 | 9 | 1,974 |
| ゲームログ要約 | 3 | 15 | 1,998 |

[開発環境と検査方法](https://github.com/dopasum/discord-streamkit/blob/main/CONTRIBUTING.md) · [記録用の送信先](https://github.com/dopasum/discord-streamkit/blob/main/examples/quickstart.py)
