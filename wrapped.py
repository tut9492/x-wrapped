#!/usr/bin/env python3
"""X Wrapped card generator.

Works for any X handle. It never talks to X itself: Grok Bot's built-in X reads (the `x`
tools) fetch the data, this script plans which days to sample and turns the saved results
into numbers and a 1080x1620 PNG card.

Fast path (recommended): probe -> next/ingest loop -> build --cache
  wrapped.py probe  HANDLE --profile PROFILE.json --recent RECENT_PAGE.txt --out DIR [--strategy auto|full|tiered]
  wrapped.py next   HANDLE --out DIR --calls DIR/calls.json      (up to 28 parallel search_posts_all calls)
  wrapped.py ingest HANDLE RESULT1 RESULT2 ... --out DIR         (paths in call order, 'none' for errors)
  wrapped.py build  HANDLE --cache DIR --profile PROFILE.json --out DIR [--ai DIR/ai.json]
      Writes DIR/sample.json (a compact post sample). If DIR/ai.json is valid, topics
      and type come from it; otherwise the lexicon rules below are the fallback.

Legacy:
  wrapped.py plan  HANDLE [--year 2026] [--tz America/Toronto] [--days 48] [--start YYYY-MM-DD] [--end YYYY-MM-DD] --out DIR
      Writes DIR/plan.json: one 1-day search window per sampled day (weekdays balanced).
      --mode full writes one window per day of the span.
  wrapped.py build HANDLE --raw DIR_OF_RESULT_FILES --profile PROFILE.json --out DIR
      [--mode sample|full] [same --year/--tz/--days/--start/--end]
      Reads every saved search_posts_all result in --raw, computes the stats, writes
      DIR/stats.json, DIR/card.html and DIR/<handle>-x-wrapped-<year>.png.

Needs only python3 (stdlib + Pillow if present) and google-chrome / chromium for the PNG.

Topic and user-type rules
-------------------------
The running Grok Bot should read DIR/sample.json, pick 2-3 topic chips and one user
type, and write DIR/ai.json (see SKILL.md). This file is the source of truth when it
is present and valid. The lexicon rules below are only the fallback.

Fallback topics are scored with fixed lexicons (a post may match more than one). A
theme is kept if it covers at least 2% of all posts or 7% of original (non-reply)
posts. The card shows the top 2 or 3 remaining themes, dropping a lower theme when
more than 70% of its posts already sit in a higher-ranked theme. If a repeated
product/brand token (see below) is in at least 40% of a theme's posts, its name is
folded into that theme (e.g. "AGNT & agents").

Fallback user type is exactly one of: Art, Founder, Educator, Reply Guy, Smart, Creator.
First match wins:

  1. Art         >= 25% of original posts match the art/NFT lexicon.
  2. Founder     >= 10% of original posts match the shipping/company lexicon AND a
                 product/brand token is present in >= 6% of original posts
                 (or a $ticker in >= 3%), OR the shipping lexicon alone is >= 18%.
  3. Educator    >= 30% of original posts are long-form (>= 200 characters) AND
                 >= 8% match the teaching lexicon.
  4. Reply Guy   reply share >= 65%.
  5. Smart       >= 25% of original posts match the trading/markets lexicon.
  6. Creator     everyone else.

A product/brand token is a non-generic word that appears in at least 6% of original
posts, or a $ticker in at least 3%. Generic verbs, pronouns and social filler are excluded.
"""
import argparse, base64, collections, datetime as dt, glob, hashlib, html, io, json, math, os, random, re, shutil, statistics, subprocess, sys, urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc
STOP = set("""a about above after again all also am an and any are aren't as at be because been before being below between both but by can can't cannot could couldn't did didn't do does doesn't doing don't down during each few for from further get got had hadn't has hasn't have haven't having he her here hers him his how i i'd i'll i'm i've if in into is isn't it it's its just let's like me more most my no nor not now of off on once one only or other our out over own really same she should so some than that that's the their them then there these they this those through to too under until up us very was wasn't we were weren't what when where which while who whom why will with won't would you your yours yourself im ive dont cant its thats youre theyre lol yeah yes ok okay lmao gonna going get got thing things know think see say said make much even still way back good new bro man people day today wanna yeahh ser""".split())

# Theme lexicons. Names are what appear on the card (a brand may be prefixed later).
URL_RE = re.compile(r"https?://\S+")
THEMES = [
    ("AI agents", re.compile(r"(?i)\b(agnts?|\$agnts?|agents?|agentic|clawbot|grok\s*bot|ai agents?|agent economy|mcp\b|autonomous agents?)\b")),
    ("NFTs & art", re.compile(r"(?i)\b(nfts?|1/1|artworks?|artists?|\bart\b|pfps?|mints?|minted|minting|collections?|gallery|canvases?|irl art|collectors?)\b")),
    ("Trading", re.compile(r"(?i)\b(trading|trader|trades?|chart|market cap|mcap|pumps?|dumps?|perps?|longs?\b|shorts?\b|airdrops?|take profit)\b")),
]
SHIP_RE = re.compile(r"(?i)\b(building|built|we're building|im building|i'm building|we shipped|just shipped|shipped|shipping|launched|launching|launches|\blaunch\b|we launched|just launched|our (product|app|users|team|company)|product-market|pmf|startup|founders?)\b")
TEACH_RE = re.compile(r"(?i)\b(here's how|here is how|let me explain|thread:|a thread|how to|guide|lesson|explained|breakdown|you should know)\b")
ART_RE = THEMES[1][1]
TRADE_RE = THEMES[2][1]
BRAND_STOP = STOP | set("""live time want first everyone team right need space thank thanks friend love brother work chain token launch build built community coming soon next week let lets yes yeah the this that they them you you're i'm we're it's don't can't megaeth solana bitcoin ethereum""".split())


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["probe", "next", "ingest", "plan", "build"])
    ap.add_argument("handle")
    ap.add_argument("--mode", choices=["sample", "full"], default="sample",
                    help="sample (default): estimate from sampled days; full: exact numbers from every post in --raw")
    ap.add_argument("--year", type=int, default=dt.date.today().year)
    ap.add_argument("--tz", default="America/Toronto")
    ap.add_argument("--days", type=int, default=48, help="max days to sample")
    ap.add_argument("--start"); ap.add_argument("--end")
    ap.add_argument("--raw"); ap.add_argument("--profile")
    ap.add_argument("--out", default=".")
    ap.add_argument("--chrome")
    ap.add_argument("--png", help="explicit PNG output path")
    ap.add_argument("--recent", help="probe: saved result of one search_posts_all for from:HANDLE with no time window")
    ap.add_argument("--strategy", choices=["auto", "full", "tiered"], default="auto")
    ap.add_argument("--sample-days", type=int, default=24, help="tiered: reply sample days (two per month)")
    ap.add_argument("--max", type=int, default=28, help="next: reads per parallel batch (<= 28)")
    ap.add_argument("--calls", help="next: write the batch of calls to this JSON file")
    ap.add_argument("--cache", help="build: per-handle cache dir made by probe/ingest")
    ap.add_argument("--ai", help="build: topics/type JSON (default: OUT/ai.json); lexicon fallback if missing or invalid")
    ap.add_argument("--errors", type=int, default=0, help="ingest: calls that errored (still cost a read)")
    ap.add_argument("files", nargs="*", help="ingest: result files in the same order as the last batch")
    return ap.parse_args()

def span(a, tz):
    today = dt.datetime.now(tz).date()
    start = dt.date.fromisoformat(a.start) if a.start else dt.date(a.year, 1, 1)
    end = dt.date.fromisoformat(a.end) if a.end else min(dt.date(a.year, 12, 31), today)
    return start, end

def plan(a):
    tz = ZoneInfo(a.tz); start, end = span(a, tz)
    total = (end - start).days + 1
    weeks = max(1, total // 7)
    n = total if a.mode == "full" else min(a.days, weeks)
    days = []
    for i in range(n):
        if a.mode == "full":
            d = start + dt.timedelta(days=i)
        else:
            b = i * weeks // n
            d = start + dt.timedelta(days=7 * b + (3 * i) % 7)
        if d > end: d = end
        s = dt.datetime(d.year, d.month, d.day, tzinfo=tz).astimezone(UTC)
        nd = d + dt.timedelta(days=1)
        e = dt.datetime(nd.year, nd.month, nd.day, tzinfo=tz).astimezone(UTC)
        days.append({"date": str(d), "weekday": d.strftime("%a"),
                     "start_time": s.strftime("%Y-%m-%dT%H:%M:%SZ"), "end_time": e.strftime("%Y-%m-%dT%H:%M:%SZ")})
    return {"handle": a.handle.lstrip("@"), "tz": a.tz, "span": [str(start), str(end)], "elapsed_days": total, "days": days}

def load_posts(raw_dir):
    posts = {}
    for f in sorted(glob.glob(os.path.join(raw_dir, "*"))):
        try: t = open(f, encoding="utf-8", errors="replace").read()
        except Exception: continue
        i = t.find('{"')
        if i < 0: continue
        try: j, _ = json.JSONDecoder(strict=False).raw_decode(t[i:])
        except Exception: continue
        for p in j.get("data", []) if isinstance(j, dict) else []:
            if "id" in p and "created_at" in p: posts[p["id"]] = p
    return posts

def full_text(p):
    return (p.get("note_tweet") or {}).get("text") or p.get("text", "")

def is_reply(p):
    return any(r.get("type") == "replied_to" for r in p.get("referenced_tweets") or [])

def metric(p, k):
    return (p.get("public_metrics") or {}).get(k, 0) or 0

def tokens(text):
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"@\w+", " ", text)
    text = re.sub(r"&\w+;", " ", text)
    out = []
    for w in re.findall(r"[$#]?[A-Za-z][A-Za-z0-9_'’]*", text):
        w = w.lower().replace("’", "'")
        if w.startswith("#"): continue
        base = w.lstrip("$")
        if len(base) < 3 or base in STOP or w in STOP: continue
        out.append(w)
    return out

def compact(n, lower=False):
    n = float(n)
    if n >= 1e6: v, suf = n / 1e6, "M"
    elif n >= 1e3: v, suf = n / 1e3, "K"
    else: return f"{n:,.0f}"
    txt = (f"{v:.2f}" if v < 10 else f"{v:.1f}" if v < 100 else f"{v:.0f}").rstrip("0").rstrip(".") + suf
    return txt.lower() if lower else txt

def compact_imp(n):
    """Card impressions value: one decimal + lowercase unit, e.g. 9.0m."""
    n = float(n)
    if n >= 1e6: return f"{n/1e6:.1f}m"
    if n >= 1e3: return f"{n/1e3:.1f}k"
    return f"{n:,.0f}"

def fmt_date(d):
    return f"{d.strftime('%b')} {d.day}"

def post_day(p, tz):
    return dt.datetime.fromisoformat(p["created_at"].replace("Z", "+00:00")).astimezone(tz).date()

def post_metrics(p):
    return {
        "id": p["id"],
        "impressions": metric(p, "impression_count"),
        "likes": metric(p, "like_count"),
        "reposts": metric(p, "retweet_count"),
        "replies": metric(p, "reply_count"),
        "quotes": metric(p, "quote_count"),
        "text": full_text(p),
        "created_at": p["created_at"],
        "is_reply": is_reply(p),
    }

def detect_brand(orig):
    """Most common non-generic token (or $ticker) across original posts, or None."""
    freq = collections.Counter()
    tickers = collections.Counter()
    skip = {"http", "https", "www", "com", "html", "php", "net", "org", "co", "io"}
    for p in orig:
        seen, seen_t = set(), set()
        t = URL_RE.sub(" ", full_text(p))
        t = re.sub(r"@\w+", " ", t)
        for w in re.findall(r"\$?[A-Za-z][A-Za-z0-9_]*", t):
            wl = w.lower()
            if wl.lstrip("$") in skip or wl in skip:
                continue
            if wl.startswith("$") and len(wl) > 2:
                if wl not in seen_t:
                    tickers[wl] += 1; seen_t.add(wl)
            base = wl.lstrip("$")
            if len(base) < 3 or base in BRAND_STOP or not base.isalpha():
                continue
            if base not in seen:
                freq[base] += 1; seen.add(base)
    n = max(1, len(orig))
    brand, hits = (freq.most_common(1) or [(None, 0)])[0]
    ticker, thits = (tickers.most_common(1) or [(None, 0)])[0]
    if ticker and thits / n >= 0.03 and (not brand or thits >= hits):
        return ticker.lstrip("$"), thits / n, True
    if brand and hits / n >= 0.06:
        return brand, hits / n, False
    return None, 0.0, False

def brand_display(brand):
    if not brand: return None
    b = brand.lstrip("$")
    return b.upper() if len(b) <= 6 else b.capitalize()

def topics_and_type(posts, reply_share=None):
    orig = [p for p in posts if not is_reply(p)]
    n_all, n_orig = max(1, len(posts)), max(1, len(orig))
    theme_ids = []
    for name, pat in THEMES:
        ids = {id(p) for p in posts if pat.search(full_text(p))}
        share_all = len(ids) / n_all
        share_orig = sum(1 for p in orig if pat.search(full_text(p))) / n_orig
        theme_ids.append((name, ids, share_all, share_orig))
    theme_ids.sort(key=lambda t: -t[2])
    kept = []
    for name, ids, share_all, share_orig in theme_ids:
        if share_all < 0.02 and share_orig < 0.07:
            continue
        if kept:
            overlap = max(len(ids & k[1]) / max(1, len(ids)) for k in kept)
            if overlap > 0.70:
                continue
        kept.append((name, ids, share_all, share_orig))
        if len(kept) == 3:
            break
    brand, brand_share, _ = detect_brand(orig)
    bdisp = brand_display(brand)
    topics = []
    for name, ids, share_all, share_orig in kept:
        label = name
        if brand and bdisp and name == "AI agents":
            tagged = sum(1 for p in posts if id(p) in ids and re.search(r"(?i)\b\$?" + re.escape(brand) + r"s?\b", full_text(p)))
            if ids and tagged / len(ids) >= 0.40:
                label = f"{bdisp} & agents"
        topics.append({"name": label, "share_all": share_all, "share_orig": share_orig, "posts": len(ids)})

    art_share = sum(1 for p in orig if ART_RE.search(full_text(p))) / n_orig
    ship_share = sum(1 for p in orig if SHIP_RE.search(full_text(p))) / n_orig
    teach_share = sum(1 for p in orig if TEACH_RE.search(full_text(p))) / n_orig
    long_share = sum(1 for p in orig if len(full_text(p)) >= 200) / n_orig
    trade_share = sum(1 for p in orig if TRADE_RE.search(full_text(p))) / n_orig
    if reply_share is None:
        reply_share = sum(1 for p in posts if is_reply(p)) / max(1, len(posts))
    why = {
        "art_share_orig": art_share, "ship_share_orig": ship_share, "teach_share_orig": teach_share,
        "long_share_orig": long_share, "trade_share_orig": trade_share, "reply_share": reply_share,
        "brand": brand, "brand_share_orig": brand_share,
    }
    if art_share >= 0.25:
        typ, rule = "Art", ">=25% of original posts match the art/NFT lexicon"
    elif (ship_share >= 0.10 and brand_share >= 0.06) or ship_share >= 0.18:
        typ, rule = "Founder", "shipping/company lexicon on original posts plus a repeated product/brand token"
    elif long_share >= 0.30 and teach_share >= 0.08:
        typ, rule = "Educator", "long-form and teaching lexicon on original posts"
    elif reply_share >= 0.65:
        typ, rule = "Reply Guy", "reply share >= 65%"
    elif trade_share >= 0.25:
        typ, rule = "Smart", ">=25% of original posts match the trading/markets lexicon"
    else:
        typ, rule = "Creator", "default"
    return topics, typ, rule, why

AI_TYPES = ("Art", "Founder", "Educator", "Reply Guy", "Smart", "Creator")
SAMPLE_TOP = 70
SAMPLE_RANDOM = 10
SAMPLE_TEXT_CAP = 1000

def _sample_text(p):
    t = re.sub(r"\s+", " ", full_text(p)).strip()
    if len(t) > SAMPLE_TEXT_CAP:
        t = t[: SAMPLE_TEXT_CAP - 1].rstrip() + "…"
    return t

def _sample_entry(p):
    e = post_metrics(p)
    e["text"] = _sample_text(p)
    e.pop("id", None)
    return e

def make_ai_sample(posts, st):
    """Compact sample for the bot: ~60-80 top originals by impressions plus a few random ones."""
    handle = st["handle"]
    year = st["year"]
    orig = [p for p in posts if not is_reply(p)]
    replies = [p for p in posts if is_reply(p)]
    orig_sorted = sorted(orig, key=lambda p: (-metric(p, "impression_count"), p.get("id") or "", p.get("created_at") or ""))
    top = orig_sorted[: min(SAMPLE_TOP, len(orig_sorted))]
    top_ids = {p.get("id") for p in top if p.get("id")}
    # leftover originals first, then replies, so the random slice stays mostly original
    pool = [p for p in orig_sorted[len(top):] + replies if (p.get("id") not in top_ids if p.get("id") else True)]
    seed = int(hashlib.sha256(f"{handle.lower()}:{year}".encode()).hexdigest(), 16) % (2**32)
    rng = random.Random(seed)
    rng.shuffle(pool)
    extra = pool[:SAMPLE_RANDOM]
    chosen = (top + extra)[:80]
    n_orig = len(orig)
    reply_share = st.get("reply_share")
    if reply_share is None:
        reply_share = (st.get("user_type_why") or {}).get("reply_share")
    sample = {
        "handle": handle,
        "year": year,
        "mode": st.get("mode"),
        "span": st.get("span"),
        "posts": st.get("posts"),
        "impressions": st.get("impressions") if not isinstance(st.get("impressions"), dict) else st["impressions"].get("estimate"),
        "reply_share": reply_share,
        "original_posts": n_orig,
        "active_days": (st.get("active_days") or {}).get("active") or (st.get("active_days") or {}).get("sampled_active"),
        "allowed_types": list(AI_TYPES),
        "sample_size": len(chosen),
        "note": "Read this sample and write ai.json with 2-3 topic chips and one user_type. See SKILL.md. No extra X reads.",
        "posts_sample": [_sample_entry(p) for p in chosen],
    }
    return sample

def write_ai_sample(out_dir, posts, st):
    path = os.path.join(out_dir, "sample.json")
    json.dump(make_ai_sample(posts or [], st), open(path, "w"), indent=1, ensure_ascii=False)
    return path

def load_ai(path):
    """Return (topic_names, user_type) or None if missing or invalid."""
    if not path or not os.path.exists(path):
        return None
    try:
        j = json.load(open(path))
    except Exception:
        return None
    if not isinstance(j, dict):
        return None
    typ = j.get("user_type") or j.get("type")
    if typ not in AI_TYPES:
        return None
    raw = j.get("topics")
    if not isinstance(raw, list):
        return None
    names = []
    for t in raw:
        if isinstance(t, str):
            name = t.strip()
        elif isinstance(t, dict) and t.get("name"):
            name = str(t["name"]).strip()
        else:
            return None
        if not name or len(name) > 40:
            return None
        words = re.findall(r"[A-Za-z0-9$]+", name)
        if not (1 <= len(words) <= 3):
            return None
        names.append(name)
    if not (2 <= len(names) <= 3):
        return None
    return names, typ

def find_ai(a):
    paths = []
    if getattr(a, "ai", None):
        paths.append(a.ai)
    paths.append(os.path.join(a.out, "ai.json"))
    if getattr(a, "cache", None):
        paths.append(os.path.join(a.cache, "ai.json"))
    seen = set()
    for path in paths:
        path = os.path.abspath(path)
        if path in seen:
            continue
        seen.add(path)
        ai = load_ai(path)
        if ai:
            return ai, path
    return None, paths[0] if paths else None

def apply_ai(st, names, typ, path=None):
    st["lexicon_topics"] = st.get("topics")
    st["lexicon_user_type"] = st.get("user_type")
    st["lexicon_user_type_rule"] = st.get("user_type_rule")
    st["topics"] = [{"name": n} for n in names]
    st["user_type"] = typ
    st["user_type_rule"] = "AI pick from sample.json"
    st["topics_source"] = "ai"
    if path:
        st["ai_path"] = path
    return st

def daily_streaks(by_day, today):
    best_run = run = 0
    run_start = best_start = best_end = None
    prev = None
    for d in sorted(by_day):
        if prev and (d - prev).days == 1:
            run += 1
        else:
            run, run_start = 1, d
        if run > best_run:
            best_run, best_start, best_end = run, run_start, d
        prev = d
    cur = 0
    d = today
    while by_day.get(d, 0) > 0:
        cur += 1
        d -= dt.timedelta(days=1)
    cur_start = today - dt.timedelta(days=cur - 1) if cur else None
    return {
        "days": best_run,
        "start": str(best_start) if best_start else None,
        "end": str(best_end) if best_end else None,
        "current_days": cur,
        "current_start": str(cur_start) if cur_start else None,
        "current_end": str(today) if cur else None,
    }

def build_stats(a):
    tz = ZoneInfo(a.tz)
    pl = json.load(open(os.path.join(a.out, "plan.json")))
    sample = {d["date"]: d for d in pl["days"]}
    elapsed = pl["elapsed_days"]
    posts = load_posts(a.raw)
    by_day = collections.defaultdict(list)
    for p in posts.values():
        d = post_day(p, tz)
        if str(d) in sample:
            by_day[str(d)].append(p)
    n = len(sample)
    counts = [len(by_day.get(d, [])) for d in sample]
    per_day = lambda f: [sum(f(p) for p in by_day.get(d, [])) for d in sample]
    def est(vals):
        m = statistics.mean(vals); sd = statistics.pstdev(vals) if len(vals) > 1 else 0
        se = sd / math.sqrt(len(vals)) * elapsed
        return {"estimate": m * elapsed, "se": se, "sample_total": sum(vals), "per_day": m}
    allp = [p for d in by_day for p in by_day[d]]
    topics, typ, rule, why = topics_and_type(allp)
    best_imp = max(allp, key=lambda p: metric(p, "impression_count"), default=None)
    orig = [p for p in allp if not is_reply(p)]
    best_like = max(orig or allp, key=lambda p: metric(p, "like_count"), default=None)
    st = {"mode": "sample", "handle": pl["handle"], "year": a.year, "sampled_days": n,
          "elapsed_days": elapsed, "span": pl["span"],
          "impressions": est(per_day(lambda p: metric(p, "impression_count"))),
          "posts": est(counts),
          "likes": est(per_day(lambda p: metric(p, "like_count"))),
          "active_days": {"sampled_active": sum(1 for c in counts if c > 0), "sampled": n,
                          "share": sum(1 for c in counts if c > 0) / max(1, n)},
          "reply_share": why["reply_share"], "topics": topics, "user_type": typ,
          "user_type_rule": rule, "user_type_why": why}
    if best_imp:
        st["best_post"] = post_metrics(best_imp)
        st["best_post"]["date"] = str(post_day(best_imp, tz))
    if best_like and best_imp and best_like["id"] != best_imp["id"]:
        st["best_liked_post"] = post_metrics(best_like)
        st["best_liked_post"]["date"] = str(post_day(best_like, tz))
    st["_sample_posts"] = allp
    return st

def build_stats_full(a):
    tz = ZoneInfo(a.tz); start, end = span(a, tz)
    handle = a.handle.lstrip("@")
    today = min(end, dt.datetime.now(tz).date())
    posts = [p for p in load_posts(a.raw).values() if start <= post_day(p, tz) <= end]
    by_day = collections.Counter(post_day(p, tz) for p in posts)
    topics, typ, rule, why = topics_and_type(posts)
    best_imp = max(posts, key=lambda p: metric(p, "impression_count"), default=None)
    orig = [p for p in posts if not is_reply(p)]
    best_like = max(orig or posts, key=lambda p: metric(p, "like_count"), default=None)
    st = {"mode": "full", "handle": handle, "year": a.year,
          "elapsed_days": (end - start).days + 1, "span": [str(start), str(end)],
          "impressions": sum(metric(p, "impression_count") for p in posts),
          "posts": len(posts),
          "likes": sum(metric(p, "like_count") for p in posts),
          "active_days": {"active": len(by_day), "elapsed": (end - start).days + 1,
                          "share": len(by_day) / max(1, (end - start).days + 1)},
          "streaks": daily_streaks(by_day, today),
          "reply_share": why["reply_share"], "topics": topics, "user_type": typ,
          "user_type_rule": rule, "user_type_why": why}
    if best_imp:
        st["best_post"] = post_metrics(best_imp)
        st["best_post"]["date"] = str(post_day(best_imp, tz))
    if best_like and best_imp and best_like["id"] != best_imp["id"]:
        st["best_liked_post"] = post_metrics(best_like)
        st["best_liked_post"]["date"] = str(post_day(best_like, tz))
    st["_sample_posts"] = posts
    return st

def avatar_data(url):
    if not url: return None
    url = url.replace("_normal", "_400x400")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        b = urllib.request.urlopen(req, timeout=20).read()
        return "data:image/jpeg;base64," + base64.b64encode(b).decode()
    except Exception as e:
        print("avatar fetch failed:", e, file=sys.stderr); return None

# Mockup colour samples (y, x, hex), as fractions of the card.
# A 10×6 irregular grid Tut sampled from his reference mockup.
MESH_SAMPLES = [
    (0.04, 0.00, "212234"), (0.04, 0.20, "101116"), (0.04, 0.40, "090b17"), (0.04, 0.60, "09173a"), (0.04, 0.80, "013c98"), (0.04, 0.97, "0164e3"),
    (0.12, 0.00, "151821"), (0.12, 0.40, "060c1c"), (0.12, 0.60, "00276c"), (0.12, 0.80, "0159d7"), (0.12, 0.97, "317cfc"),
    (0.20, 0.00, "0f121b"), (0.20, 0.20, "090b17"), (0.20, 0.40, "051435"), (0.20, 0.60, "0142b6"), (0.20, 0.80, "2578fc"), (0.20, 0.97, "a55ffd"),
    (0.30, 0.00, "060c1a"), (0.30, 0.20, "101420"), (0.30, 0.40, "142867"), (0.30, 0.60, "2e4fdc"), (0.30, 0.80, "af55ea"), (0.30, 0.97, "fd44df"),
    (0.45, 0.00, "021d4a"), (0.45, 0.40, "202ba1"), (0.45, 0.80, "d324af"), (0.45, 0.97, "f90893"),
    (0.60, 0.00, "005edc"), (0.60, 0.40, "f55dd4"), (0.60, 0.80, "fd2da9"), (0.60, 0.97, "fc2a83"),
    (0.75, 0.00, "806afd"), (0.75, 0.20, "b13cc8"), (0.75, 0.40, "af1f8e"), (0.75, 0.60, "d12174"), (0.75, 0.80, "fc526c"), (0.75, 0.97, "fe5502"),
    (0.84, 0.00, "f876fc"), (0.84, 0.20, "a51fa2"), (0.84, 0.40, "43115a"), (0.84, 0.60, "920d4e"), (0.84, 0.80, "f32730"), (0.84, 0.97, "fc6e00"),
    (0.90, 0.00, "fb80fc"), (0.90, 0.20, "dc25b5"), (0.90, 0.40, "870f79"), (0.90, 0.60, "e71763"), (0.90, 0.80, "fe501d"), (0.90, 0.97, "fd7601"),
    (0.96, 0.00, "fd6bfc"), (0.96, 0.20, "e71ab3"), (0.96, 0.40, "de0b96"), (0.96, 0.60, "fc303c"), (0.96, 0.80, "fc6200"), (0.96, 0.97, "fc7300"),
]
MESH_SIZE = (1048, 1588)  # card box at 16px inset on 1080×1620
MESH_BLUR = 80
MESH_ASSET = "gradient.png"

def _hex_rgb(h):
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

def build_gradient_image(w=None, h=None, blur=None):
    """Bilinear-interpolate MESH_SAMPLES over the card, then Gaussian-blur."""
    import numpy as np
    from PIL import Image, ImageFilter
    from collections import defaultdict
    w = w or MESH_SIZE[0]; h = h or MESH_SIZE[1]; blur = MESH_BLUR if blur is None else blur
    rows = defaultdict(list)
    for y, x, hx in MESH_SAMPLES:
        rows[y].append((x, np.array(_hex_rgb(hx), dtype=np.float64)))
    xs_pix = np.linspace(0, 1, w)
    def row_at(y):
        pts = sorted(rows[y], key=lambda t: t[0])
        xp = np.array([p[0] for p in pts] + [1.0])
        cols = np.stack([p[1] for p in pts] + [pts[-1][1]])
        out = np.zeros((w, 3))
        for c in range(3):
            out[:, c] = np.interp(xs_pix, xp, cols[:, c])
        return out
    ys = [0.0, 0.04, 0.12, 0.20, 0.30, 0.45, 0.60, 0.75, 0.84, 0.90, 0.96, 1.0]
    def src(y):
        return row_at(0.04 if y == 0.0 else 0.96 if y == 1.0 else y)
    row_imgs = np.stack([src(y) for y in ys])
    ys_arr = np.array(ys)
    ys_pix = np.linspace(0, 1, h)
    arr = np.empty((h, w, 3), dtype=np.float64)
    for c in range(3):
        arr[:, :, c] = np.vstack([np.interp(ys_pix, ys_arr, row_imgs[:, x, c]) for x in range(w)]).T
    im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")
    if blur:
        im = im.filter(ImageFilter.GaussianBlur(radius=blur))
    return im

def make_mesh_data():
    """Load the baked card gradient, or build it from MESH_SAMPLES."""
    try:
        from PIL import Image
    except ImportError:
        return None
    path = Path(__file__).resolve().parent / MESH_ASSET
    if path.is_file():
        data = path.read_bytes()
    else:
        im = build_gradient_image()
        buf = io.BytesIO(); im.save(buf, format="PNG", optimize=True)
        data = buf.getvalue()
        try:
            path.write_bytes(data)
        except OSError:
            pass
    return "data:image/png;base64," + base64.b64encode(data).decode()

def snippet(text, n=130):
    t = re.sub(r"\s+", " ", URL_RE.sub("", html.unescape(text or ""))).strip()
    t = re.sub(r"\s*→.*", "", t).strip(" :")  # drop arrow lists after a lead-in
    parts = re.split(r"(?<=[.!?])\s+", t)
    out = parts[0] if parts else t
    for part in parts[1:]:
        if len(out) + 1 + len(part) <= n:
            out = out + " " + part
        else:
            break
    if len(out) <= n:
        return out
    cut = out[:n].rsplit(" ", 1)[0]
    return cut + "…"

CARD = r"""<!doctype html><meta charset="utf-8"><style>
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:1080px;height:1620px;overflow:hidden;background:#000}
body{font-family:Inter,"Inter Tight","Helvetica Neue",Arial,sans-serif;color:#fff;-webkit-font-smoothing:antialiased}
.page{width:1080px;height:1620px;background:#000;position:relative}
.card{position:absolute;inset:16px;border-radius:56px;overflow:hidden;background-color:#ff2fb3;background-size:100% 100%;background-position:center;background-image:
  radial-gradient(ellipse 55% 42% at 0% 0%, #000 0%, transparent 58%),
  radial-gradient(ellipse 90% 32% at 50% 0%, #0a1040 0%, transparent 70%),
  radial-gradient(ellipse 50% 45% at 100% 8%, #1e6bff 0%, transparent 62%),
  radial-gradient(ellipse 42% 50% at 0% 54%, #1e6bff 0%, transparent 62%),
  radial-gradient(ellipse 85% 55% at 60% 52%, #ff2fb3 0%, #e0309c 40%, transparent 70%),
  radial-gradient(ellipse 50% 42% at 5% 100%, #ff4fd8 0%, transparent 62%),
  radial-gradient(ellipse 48% 40% at 100% 100%, #ff7a1a 0%, transparent 58%),
  radial-gradient(ellipse 28% 18% at 36% 72%, #481478 0%, transparent 70%)}
.ui{position:absolute;inset:0;padding:48px 48px 36px;display:flex;flex-direction:column}
.header{display:flex;align-items:center;gap:32px}
.av{width:220px;height:220px;border-radius:50%;object-fit:cover;background:#111;border:10px solid #fff;box-shadow:0 10px 30px rgba(0,0,0,.25);flex-shrink:0}
.av.fallback{display:flex;align-items:center;justify-content:center;font-weight:800;font-size:96px}
.id{flex:1;min-width:0;padding-top:8px}
.name{font-weight:800;font-size:__NAME_SIZE__px;letter-spacing:-.045em;line-height:.95;color:#fff}
.handle{font-weight:400;font-size:44px;color:#fff;margin-top:8px;letter-spacing:-.02em;line-height:1}
.yr{margin-left:auto;align-self:flex-start;margin-top:10px;font-weight:700;font-size:18px;letter-spacing:.16em;text-transform:uppercase;color:#fff;border:2px solid #fff;padding:12px 20px;border-radius:999px;background:rgba(0,0,0,.28);white-space:nowrap}
.typeblock{margin-top:42px}
.typeblock .k{font-weight:700;font-size:20px;letter-spacing:.2em;text-transform:uppercase;color:#fff}
.typeblock .v{font-weight:800;font-size:__TYPE_SIZE__px;letter-spacing:-.045em;line-height:.9;color:#fff;margin-top:2px}
.tiles{margin-top:28px;display:flex;flex-direction:column;gap:18px}
.row{display:grid;grid-template-columns:1fr 1fr;gap:18px}
.tile{background:rgba(255,255,255,.10);border:1.5px solid rgba(255,255,255,.35);border-radius:28px;padding:22px 26px 20px;backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px)}
.k{font-weight:700;font-size:16px;letter-spacing:.16em;text-transform:uppercase;color:#fff}
.v{font-weight:800;font-size:72px;letter-spacing:-.04em;line-height:1.02;margin-top:6px;color:#fff}
.sub{font-weight:500;font-size:26px;color:#fff;margin-top:6px;letter-spacing:-.01em}
.topics{display:flex;flex-wrap:wrap;gap:12px;margin-top:14px}
.chip{font-weight:600;font-size:28px;letter-spacing:-.02em;padding:10px 20px;border-radius:999px;background:rgba(255,255,255,.14);border:1.5px solid rgba(255,255,255,.4);color:#fff}
.best .snip{font-weight:500;font-size:40px;line-height:1.25;letter-spacing:-.025em;margin-top:14px;color:#fff}
.mets{display:flex;flex-wrap:wrap;gap:10px 22px;margin-top:18px;font-size:22px;color:#fff;letter-spacing:-.01em}
.mets span{white-space:nowrap}
.mets em{font-style:normal;font-weight:400;color:#fff;opacity:.8;margin-right:7px}
.mets strong{font-weight:800}
.note{margin-top:14px;font-weight:400;font-size:20px;color:#fff;line-height:1.35;opacity:.85}
.foot{margin-top:auto;padding-top:22px;font-size:40px;font-weight:400;color:#fff;letter-spacing:.01em;display:flex;justify-content:flex-end;align-items:baseline}
.foot .credit strong{font-weight:800}
</style>
<div class="page"><div class="card" style="__MESH_STYLE__">
<div class="ui">
  <div class="header">__AVATAR__<div class="id"><div class="name">__NAME__</div><div class="handle">@__HANDLE__</div></div><div class="yr">X Wrapped __YEAR__</div></div>
  <div class="typeblock"><div class="k">Type</div><div class="v">__TYPE__</div></div>
  <div class="tiles">
    <div class="row">
      <div class="tile"><div class="k">Impressions</div><div class="v">__IMPRESSIONS__</div></div>
      <div class="tile"><div class="k">Posts</div><div class="v">__POSTS__</div></div>
    </div>
    __STREAKS__
    <div class="tile"><div class="k">Topics</div><div class="topics">__TOPICS__</div></div>
    __BEST__
  </div>
  <div class="foot"><span class="credit">by <strong>tut™</strong> and Grok Bot</span></div>
</div></div></div>
"""

def render(a, st, prof):
    u = prof["data"]; name = u.get("name") or st["handle"]
    av = avatar_data(u.get("profile_image_url"))
    avatar = f'<img class="av" src="{av}" alt="">' if av else f'<div class="av fallback">{html.escape(name[:1].upper())}</div>'
    full = st.get("mode") in ("full", "tiered")
    if full:
        est = "~" if st.get("mode") == "tiered" else ""
        imp_s = est + compact_imp(st["impressions"])
        posts_s = est + f'{st["posts"]:,}'
        sk = st["streaks"]
        ls = fmt_date(dt.date.fromisoformat(sk["start"])) + " – " + fmt_date(dt.date.fromisoformat(sk["end"])) if sk.get("start") else ""
        if sk["current_days"] and sk.get("current_start"):
            cs = fmt_date(dt.date.fromisoformat(sk["current_start"])) + " – " + fmt_date(dt.date.fromisoformat(sk["current_end"]))
        else:
            cs = "no posts today"
        streaks = (f'<div class="row"><div class="tile"><div class="k">Longest streak</div>'
                   f'<div class="v">{sk["days"]} days</div><div class="sub">{html.escape(ls)}</div></div>'
                   f'<div class="tile"><div class="k">Current streak</div>'
                   f'<div class="v">{sk["current_days"]} days</div><div class="sub">{html.escape(cs)}</div></div></div>')
        a0, a1 = (dt.date.fromisoformat(x) for x in st["span"])
        note = f'{st["posts"]:,} posts · {fmt_date(a0)} – {fmt_date(a1)}, {a1.year}'
    else:
        imp_s = "~" + compact_imp(st["impressions"]["estimate"])
        posts_s = "~" + compact(st["posts"]["estimate"])
        share = round(st["active_days"]["share"] * 100)
        streaks = (f'<div class="row"><div class="tile"><div class="k">Days posted</div>'
                   f'<div class="v">~{share}%</div><div class="sub">of sampled days</div></div>'
                   f'<div class="tile"><div class="k">Replies</div>'
                   f'<div class="v">~{round(st["reply_share"]*100)}%</div><div class="sub">of sampled posts</div></div></div>')
        note = f'Estimated from {st["sampled_days"]} sampled days · {st["year"]}'
    topics = "".join(f'<span class="chip">{html.escape(t["name"])}</span>' for t in st.get("topics") or []) or '<span class="chip">—</span>'
    bp = st.get("best_post"); best = ""
    if bp:
        snip = snippet(bp["text"])
        mets = [("Impressions", f'{bp["impressions"]:,}'), ("Likes", f'{bp["likes"]:,}'),
                ("Reposts", f'{bp["reposts"]:,}'), ("Replies", f'{bp["replies"]:,}'),
                ("Quotes", f'{bp["quotes"]:,}')]
        mets_h = "".join(f'<span><em>{l}</em><strong>{v}</strong></span>' for l, v in mets)
        other = st.get("best_liked_post")
        extra = ""
        if other:
            od = fmt_date(dt.date.fromisoformat(other["date"])) if other.get("date") else ""
            extra = (f'<div class="note">A different post led in likes: {other["likes"]:,} likes'
                     f'{(" on " + od) if od else ""} ({other["impressions"]:,} impressions).</div>')
        label = "Best post" if full else "Best post we sampled"
        best = (f'<div class="tile best"><div class="k">{label}</div>'
                f'<div class="snip">&ldquo;{html.escape(snip)}&rdquo;</div>'
                f'<div class="mets">{mets_h}</div>{extra}</div>')
    mesh = make_mesh_data()
    mesh_style = f"background-image:url('{mesh}')" if mesh else ""
    name_size = 110 if len(name) <= 8 else 84 if len(name) <= 14 else 64
    typ = st["user_type"]
    type_size = 140 if " " not in typ else 112
    h = (CARD.replace("__MESH_STYLE__", mesh_style).replace("__YEAR__", str(st["year"]))
         .replace("__AVATAR__", avatar).replace("__NAME__", html.escape(name))
         .replace("__NAME_SIZE__", str(name_size))
         .replace("__HANDLE__", html.escape(st["handle"]))
         .replace("__TYPE__", html.escape(typ))
         .replace("__TYPE_SIZE__", str(type_size))
         .replace("__IMPRESSIONS__", imp_s).replace("__POSTS__", posts_s)
         .replace("__STREAKS__", streaks).replace("__TOPICS__", topics)
         .replace("__BEST__", best))
    hp = os.path.join(a.out, "card.html"); open(hp, "w").write(h)
    png = a.png or os.path.join(a.out, f'{st["handle"]}-x-wrapped-{st["year"]}.png')
    chrome = a.chrome or next((c for c in ("google-chrome", "chromium", "chromium-browser", "chrome") if shutil.which(c)), None)
    if not chrome: sys.exit("no chrome/chromium found; open card.html at 1080x1620 and screenshot it")
    os.makedirs(os.path.dirname(os.path.abspath(png)) or ".", exist_ok=True)
    subprocess.run([chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                    "--force-device-scale-factor=1", "--window-size=1080,1620",
                    "--virtual-time-budget=4000", f"--screenshot={png}", "file://" + os.path.abspath(hp)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return png

# ---------------------------------------------------------------------------
# Fast collector: probe -> (next -> parallel reads -> ingest)* -> build --cache
# ---------------------------------------------------------------------------
# X gives at most 25 posts per read, 30 reads/min, 1000/day. get_users_posts is no
# better (also clamped to 25, and the timeline only reaches the ~3,200 newest posts),
# so everything goes through search_posts_all.
#
# Paging trick: no next_token. Each window is [start, end) and after a page we move the
# window's end down to 1s after the oldest post seen, so the rest of the window is
# just a smaller window. That makes it safe (a short page means the window is empty, no
# spurious tokens) and splittable: whenever fewer than --max windows are live, the
# window with the most posts left (estimated from its last page's density) is cut in
# half, so every batch is a full set of parallel reads. Reads ~= posts/25 + a few.
#
# Strategies (picked by `probe`):
#   full    every post, exact. Used when the estimated posts for the span <= 5,000.
#   tiered  originals + reposts exact (from:h -is:reply), replies estimated from two
#           whole sampled days per month, exact streaks via one read on each day that had no
#           original. Best post, topics and type come from the exact originals.
FIELDS = ["created_at", "public_metrics", "text", "referenced_tweets", "in_reply_to_user_id", "note_tweet"]
FULL_LIMIT = 5000
PAGE = 25
SHORT_TAIL = 6 * 3600

def iso(t):
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

def pts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))

def read_result(path):
    """Parse a saved tool result. Follows 'Full text:' stubs. None = error / rate limited."""
    try: t = open(path, encoding="utf-8", errors="replace").read()
    except Exception: return None
    m = re.search(r"Full text: (\S+?\.txt)", t)
    if m and os.path.exists(m.group(1)):
        t = open(m.group(1), encoding="utf-8", errors="replace").read()
    i = t.find('{"')
    if i < 0: return None
    try: j, _ = json.JSONDecoder(strict=False).raw_decode(t[i:])
    except Exception: return None
    if not isinstance(j, dict) or ("data" not in j and "meta" not in j): return None
    return j

def trim(p):
    keep = {k: p[k] for k in ("id", "created_at", "text", "public_metrics", "referenced_tweets", "in_reply_to_user_id", "note_tweet") if k in p}
    return keep

def cache_path(d): return os.path.join(d, "cache.json")
def load_cache(d): return json.load(open(cache_path(d)))
def save_cache(d, c):
    tmp = cache_path(d) + ".tmp"; json.dump(c, open(tmp, "w")); os.replace(tmp, cache_path(d))

def day_bounds(d, tz):
    s = dt.datetime(d.year, d.month, d.day, tzinfo=tz); nd = d + dt.timedelta(days=1)
    return s.astimezone(UTC), dt.datetime(nd.year, nd.month, nd.day, tzinfo=tz).astimezone(UTC)

def _iv(a): return [pts(a[0]), pts(a[1])]

def _merge(ivs):
    out = []
    for s, e in sorted(ivs):
        if out and s <= out[-1][1]: out[-1][1] = max(out[-1][1], e)
        else: out.append([s, e])
    return out

def _minus(targets, covered):
    """Parts of the target intervals not covered yet."""
    cov = _merge(covered); out = []
    for s, e in targets:
        cur = s
        for cs, ce in cov:
            if ce <= cur or cs >= e: continue
            if cs > cur: out.append([cur, cs])
            cur = max(cur, ce)
        if cur < e: out.append([cur, e])
    return out

QUERIES = {"all": "from:{h}", "orig": "from:{h} -is:reply", "reply": "from:{h} is:reply", "day": "from:{h}"}

def _density(c, kind):
    """Posts per second for a kind, measured on what is covered so far (prior from probe)."""
    cov = _merge([_iv(x) for x in c["covered"].get(kind, [])])
    secs = sum((e - s).total_seconds() for s, e in cov)
    prior = c["est_posts"] / max(1.0, (pts(c["covered_to"]) - pts(c["covered_from"])).total_seconds())
    prior *= {"orig": 0.3, "reply": 0.8}.get(kind, 1.0)
    if secs < 86400: return prior
    n = 0
    for p in c["posts"].values():
        if p.get("_q") == kind:
            t = pts(p["created_at"])
            if any(s <= t < e for s, e in cov): n += 1
    return max(n / secs, 1e-7)

def _open_windows(c, kind):
    targets = [_iv(x) for x in c["targets"].get(kind, [])]
    return _minus(targets, [_iv(x) for x in c["covered"].get(kind, [])])

def _maybe_daychecks(c):
    if c["strategy"] != "tiered" or not c.get("daychecks_pending"): return
    if _open_windows(c, "orig"): return
    tz = ZoneInfo(c["tz"]); start, end = (dt.date.fromisoformat(x) for x in c["span"])
    have = {post_day(p, tz) for p in c["posts"].values()}
    lim = pts(c["covered_to"])
    for i in range((end - start).days + 1):
        d = start + dt.timedelta(days=i)
        if d in have or str(d) in c["daychecks"]: continue
        s, e = day_bounds(d, tz); e = min(e, lim)
        if e > s: c["targets"].setdefault("day", []).append([iso(s), iso(e)])
    c["daychecks_pending"] = False

def collect_probe(a):
    """Create or extend the per-handle cache from the profile + one recent page."""
    tz = ZoneInfo(a.tz); start, end = span(a, tz); h = a.handle.lstrip("@")
    os.makedirs(a.out, exist_ok=True)
    prof = json.load(open(a.profile)); u = prof.get("data", prof)
    rec = read_result(a.recent) if a.recent else None
    now = dt.datetime.now(UTC)
    start_utc, _ = day_bounds(start, tz); _, end_utc = day_bounds(end, tz); end_utc = min(end_utc, now)
    data = [p for p in ((rec or {}).get("data") or []) if "created_at" in p]
    if os.path.exists(cache_path(a.out)):          # re-run: only the new stretch is open
        c = load_cache(a.out); old = pts(c["covered_to"])
        if end_utc > old:
            k = "all" if c["strategy"] == "full" else "orig"
            c["targets"][k].append([iso(old), iso(end_utc)])
            if c["strategy"] == "tiered": c["daychecks_pending"] = True
            c["span"][1] = str(end); c["covered_to"] = iso(end_utc)
        c["pending"] = []; c["t0"] = iso(now); c["batches"] = []; c["reads"] = 0
        save_cache(a.out, c)
        print(json.dumps({"strategy": c["strategy"], "cached_posts": len(c["posts"]),
                          "open": {k: len(_open_windows(c, k)) for k in c["targets"]}}))
        return
    created = pts(u["created_at"]) if u.get("created_at") else now - dt.timedelta(days=3650)
    life_rate = (u.get("public_metrics") or {}).get("tweet_count", 0) / max(1.0, (now - created).days)
    recent_rate = 0.0
    if data:
        oldest = min(pts(p["created_at"]) for p in data)
        recent_rate = len(data) / max(1 / 24, (now - oldest).total_seconds() / 86400)
    days = max(1.0, (end_utc - start_utc).total_seconds() / 86400)
    est = max(life_rate, recent_rate) * days
    strategy = a.strategy if a.strategy != "auto" else ("full" if est <= FULL_LIMIT else "tiered")
    c = {"handle": h, "tz": a.tz, "year": a.year, "span": [str(start), str(end)], "strategy": strategy,
         "est_posts": round(est), "life_rate": round(life_rate, 2), "recent_rate": round(recent_rate, 2),
         "covered_from": iso(start_utc), "covered_to": iso(end_utc), "targets": {}, "covered": {},
         "posts": {}, "daychecks": {}, "daychecks_pending": strategy == "tiered",
         "reads": 1 + (1 if rec else 0), "batches": [], "pending": [], "t0": iso(now)}
    if strategy == "full":
        c["targets"]["all"] = [[iso(start_utc), iso(end_utc)]]
        if data:
            for p in data: c["posts"][p["id"]] = dict(trim(p), _q="all")
            lo = min(pts(p["created_at"]) for p in data)
            # a short page is not proof of the end (X pages short), so only [oldest, now) is done
            c["covered"]["all"] = [[iso(max(start_utc, lo)), iso(end_utc)]]
    else:
        c["targets"]["orig"] = [[iso(start_utc), iso(end_utc)]]
        d0, d1 = start, end
        months = sorted({(d0 + dt.timedelta(i)).replace(day=1) for i in range((d1 - d0).days + 1)})
        picks = []
        for k, m in enumerate(months):
            for base in (4, 18):   # two whole days a month, rotating weekday
                d = m + dt.timedelta(days=base + (k * 3) % 7)
                if d0 <= d < d1: picks.append(d)
        c["targets"]["reply"] = [[iso(s), iso(e)] for s, e in (day_bounds(d, tz) for d in picks[:a.sample_days])]
        for p in data:
            q = "reply" if is_reply(p) else "orig"
            c["posts"][p["id"]] = dict(trim(p), _q=q)
    save_cache(a.out, c)
    print(json.dumps({k: c[k] for k in ("strategy", "est_posts", "life_rate", "recent_rate", "span")}))

def collect_next(a):
    c = load_cache(a.out); _maybe_daychecks(c)
    wins = []
    for kind in ("all", "orig", "reply", "day"):
        dens = _density(c, kind) if kind != "day" else 0
        times = sorted(pts(p["created_at"]) for p in c["posts"].values() if p.get("_q") == kind)
        for s, e in _open_windows(c, kind):
            d = dens
            if kind in ("all", "orig") and times:
                # local density: posts in the stretch just above this open window (already covered)
                look = max(dt.timedelta(days=1), e - s)
                n = sum(1 for t in times if e <= t < e + look)
                d = max(dens, n / look.total_seconds())
            wins.append([kind, s, e, d * (e - s).total_seconds()])
    # split the window with the most posts left until the batch is full
    while len(wins) < a.max:
        cand = [w for w in wins if w[0] in ("all", "orig") and (w[2] - w[1]).total_seconds() > 2 * 3600 and w[3] > PAGE]
        if not cand: break
        w = max(cand, key=lambda w: w[3]); wins.remove(w)
        mid = w[1] + (w[2] - w[1]) / 2
        wins += [[w[0], w[1], mid, w[3] / 2], [w[0], mid, w[2], w[3] / 2]]
    wins.sort(key=lambda w: -w[3]); wins = wins[:a.max]
    calls = [{"kind": k, "tool": "search_posts_all", "arguments": {
        "query": QUERIES[k].format(h=c["handle"]), "start_time": iso(s), "end_time": iso(e),
        "max_results": 10 if k == "day" else PAGE, "post.fields": FIELDS}} for k, s, e, _ in wins]
    c["pending"] = calls
    if calls: c["batches"].append({"t": iso(dt.datetime.now(UTC)), "n": len(calls)})
    save_cache(a.out, c)
    if a.calls: json.dump(calls, open(a.calls, "w"), indent=0)
    est_left = sum(max(1, w[3] / PAGE) for w in wins)
    print(json.dumps({"calls": len(calls), "file": a.calls, "done": not calls}) if a.calls else json.dumps(calls))

def _fits(call, data):
    # time only: X's is:reply also matches replies whose parent is gone (no referenced_tweets)
    s, e = pts(call["arguments"]["start_time"]), pts(call["arguments"]["end_time"])
    return all(s <= pts(p["created_at"]) < e for p in data)

def collect_ingest(a):
    """Ingest the results of the last batch. Pass the paths the tool returned, in call order
    ('none' for a call that errored). A result whose posts don't fit its call is re-matched
    to whichever pending call it does fit, so a slip in ordering can't corrupt coverage."""
    c = load_cache(a.out); calls = c["pending"]
    if len(a.files) != len(calls):
        sys.exit(f"expected {len(calls)} result paths in call order, got {len(a.files)}")
    res = [read_result(f) if f != "none" else None for f in a.files]
    used = set(); pairs = []
    datas = [[p for p in ((j or {}).get("data") or []) if isinstance(p, dict) and "id" in p and "created_at" in p] for j in res]
    for i, (call, j) in enumerate(zip(calls, res)):
        if j is None: continue
        meta = j.get("meta") or {}
        if _fits(call, datas[i]) and i not in used: pairs.append((call, datas[i], meta)); used.add(i); continue
        for k, other in enumerate(calls):        # re-match a slipped result
            if k not in used and datas[i] and _fits(other, datas[i]):
                pairs.append((other, datas[i], meta)); used.add(k); break
    ok = 0
    for call, data, meta in pairs:
        j_meta = lambda _c, _m=meta: _m
        ok += 1; k = call["kind"]; s, e = call["arguments"]["start_time"], call["arguments"]["end_time"]
        for p in data:
            q = k if k in ("orig", "reply", "all") else ("reply" if is_reply(p) else "orig")
            old = c["posts"].get(p["id"], {}).get("_q")
            c["posts"][p["id"]] = dict(trim(p), _q=old if old in ("orig", "reply") and k == "day" else q)
        if k == "day":
            c["daychecks"][str(post_day({"created_at": s}, ZoneInfo(c["tz"])))] = len(data)
            cov_s = s
        elif not data or not (j_meta(call) or {}).get("next_token"):
            cov_s = s                                   # empty page (or no token): window done
        else:
            # A page is always the newest posts of [oldest, end), but X often returns SHORT
            # pages (5-20 posts) with more posts still below them, so a short page is not
            # the end. Only an empty page closes a window.
            # The next query for this window ends (exclusive) at the oldest post's second.
            lo = min(pts(p["created_at"]) for p in data)
            cov_s = iso(max(pts(s), lo))
            if (pts(cov_s) - pts(s)).total_seconds() < 1: cov_s = s
            # short page with only a small stretch left below it: call the window done
            # (saves a confirm read per window; premature short pages show up on long spans)
            elif len(data) < PAGE and (pts(cov_s) - pts(s)).total_seconds() < SHORT_TAIL: cov_s = s
        c["covered"].setdefault(k, []).append([cov_s, e])
        c["covered"][k] = [[iso(x), iso(y)] for x, y in _merge([_iv(v) for v in c["covered"][k]])]
    c["reads"] += sum(1 for f in a.files if f != "none") + a.errors
    c["pending"] = []
    _maybe_daychecks(c); save_cache(a.out, c)
    open_n = {k: len(_open_windows(c, k)) for k in c["targets"]}
    print(json.dumps({"ingested": ok, "unmatched": len([j for j in res if j is not None]) - ok,
                      "reads": c["reads"], "posts": len(c["posts"]), "open": open_n,
                      "done": not any(open_n.values()) and not c.get("daychecks_pending")}))

def build_stats_cache(a):
    c = load_cache(a.cache); tz = ZoneInfo(c["tz"])
    start, end = (dt.date.fromisoformat(x) for x in c["span"])
    today = min(end, dt.datetime.now(tz).date())
    allp = [p for p in c["posts"].values() if start <= post_day(p, tz) <= end]
    elapsed = (end - start).days + 1
    if c["strategy"] == "full":
        a.raw = None
        posts = allp; by_day = collections.Counter(post_day(p, tz) for p in posts)
        topics, typ, rule, why = topics_and_type(posts)
        n_posts = len(posts); imps = sum(metric(p, "impression_count") for p in posts)
        best_pool = posts; extra = {}
    else:
        kind = lambda p: p.get("_q") if p.get("_q") in ("orig", "reply") else ("reply" if is_reply(p) else "orig")
        orig = [p for p in allp if kind(p) == "orig"]
        reps = [p for p in allp if kind(p) == "reply"]
        done_r = _merge([_iv(x) for x in c["covered"].get("reply", [])])
        sdays = sorted({post_day({"created_at": t[0]}, tz) for t in c["targets"].get("reply", [])
                        if any(s <= pts(t[0]) and pts(t[1]) <= e for s, e in done_r)})
        per_day = collections.Counter(post_day(p, tz) for p in reps)
        imp_day = collections.Counter()
        for p in reps: imp_day[post_day(p, tz)] += metric(p, "impression_count")
        k = max(1, len(sdays))
        mean_n = sum(per_day[d] for d in sdays) / k
        mean_imp = sum(imp_day[d] for d in sdays) / k
        sd = statistics.pstdev([per_day[d] for d in sdays]) if len(sdays) > 1 else 0
        est_reps = round(mean_n * elapsed); est_rimp = round(mean_imp * elapsed)
        n_posts = len(orig) + est_reps
        imps = sum(metric(p, "impression_count") for p in orig) + est_rimp
        by_day = collections.Counter(post_day(p, tz) for p in allp)
        for key, n in c["daychecks"].items():
            if n: by_day[dt.date.fromisoformat(key)] += n
        rs = est_reps / max(1, n_posts)
        topics, typ, rule, why = topics_and_type(orig, reply_share=rs)
        best_pool = orig
        extra = {"exact_originals": len(orig), "est_replies": est_reps, "reply_sample_days": len(sdays),
                 "reply_per_day": round(mean_n, 1), "reply_per_day_sd": round(sd, 1),
                 "est_reply_impressions": est_rimp,
                 "orig_impressions": sum(metric(p, "impression_count") for p in orig)}
    best_imp = max(best_pool, key=lambda p: metric(p, "impression_count"), default=None)
    origs = [p for p in best_pool if not is_reply(p)]
    best_like = max(origs or best_pool, key=lambda p: metric(p, "like_count"), default=None)
    st = {"mode": c["strategy"], "handle": c["handle"], "year": c["year"], "elapsed_days": elapsed,
          "span": c["span"], "impressions": imps, "posts": n_posts,
          "active_days": {"active": len(by_day), "elapsed": elapsed, "share": len(by_day) / elapsed},
          "streaks": daily_streaks(by_day, today), "reply_share": why["reply_share"],
          "topics": topics, "user_type": typ, "user_type_rule": rule, "user_type_why": why,
          "reads": c["reads"], **extra}
    if c["batches"]:
        st["minutes"] = round((pts(c["batches"][-1]["t"]) - pts(c["t0"])).total_seconds() / 60 + 1, 1)
        st["batches"] = len(c["batches"])
    if best_imp:
        st["best_post"] = post_metrics(best_imp); st["best_post"]["date"] = str(post_day(best_imp, tz))
    if best_like and best_imp and best_like["id"] != best_imp["id"]:
        st["best_liked_post"] = post_metrics(best_like); st["best_liked_post"]["date"] = str(post_day(best_like, tz))
    st["_sample_posts"] = allp
    return st


def main():
    a = parse_args(); os.makedirs(a.out, exist_ok=True)
    if a.cmd == "probe": return collect_probe(a)
    if a.cmd == "next": return collect_next(a)
    if a.cmd == "ingest": return collect_ingest(a)
    if a.cmd == "plan":
        pl = plan(a); json.dump(pl, open(os.path.join(a.out, "plan.json"), "w"), indent=1)
        print(f"{len(pl['days'])} {'day windows' if a.mode=='full' else 'sample days'}, {pl['elapsed_days']} days elapsed -> {a.out}/plan.json")
        for d in pl["days"][:5] + ([{"date": "..."}] if len(pl["days"]) > 6 else []) + pl["days"][-1:]:
            if d["date"] == "...":
                print("...")
            else:
                print(d["date"], d["weekday"], d.get("start_time", ""), d.get("end_time", ""))
        return
    if a.cache:
        st = build_stats_cache(a)
    elif a.mode == "full":
        st = build_stats_full(a)
    else:
        if not os.path.exists(os.path.join(a.out, "plan.json")):
            json.dump(plan(a), open(os.path.join(a.out, "plan.json"), "w"), indent=1)
        st = build_stats(a)
    sample_posts = st.pop("_sample_posts", [])
    write_ai_sample(a.out, sample_posts, st)
    ai, ai_path = find_ai(a)
    if ai:
        apply_ai(st, ai[0], ai[1], ai_path)
    else:
        st["topics_source"] = "lexicon"
    json.dump(st, open(os.path.join(a.out, "stats.json"), "w"), indent=1, default=str)
    if not a.profile:
        sys.exit("build needs --profile")
    prof = json.load(open(a.profile)); png = render(a, st, prof)
    keys = ("mode", "posts", "impressions", "streaks", "topics", "user_type", "user_type_rule",
            "topics_source", "best_post", "best_liked_post", "reply_share")
    print(json.dumps({k: st[k] for k in keys if k in st}, indent=1, default=str)); print(png)

if __name__ == "__main__":
    main()
