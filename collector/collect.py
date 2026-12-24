"""
ぶいつべ データ収集スクリプト
GitHub Actions から1時間ごとに実行して data/ 以下の JSON を更新します。
YouTube Data API v3 だけを使います（RSS やスクレイピングは使いません）。

必要なもの: 環境変数 YT_API_KEY（GitHub の Secrets に入れる）
外部ライブラリは不要（Python 3.10 以上の標準ライブラリだけで動きます）
"""
import json, os, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

ROOT = os.path.join(os.path.dirname(__file__), "..")
DATA = os.path.join(ROOT, "data")
API = "https://www.googleapis.com/youtube/v3/"
KEY = os.environ.get("YT_API_KEY", "")
NOW = datetime.now(timezone.utc)

# ---------- 設定（ここを変えて調整） ----------
CFG = {
    # 1回の実行で使うユニットの目安（1時間ごと×24回で1日10,000を超えないように）
    "units_per_run": 380,
    # 新しいVTuberを見つけるための検索ワード（1回の実行で SEARCH_PER_RUN 個ずつ順番に使う）
    "search_words": ["VTuber", "新人VTuber", "Vtuber 配信", "個人勢VTuber", "#VTuber", "バーチャルYouTuber"],
    "search_per_run": 1,
    # search.list のコスト。プロジェクトによって 100ユニット or 専用枠(1回=1) なので
    # Google Cloud のクォータ画面で確認して合わせてください
    "search_cost": 100,
    # 動画を残す日数（YouTubeの規約で統計データは30日まで）
    "keep_days": 28,
    # チャンネル情報（登録者数など）を更新する間隔
    "channel_refresh_hours": 24,
    # 日本のVTuberだけにする（チャンネル名・概要欄にひらがな/カタカナがある、または国がJP）
    "japan_only": True,
    # ショート動画を外す（3分以下の通常動画、または #shorts 付き）
    "exclude_shorts": True,
}
KANA = re.compile(r"[\u3040-\u30ff]")
VTUBER_WORDS = re.compile(r"vtuber|ブイチューバー|バーチャルyoutuber|バーチャルライバー|新人v|個人勢v|vライバー", re.I)
EXCLUDE_WORDS = re.compile(r"切り抜き|切抜き|clips?\b|まとめ|ファンチャンネル|非公式|翻訳|反応集|ニュース", re.I)
GENRES = {
    "APEX": r"apex|エーペックス|えぺ",
    "VALORANT": r"valorant|ヴァロ|ばろらんと",
    "マイクラ": r"minecraft|マイクラ|マインクラフト",
    "スト6": r"スト6|street ?fighter|ストリートファイター",
    "ポケモン": r"ポケモン|pok[eé]mon",
    "モンハン": r"モンハン|monster ?hunter",
    "ホラー": r"ホラー|horror|8番出口|零",
    "歌枠": r"歌枠|singing|カラオケ|歌ってみた|cover",
    "ASMR": r"asmr|囁き|耳かき",
    "雑談": r"雑談|freetalk|朝活|おしゃべり",
}
GENRES = {k: re.compile(v, re.I) for k, v in GENRES.items()}

used = 0


def api(path, cost=1, **params):
    global used
    if used + cost > CFG["units_per_run"]:
        raise QuotaStop()
    params["key"] = KEY
    url = API + path + "?" + urllib.parse.urlencode(params)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                used += cost
                return json.load(r)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "ignore")
            if e.code == 403 and "quota" in body.lower():
                raise QuotaStop()
            if e.code >= 500 and attempt < 2:
                time.sleep(2 * (attempt + 1)); continue
            print("API error", e.code, body[:300], file=sys.stderr)
            return {}
    return {}


class QuotaStop(Exception):
    pass


def load(name, default):
    p = os.path.join(DATA, name)
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return default


def save(name, obj):
    p = os.path.join(DATA, name)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(p + ".tmp", p)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00")) if ts else NOW


def duration(s):
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return 0
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


def chunks(xs, n=50):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


# ---------- 判定 ----------
def guess_gender(text):
    """本人が概要欄などに『明記』している場合だけ判定。推測はしない。"""
    f = re.search(r"女性\s*v|女の子\s*v|女性バーチャル", text, re.I)
    m = re.search(r"男性\s*v|男の子\s*v|男性バーチャル", text, re.I)
    if f and not m:
        return "女性"
    if m and not f:
        return "男性"
    return "未設定"


def guess_genres(text):
    return [g for g, rx in GENRES.items() if rx.search(text)] or ["その他"]


def is_japanese(title, desc, country):
    return country == "JP" or bool(KANA.search(title + desc))


def is_vtuber(title, desc):
    text = title + "\n" + desc
    return bool(VTUBER_WORDS.search(text)) and not EXCLUDE_WORDS.search(title)


# ---------- 1. 発掘：新着動画を検索して新しいチャンネルを見つける ----------
def discover(state, channels, candidates):
    words = CFG["search_words"]
    for _ in range(CFG["search_per_run"]):
        w = words[state.get("search_i", 0) % len(words)]
        state["search_i"] = state.get("search_i", 0) + 1
        since = parse(state.get("last_search")) if state.get("last_search") else NOW - timedelta(hours=1)
        res = api("search", cost=CFG["search_cost"], part="snippet", q=w, type="video",
                  order="date", maxResults=50, publishedAfter=iso(since), regionCode="JP",
                  relevanceLanguage="ja")
        for it in res.get("items", []):
            cid = it["snippet"]["channelId"]
            if cid not in channels and cid not in state.get("rejected", []):
                candidates.add(cid)
    state["last_search"] = iso(NOW)


# ---------- 2. 確認＆更新：チャンネル情報を取る（50件で1ユニット） ----------
def refresh_channels(ids, channels, manual, state):
    for group in chunks(list(ids)):
        res = api("channels", part="snippet,statistics,contentDetails", id=",".join(group), maxResults=50)
        for it in res.get("items", []):
            cid, sn = it["id"], it["snippet"]
            title, desc = sn.get("title", ""), sn.get("description", "")
            m = manual.get(cid, {})
            if cid not in channels and not m.get("include") and not is_vtuber(title, desc):
                state.setdefault("rejected", []).append(cid)
                continue
            ja = is_japanese(title, desc, sn.get("country", ""))
            if m.get("exclude") or (CFG["japan_only"] and not ja and not m.get("include")):
                channels.pop(cid, None)
                state.setdefault("rejected", []).append(cid)
                continue
            old = channels.get(cid, {})
            channels[cid] = {
                "name": title,
                "icon": sn.get("thumbnails", {}).get("default", {}).get("url", ""),
                "subs": int(it.get("statistics", {}).get("subscriberCount", 0) or 0),
                "hidden_subs": it.get("statistics", {}).get("hiddenSubscriberCount", False),
                "created": sn.get("publishedAt", ""),
                "uploads": it["contentDetails"]["relatedPlaylists"]["uploads"],
                "gender": m.get("gender") or guess_gender(desc + title),
                "agency": m.get("agency", ""),
                "ja": ja,
                "refreshed": iso(NOW),
                "checked": old.get("checked", ""),
                "active": old.get("active", 1.0),
            }
    state["rejected"] = state.get("rejected", [])[-20000:]


# ---------- 3. 新着チェック：アップロード一覧を見る（1チャンネル1ユニット） ----------
def priority(ch):
    """よく投稿する子ほど頻繁に、休止中っぽい子はたまにチェック"""
    last = parse(ch["checked"]) if ch.get("checked") else NOW - timedelta(days=99)
    hours = (NOW - last).total_seconds() / 3600
    interval = 2 if ch.get("active", 1) >= 1 else 12 if ch.get("active", 0) > 0.2 else 72
    return hours / interval


def check_uploads(channels, known, budget):
    new_ids = []
    order = sorted(channels.items(), key=lambda kv: -priority(kv[1]))
    for cid, ch in order[:budget]:
        if priority(ch) < 1:
            break
        res = api("playlistItems", part="contentDetails", playlistId=ch["uploads"], maxResults=10)
        recent = 0
        for it in res.get("items", []):
            vid = it["contentDetails"]["videoId"]
            pub = parse(it["contentDetails"].get("videoPublishedAt"))
            if NOW - pub < timedelta(days=CFG["keep_days"]):
                recent += 1
                if vid not in known:
                    new_ids.append(vid)
        ch["checked"] = iso(NOW)
        ch["active"] = round(0.7 * ch.get("active", 1) + 0.3 * min(recent / 3, 1.5), 2)
    return new_ids


# ---------- 4. 動画の詳細を取る（50本で1ユニット） ----------
def fetch_videos(ids, videos, channels):
    for group in chunks(ids):
        res = api("videos", part="snippet,statistics,contentDetails,liveStreamingDetails",
                  id=",".join(group), maxResults=50)
        got = set()
        for it in res.get("items", []):
            got.add(it["id"])
            sn, st = it["snippet"], it.get("statistics", {})
            live = it.get("liveStreamingDetails", {})
            kind = sn.get("liveBroadcastContent", "none")
            if kind == "live":
                typ = "live"
            elif kind == "upcoming":
                typ = "upcoming"
            elif live:
                typ = "archive"
            else:
                typ = "video"
            if re.search(r"切り抜き|切抜き|【切り抜|clip", sn.get("title", ""), re.I):
                videos.pop(it["id"], None)
                continue
            secs = duration(it.get("contentDetails", {}).get("duration"))
            tagtext = sn.get("title", "") + " " + sn.get("description", "")[:300] + " " + " ".join(sn.get("tags", []))
            if CFG["exclude_shorts"] and typ == "video" and (secs <= 180 or re.search(r"#shorts?\b", tagtext, re.I)):
                videos.pop(it["id"], None)
                continue
            text = sn.get("title", "") + " " + " ".join(sn.get("tags", [])[:15])
            th = sn.get("thumbnails", {})
            videos[it["id"]] = {
                "id": it["id"],
                "ch": sn["channelId"],
                "title": sn.get("title", ""),
                "thumb": (th.get("medium") or th.get("high") or th.get("default") or {}).get("url", ""),
                "type": typ,
                "genres": guess_genres(text),
                "tags": sn.get("tags", [])[:8],
                "views": int(st.get("viewCount", 0) or 0),
                "viewers": int(live.get("concurrentViewers", 0) or 0),
                "published": live.get("actualStartTime") or live.get("scheduledStartTime") or sn.get("publishedAt"),
                "duration": secs,
                "updated": iso(NOW),
            }
        # 削除・非公開になった動画は消す
        for vid in group:
            if vid not in got:
                videos.pop(vid, None)


def main():
    if not KEY:
        sys.exit("YT_API_KEY が設定されていません")
    os.makedirs(DATA, exist_ok=True)
    channels = load("channels.json", {})
    videos = {v["id"]: v for v in load("videos.json", {"videos": []})["videos"]}
    state = load("state.json", {})
    manual = load("manual.json", {})   # 手動の上書き（性別・事務所・除外・追加）
    seeds = load("seed_channels.json", [])  # 最初に登録しておくチャンネルID

    try:
        # 期限切れの動画を削除（規約対応）
        limit = NOW - timedelta(days=CFG["keep_days"])
        for vid in [k for k, v in videos.items() if parse(v["published"]) < limit]:
            videos.pop(vid)

        # ライブ中・配信予定の動画は毎回更新（視聴者数）
        live_ids = [k for k, v in videos.items() if v["type"] in ("live", "upcoming")]
        fetch_videos(live_ids, videos, channels)

        # 新しいチャンネル候補を集める
        candidates = {c for c in seeds + list(manual) if c not in channels and not manual.get(c, {}).get("exclude")}
        discover(state, channels, candidates)
        refresh_channels(candidates, channels, manual, state)

        # 古くなったチャンネル情報を更新（登録者数など）
        stale = [c for c, ch in channels.items()
                 if "ja" not in ch or NOW - parse(ch.get("refreshed")) > timedelta(hours=CFG["channel_refresh_hours"])]
        refresh_channels(stale[:1500], channels, manual, state)

        # 残りの予算で新着チェック
        budget = max(0, CFG["units_per_run"] - used - 20)
        new_ids = check_uploads(channels, videos, budget)
        fetch_videos(new_ids, videos, channels)

        # 30日以上更新していない統計は取り直す（規約対応）
        old = [k for k, v in videos.items() if NOW - parse(v["updated"]) > timedelta(days=7)]
        fetch_videos(old[:500], videos, channels)
    except QuotaStop:
        print("この回の予算を使い切ったので終了します")

    # 外したチャンネルの動画と、すでに入っているショートを消す
    for k, v in list(videos.items()):
        if v["ch"] not in channels or (CFG["exclude_shorts"] and v["type"] == "video" and v.get("duration", 0) <= 180):
            videos.pop(k)

    # 動画のないチャンネル情報は公開データから外す
    used_ch = {v["ch"] for v in videos.values()}
    public_ch = {c: {k: ch[k] for k in ("name", "icon", "subs", "hidden_subs", "created", "gender", "agency")}
                 for c, ch in channels.items() if c in used_ch}
    save("channels.json", channels)
    save("state.json", state)
    save("videos.json", {"updated": iso(NOW), "channels": public_ch,
                         "videos": sorted(videos.values(), key=lambda v: v["published"], reverse=True)})
    print(f"使ったユニット: {used} / チャンネル: {len(channels)} / 動画: {len(videos)}")


if __name__ == "__main__":
    main()
