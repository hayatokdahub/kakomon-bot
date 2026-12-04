# 過去問まとめbot

Discordサーバー「過去問共有」にGoogleドライブのリンクが貼られると、そのフォルダを読み取って過去問まとめページに追加し、メッセージに ✅ を付けます（返信はしません。`config.json` の `"reply": true` で返信も出せます）。

- まとめページは **URLを知っていれば誰でも見られます**（合言葉はありません。検索エンジンには載らない設定です）
- ドライブのリンク一覧やフォルダの中身は、`SITE_PASSWORD` を鍵にして暗号化して `private/` に保存します
- 動く場所: GitHub Actions（無料。10分ごとに新着を確認。GitHubの都合で数分遅れることがあります）
- 毎日 4:00 に全フォルダを読み直して、ドライブ側で増えたファイルも反映します

## セットアップ（1回だけ）

### 1. Discord の bot を作る
1. https://discord.com/developers/applications で「New Application」→ 名前を付けて作成
2. 「Bot」→「Reset Token」でトークンをコピー（人に見せない）
3. 同じ画面の「MESSAGE CONTENT INTENT」をオンにして保存
4. 「OAuth2」→「URL Generator」で SCOPES に `bot`、BOT PERMISSIONS に `View Channels` `Send Messages` `Read Message History` `Add Reactions` を選び、出てきたURLから「過去問共有」サーバーに追加

### 2. GitHub に置く
GitHub Desktop で このフォルダを「Add local repository」→「Publish repository」（「Keep this code private」は外す）

### 3. Secrets とページの設定
リポジトリの「Settings」→「Secrets and variables」→「Actions」→「New repository secret」で2つ登録します。

| Name | Secret |
|---|---|
| `DISCORD_TOKEN` | 1-2 でコピーしたトークン |
| `SITE_PASSWORD` | `private/` を暗号化する鍵（長めの適当な文。人に教える必要はありません） |

「Settings」→「Pages」→ Source を **GitHub Actions** にします。

### 4. 最初の実行
「Actions」タブ →「過去問まとめを更新」→「Run workflow」。
最初の1回は Discord の過去のメッセージからドライブのリンクを全部集めてまとめを作ります（返信はしません）。5分ほどかかります。

### 5. ページのURLをみんなに伝える
Discordサーバーのピン留めなどに、まとめページのURLを書いてください。

## 使い方
- Discord にドライブのリンクを貼るだけ。少しすると bot が ✅ を付けて、まとめページに追加します
- ログインが必要なフォルダは読めないので ⚠️ が付きます

## SITE_PASSWORD を変えるとき
Secrets の `SITE_PASSWORD` を変えて、Actions から「Run workflow」を実行します。
古い鍵で暗号化したデータは開けなくなるので、Discord の過去ログから集め直します（返信はしません）。
Discord に貼られていない（チャットで直接追加した）フォルダは、Discord に貼り直してください。

## 調整（config.json）
- `channels`: 見るチャンネルを絞るとき、チャンネル名かIDを入れる（空なら全部のテキストチャンネル）
- `site_url`: 独自のURLで公開するときだけ入れる
- `reply`: `true` にすると、リアクションに加えて、まとめページのそのフォルダへ飛ぶリンクで返信する
- `grade_overrides`: 名前に学年がない元フォルダの学年（フォルダ名: 学年）

## 注意
- まとめページとドライブのフォルダは、URLを知っていれば誰でも見られます。見られたくなくなったら、ページを合言葉付きに戻すこともできます
- 60日間リポジトリに更新がないと GitHub が自動実行を止めます。止まったら Actions タブから再開してください
