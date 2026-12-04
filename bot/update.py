"""GitHub Actions から定期的に呼ばれる本体。

1. Discordサーバーの新しいメッセージからGoogleドライブのリンクを拾う
2. 新しいフォルダをたどって、まとめページのデータ（docs/data.json）を更新する
3. リンクを貼ったメッセージに ✅ / ⚠️ を付ける（config の "reply": true なら返信も）

まとめページは誰でも見られる。ドライブのリンク一覧とフォルダの中身（private/）は暗号化して保存する。

環境変数:
  DISCORD_TOKEN  Discord bot のトークン（GitHub の Secrets に入れる）
  SITE_PASSWORD  private/ の暗号化に使う鍵（GitHub の Secrets に入れる。変えると集め直しになる）
  FULL_REFRESH   "1" なら全部のフォルダを取り直す（1日1回の定期実行で使う）
"""
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kakomon  # noqa: E402
import secure  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = lambda *a: os.path.join(ROOT, *a)  # noqa: E731
API = "https://discord.com/api/v10"
TOKEN = os.environ.get("DISCORD_TOKEN", "").strip()
PASSWORD = os.environ.get("SITE_PASSWORD", "").strip()


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write("\n")


# ---------------------------------------------------------------- Discord

def discord(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(6):
        req = urllib.request.Request(API + path, data=data, method=method, headers={
            "Authorization": "Bot " + TOKEN,
            "User-Agent": "DiscordBot (https://github.com, 1.0)",
            "Content-Type": "application/json",
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            if e.code == 429:
                try:
                    wait = float(json.loads(e.read()).get("retry_after", 1))
                except Exception:
                    wait = 2
                time.sleep(wait + 0.3)
                continue
            msg = e.read().decode("utf-8", "replace")[:200]
            raise RuntimeError(f"Discord API {method} -> {e.code}: {msg}") from None
    raise RuntimeError(f"Discord API {method}: レート制限が続いています")


def text_channels(guild_id, only):
    chans = discord("GET", f"/guilds/{guild_id}/channels")
    out = [c for c in chans if c.get("type") in (0, 5)]  # テキスト・アナウンス
    if only:
        out = [c for c in out if c["id"] in only or c.get("name") in only]
    return out


def new_messages(channel_id, after):
    """after より新しいメッセージを古い順で返す。"""
    got = []
    while True:
        page = discord("GET", f"/channels/{channel_id}/messages?limit=100&after={after}")
        if not page:
            break
        page.sort(key=lambda m: int(m["id"]))
        got.extend(page)
        after = page[-1]["id"]
        if len(page) < 100:
            break
    return got


def reply(msg, content):
    body = {
        "content": content[:1990],
        "message_reference": {"message_id": msg["id"], "channel_id": msg["channel_id"],
                              "fail_if_not_exists": False},
        "allowed_mentions": {"parse": [], "replied_user": False},
        "flags": 4,  # リンクのプレビューを出さない
    }
    discord("POST", f"/channels/{msg['channel_id']}/messages", body)


def react(msg, emoji):
    try:
        discord("PUT", f"/channels/{msg['channel_id']}/messages/{msg['id']}/reactions/"
                       f"{urllib.parse.quote(emoji)}/@me")
    except RuntimeError as e:
        print("  リアクションできませんでした:", e)


# ---------------------------------------------------------------- 本体

def site_url(config):
    if config.get("site_url"):
        return config["site_url"].rstrip("/") + "/"
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.split("/", 1)
        if name.lower() == f"{owner.lower()}.github.io":
            return f"https://{owner.lower()}.github.io/"
        return f"https://{owner.lower()}.github.io/{name}/"
    return "./"


def folder_link(base, path):
    return base + "#path=" + urllib.parse.quote(path, safe="")


def main():
    if not PASSWORD:
        sys.exit("SITE_PASSWORD（合言葉）が GitHub の Secrets に登録されていません。登録してから実行してください。")
    if not TOKEN:
        sys.exit("DISCORD_TOKEN が GitHub の Secrets に登録されていません。登録してから実行してください。")

    # 昔の暗号化していないファイルが残っていたら消す
    for old_plain in (P("sources.json"), P("cache", "folders.json"), P("docs", "data.enc")):
        if os.path.exists(old_plain):
            os.remove(old_plain)
            print("使わなくなったファイルを消しました:", os.path.relpath(old_plain, ROOT))

    config = load(P("config.json"), {})
    state = load(P("state.json"), {"channels": {}})
    sources_path, cache_path = P("private", "sources.enc"), P("private", "cache.enc")
    sources_old = secure.load(sources_path, PASSWORD)
    cache_old = secure.load(cache_path, PASSWORD)
    bootstrap = sources_old is None  # はじめて（または合言葉を変えた）: Discord の過去ログから集め直す
    sources = json.loads(json.dumps(sources_old)) if sources_old else {"folders": [], "files": []}
    sources.setdefault("files", [])
    cache = json.loads(json.dumps(cache_old)) if cache_old else {}
    full = bootstrap or not cache or os.environ.get("FULL_REFRESH") == "1"
    base = site_url(config)
    if bootstrap:
        print("はじめての実行なので、Discord の過去のメッセージからリンクを集めます（返信はしません）")
        state = {"channels": {}}

    # 1. Discord のメッセージを読む
    pending = []  # 返信するメッセージ: (メッセージ, フォルダID一覧, ファイル一覧)
    history = []  # 過去のメッセージから集めるリンク（返信しない）
    parents = []  # スマホのリンクに含まれる親フォルダ（返信には出さず、まとめにだけ入れる）
    for ch in text_channels(config["guild_id"], config.get("channels") or []):
        cid = ch["id"]
        last = state["channels"].get(cid)  # None: はじめて見るチャンネル（過去の分は返信しないで読む）
        # 全部取り直すときは過去のメッセージも読み直す（読み取り方を変えたときに取りこぼしを拾う）
        try:
            msgs = new_messages(cid, "0" if (full or last is None) else last)
        except RuntimeError as e:
            print(f"#{ch.get('name')} は読めません: {e}")
            continue
        for m in msgs:
            state["channels"][cid] = m["id"]
            if m.get("author", {}).get("bot"):
                continue
            folders, files = kakomon.extract_links(m.get("content", ""))
            if not (folders or files):
                continue
            parents.extend(kakomon.parent_folders(m.get("content", "")))
            m["channel_id"] = cid
            if last is None or int(m["id"]) <= int(last):
                history.append((m, folders, files))
            else:
                pending.append((m, folders, files))
        state["channels"].setdefault(cid, "0")
        print(f"#{ch.get('name')}: {len(msgs)} 件")

    # 2. 新しいリンクを取り込む
    known_before = set(cache.keys())
    new_roots = []
    for fid in parents:
        if fid not in sources["folders"]:
            sources["folders"].append(fid)
            new_roots.append(fid)
            print("親フォルダを追加:", fid)
    for _, folders, files in history + pending:
        for fid in folders:
            if fid not in sources["folders"]:
                sources["folders"].append(fid)
                new_roots.append(fid)
        for fid, url in files:
            if not any(x["id"] == fid for x in sources["files"]):
                sources["files"].append({"id": fid, "url": url, "t": kakomon.fetch_file_title(url)})

    if full:
        print(f"全部のフォルダ（元フォルダ {len(sources['folders'])} 件）を取り直します")
        fresh = {}
        kakomon.crawl(sources["folders"], fresh, skip_cached=False)
        cache = fresh
    elif new_roots:
        print(f"新しいフォルダ {len(new_roots)} 件をたどります")
        kakomon.crawl(new_roots, cache, skip_cached=True)

    # 3. まとめページのデータを作る（docs/data.json。誰でも見られる）
    data, folder_path = kakomon.build(sources, cache, config)
    old = load(P("docs", "data.json"), {})
    changed = old.get("rows") != data["rows"] or old.get("roots") != data["roots"]
    if changed:
        data["updated"] = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).strftime("%Y/%m/%d %H:%M")
        os.makedirs(P("docs"), exist_ok=True)
        with open(P("docs", "data.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        print(f"まとめを更新しました（{len(data['rows'])} 件）")

    # 4. 返信する
    for msg, folders, files in pending:
        lines = []
        for fid in folders:
            fo = cache.get(fid, {})
            if not fo.get("t"):
                lines.append("・このフォルダはログインが必要か削除されていて読めませんでした")
                continue
            path = folder_path.get(fid, fo["t"])
            n = kakomon.count_under(data, path)
            was = "すでに入っています" if fid in known_before else "追加しました"
            lines.append(f"・『{fo['t']}』{was}（{n}件）\n  <{folder_link(base, path)}>")
        for fid, url in files:
            f = next((x for x in sources["files"] if x["id"] == fid), None)
            if f and f.get("t"):
                lines.append(f"・ファイル『{f['t']}』を追加しました\n  <{base}#q={urllib.parse.quote(f['t'])}>")
            else:
                lines.append("・このファイルはログインが必要で読めませんでした")
        ok = any("読めません" not in l for l in lines)
        head = "📚 過去問まとめ" + ("に入れました" if ok else "")
        try:
            # 返信はうるさいので、ふだんはリアクションだけ（config.json の "reply": true で返信も出す）
            if config.get("reply"):
                reply(msg, head + "\n" + "\n".join(lines))
            react(msg, "✅" if ok else "⚠️")
        except RuntimeError as e:
            print("返信できませんでした:", e)

    secure.save_if_changed(sources_path, sources, PASSWORD, old=sources_old)
    secure.save_if_changed(cache_path, cache, PASSWORD, old=cache_old)
    save(P("state.json"), state)

    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"changed={'true' if changed else 'false'}\n")


if __name__ == "__main__":
    main()
