"""Googleドライブの共有フォルダをたどって、過去問の一覧データ（docs/data.json）を作る。

外部ライブラリは使わない（GitHub Actions の素の Python で動く）。
"""
import html
import json
import re
import time
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = "Mozilla/5.0 (kakomon-bot)"

# ---------------------------------------------------------------- リンクの読み取り

FOLDER_RE = re.compile(
    r"https?://drive\.google\.com/drive/(?:u/\d+/)?(?:mobile/)?folders/([\w\-/]+)")
OPEN_RE = re.compile(r"https?://drive\.google\.com/(?:open|drive/folders)\?(?:[^ \n]*&)?id=([\w-]+)")
FILE_RE = re.compile(
    r"https?://(?:drive|docs)\.google\.com/(?:file|document|spreadsheets|presentation)/d/([\w-]+)[^\s<>]*")


def extract_links(text):
    """メッセージ本文から、フォルダIDとファイル(ID, URL)を取り出す。"""
    folders, files = [], []
    for m in FOLDER_RE.finditer(text or ""):
        parts = [p for p in m.group(1).split("/") if p]
        if parts:
            fid = parts[-1]  # mobile/folders/親/子 の形は最後が実際のフォルダ
            if fid not in folders:
                folders.append(fid)
    for m in OPEN_RE.finditer(text or ""):
        if m.group(1) not in folders:
            folders.append(m.group(1))
    for m in FILE_RE.finditer(text or ""):
        if m.group(1) not in [f[0] for f in files]:
            files.append((m.group(1), m.group(0)))
    return folders, files


def parent_folders(text):
    """スマホで中を開いたリンク（mobile/folders/親/子）の、親側のフォルダIDを返す。
    親フォルダも元フォルダとして取り込むと、同じ親の別の子フォルダもまとめに入る。"""
    out = []
    for m in FOLDER_RE.finditer(text or ""):
        parts = [p for p in m.group(1).split("/") if p]
        for fid in parts[:-1]:
            if len(fid) >= 10 and fid not in out:
                out.append(fid)
    return out


# ---------------------------------------------------------------- ドライブの取得

ENTRY_RE = re.compile(
    r'<div class="flip-entry" id="entry-([\w-]+)".*?<a href="([^"]+)".*?'
    r'<div class="flip-entry-title">([^<]*)</div>.*?'
    r'<div class="flip-entry-last-modified"><div>([^<]*)</div>')
TITLE_RE = re.compile(r"<title>([^<]*)</title>")


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.geturl(), r.read().decode("utf-8", "replace")


def fetch_folder(fid):
    """公開フォルダの中身を返す。読めないときは {"s": "401"} など。"""
    url = "https://drive.google.com/embeddedfolderview?id=" + fid
    for attempt in range(4):
        try:
            final, body = _get(url)
            if "accounts.google.com" in final:
                return {"s": "401"}
            items = []
            for m in ENTRY_RE.finditer(body):
                href = html.unescape(m.group(2))
                items.append({"id": m.group(1), "n": html.unescape(m.group(3)),
                              "f": "/folders/" in href, "d": m.group(4), "h": href})
            t = TITLE_RE.search(body)
            return {"t": html.unescape(t.group(1)) if t else fid, "i": items}
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and attempt < 3:
                time.sleep(2 * (attempt + 1))
                continue
            return {"s": str(e.code)}
        except Exception as e:  # ネットワークの一時的な失敗
            if attempt < 3:
                time.sleep(2 * (attempt + 1))
                continue
            return {"s": "err:" + type(e).__name__}


def fetch_file_title(url):
    """共有ファイルの名前を返す。ログインが必要なら None。"""
    try:
        final, body = _get(url)
    except Exception:
        return None
    if "accounts.google.com" in final:
        return None
    m = TITLE_RE.search(body)
    if not m:
        return None
    t = html.unescape(m.group(1))
    return re.sub(r"\s*-\s*Google\s*(ドライブ|Drive|ドキュメント|Docs|スプレッドシート|Sheets|スライド|Slides)\s*$", "", t).strip() or None


def crawl(root_ids, cache, skip_cached=True, log=print):
    """root_ids から下のフォルダをすべて取得して cache（id -> フォルダ）に入れる。"""
    seen = set()
    queue = []
    for r in root_ids:
        if r not in seen:
            seen.add(r)
            queue.append(r)
    fetched = 0
    with ThreadPoolExecutor(max_workers=16) as ex:
        while queue:
            batch, queue = queue[:64], queue[64:]
            todo = [i for i in batch if not (skip_cached and i in cache)]
            for fid, res in zip(todo, ex.map(fetch_folder, todo)):
                cache[fid] = res
                fetched += 1
            for fid in batch:
                for it in cache.get(fid, {}).get("i", []):
                    if it["f"] and it["id"] not in seen:
                        seen.add(it["id"])
                        queue.append(it["id"])
            if fetched and fetched % 256 < 64:
                log(f"  フォルダ取得 {fetched} 件 / 残り {len(queue)}")
    return fetched


# ---------------------------------------------------------------- 分類

SUBJ_RULES = [
    ("数学III", r"数学\s*III|数III|数3|数学3|数Ⅲ"),
    ("数学C", r"数C|数学C"),
    ("数学B", r"数B|数学B"),
    ("数学II", r"数学\s*II|数II|数2|数学2"),
    ("数学A", r"数A|数学A|数a"),
    ("数学I", r"数学\s*I|数I|数1|数学1"),
    ("数学(その他)", r"数学|数$"),
    ("論理表現・英語表現", r"英表|英語表現|論理表現|論表|英作"),
    ("英語コミュニケーション", r"コミュ|ｺﾐｭ|communication|コミュニケーション"),
    ("英語(その他)", r"英語|英単語|英文法|duo|ターゲット"),
    ("論理国語", r"論理国語|論国"),
    ("文学国語", r"文学国語|文国"),
    ("現代の国語・現代文", r"現代の国語|現国|現代文|現文"),
    ("言語文化", r"言語文化|言文"),
    ("古典", r"古典|古文|漢文"),
    ("国語(その他)", r"国語|国表"),
    ("生物", r"生物基礎|生基"),
    ("生物", r"生物"),
    ("物理", r"物理基礎|物基"),
    ("物理", r"物理"),
    ("化学", r"化学基礎|化基"),
    ("化学", r"化学"),
    ("地学", r"地学基礎"),
    ("地学", r"地学"),
    ("歴史総合", r"歴史総合|歴総"),
    ("世界史", r"世界史|世史"),
    ("日本史", r"日本史|日史"),
    ("地理", r"地理"),
    ("公共", r"公共"),
    ("倫理", r"倫理"),
    ("政治経済", r"政治経済|政経"),
    ("現代社会", r"現代社会|現社"),
    ("保健体育", r"保健|保険|体育|保体"),
    ("家庭科", r"家庭"),
    ("情報", r"情報"),
    ("芸術(音楽・美術・書道)", r"音楽|美術|書道"),
    ("第二外国語", r"中国語|独語|ドイツ語|仏語|フランス語|二外|フラ語|第二外国語|第2外国語|スペイン語|韓国語|朝鮮語|ロシア語"),
]
SUBJ_RULES = [(name, re.compile(rx, re.I)) for name, rx in SUBJ_RULES]


def norm(s):
    return unicodedata.normalize("NFKC", s or "")


def get_subject(segs):
    for s in segs:
        for name, rx in SUBJ_RULES:
            if rx.search(s):
                return name
    return "その他・不明"


def get_grade(segs):
    for s in segs:
        m = re.search(r"([123])\s*年", s)
        if m:
            return int(m.group(1))
        m = (re.search(r"(?:^|[^0-9])([123])H(?:組|$|[^a-zA-Z])", s, re.I)
             or re.search(r"20\d\d([123])H", s, re.I))
        if m:
            return int(m.group(1))
        m = re.search(r"^\s*([123])-[123](?:-|_|[^0-9])", s)
        if m:
            return int(m.group(1))
    return 0


def get_term(segs):
    num = kind = None
    for s in segs:
        if not kind and re.search(r"特別考査|特考|高大接続", s):
            return "特別考査・高大接続"
        if not kind and re.search(r"課題|春休み|夏季|入学", s):
            return "課題テスト"
        if not num and re.search(r"学年末|3学期|三学期", s):
            return "学年末"
        m1 = re.search(r"([12])\s*学期", s)
        m2 = re.search(r"([12])\s*期末", s)
        m3 = re.search(r"^\s*[123]-([123])(?:-|_|[^0-9])", s)
        if not num and m1:
            num = m1.group(1)
        elif not num and m2:
            num = m2.group(1)
            if not kind:
                kind = "期末"
        elif not num and m3:
            if m3.group(1) == "3":
                return "学年末"
            num = m3.group(1)
        if not kind:
            if "中間" in s:
                kind = "中間"
            elif re.search(r"期末|学期末|末", s):
                kind = "期末"
    if num:
        return f"{num}学期{kind}" if kind else f"{num}学期(中間/期末不明)"
    if kind == "中間":
        return "中間(学期不明)"
    if kind == "期末":
        return "期末(学期不明)"
    return "その他・不明"


def get_year(segs):
    for s in segs[1:] + segs[:1]:  # フォルダ（深い順）→ ファイル名
        m = re.search(r"(20(?:1[5-9]|[23]\d))(?!\d{2}T)", s)
        if m:
            return int(m.group(1))
    return 0


SKIP_NAME = re.compile(r"^\._|^\.DS_Store$|desktop\.ini", re.I)


# ---------------------------------------------------------------- 一覧データ作り

def build(sources, cache, config):
    """sources と cache から、ページ用データと「フォルダID → パス」を作る。"""
    folder_ids = [f for f in sources["folders"] if cache.get(f, {}).get("t")]
    child_of = {}
    for fid, fo in cache.items():
        for it in fo.get("i", []):
            if it["f"] and it["id"] not in child_of:
                child_of[it["id"]] = fid
    roots_set = set(folder_ids)

    def is_top(r):
        c, guard = r, 0
        while c in child_of and guard < 50:
            c = child_of[c]
            guard += 1
            if c in roots_set and c != r:
                return False
        return True

    tops = [r for r in folder_ids if is_top(r)]
    files, seen_file, seen_folder, folder_path = [], set(), set(), {}

    def walk(fid, path, ridx):
        if fid in seen_folder:
            return
        seen_folder.add(fid)
        fo = cache.get(fid)
        if not fo or not fo.get("t"):
            return
        folder_path[fid] = " / ".join(path)
        for it in fo.get("i", []):
            if it["f"]:
                walk(it["id"], path + [it["n"]], ridx)
            elif it["id"] not in seen_file:
                seen_file.add(it["id"])
                files.append({"r": ridx, "p": " / ".join(path), "n": it["n"], "d": it["d"],
                              "id": it["id"], "h": it["h"]})

    for i, r in enumerate(tops):
        walk(r, [cache[r]["t"]], i)
    roots = [{"id": r, "t": cache[r]["t"]} for r in tops]

    loose = [f for f in sources.get("files", []) if f.get("t")]
    if loose:
        ridx = len(roots)
        roots.append({"id": "", "t": "個別に共有されたファイル"})
        for f in loose:
            if f["id"] not in seen_file:
                seen_file.add(f["id"])
                files.append({"r": ridx, "p": "個別に共有されたファイル", "n": f["t"], "d": "",
                              "id": f["id"], "h": f["url"]})

    overrides = config.get("grade_overrides", {})
    rows, by_key = [], {}
    for f in files:
        n = f["n"]
        if SKIP_NAME.search(n):
            continue
        path_segs = f["p"].split(" / ")
        segs = [norm(n)] + [norm(s) for s in reversed(path_segs)]
        g, t = get_grade(segs), get_term(segs)
        if g == 0:  # 名前に学年がない元フォルダは config.json の指定（フォルダ名 → 学年）を使う
            g = int(overrides.get(roots[f["r"]]["t"], 0))
        if re.search(r"ノート|参考資料|OneNote", f["p"]):
            t = "ノート・参考資料"
        s, y = get_subject(segs), get_year(segs)
        base = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", n)
        key = f"{g}|{t}|{s}|{y}|{norm(base).lower().strip()}"
        if key in by_key:
            row = by_key[key]
            row[9] += 1
            if f["p"] != row[5] and f["p"] not in row[11]:
                row[11].append(f["p"])  # コピー先のフォルダ（フォルダ指定で表示するため）
            continue
        h = "" if "/file/d/" in f["h"] else f["h"]
        row = [g, t, s, y, n, f["p"], f["id"], f["d"], f["r"], 0, h, []]
        by_key[key] = row
        rows.append(row)
    return {"roots": roots, "rows": rows}, folder_path


def count_under(data, path):
    pre = path + " / "
    n = 0
    for r in data["rows"]:
        if r[5] == path or r[5].startswith(pre) or any(p == path or p.startswith(pre) for p in r[11]):
            n += 1
    return n
