#!/usr/bin/env python3
"""X Wrapped card generator.

Works for any X handle. It never talks to X itself: Grok Bot's built-in X reads (the `x`
tools) fetch the data, this script plans which days to sample and turns the saved results
into numbers and a 1080x1620 PNG card.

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
Topics are scored with fixed lexicons (a post may match more than one). A theme is kept if
it covers at least 2% of all posts or 7% of original (non-reply) posts. The card shows
the top 2 or 3 remaining themes, dropping a lower theme when more than 70% of its posts
already sit in a higher-ranked theme. If a repeated product/brand token (see below) is
in at least 40% of a theme's posts, its name is folded into that theme (e.g. "AGNT & agents").

User type is exactly one of: Art, Founder, Educator, Reply Guy, Smart, Creator.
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
import argparse, base64, collections, datetime as dt, glob, html, io, json, math, os, re, shutil, statistics, subprocess, sys, urllib.request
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
    ap.add_argument("cmd", choices=["plan", "build"])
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

def topics_and_type(posts):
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
    full = st.get("mode") == "full"
    if full:
        imp_s = compact_imp(st["impressions"])
        posts_s = f'{st["posts"]:,}'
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

def main():
    a = parse_args(); os.makedirs(a.out, exist_ok=True)
    if a.cmd == "plan":
        pl = plan(a); json.dump(pl, open(os.path.join(a.out, "plan.json"), "w"), indent=1)
        print(f"{len(pl['days'])} {'day windows' if a.mode=='full' else 'sample days'}, {pl['elapsed_days']} days elapsed -> {a.out}/plan.json")
        for d in pl["days"][:5] + ([{"date": "..."}] if len(pl["days"]) > 6 else []) + pl["days"][-1:]:
            if d["date"] == "...":
                print("...")
            else:
                print(d["date"], d["weekday"], d.get("start_time", ""), d.get("end_time", ""))
        return
    if a.mode == "full":
        st = build_stats_full(a)
    else:
        if not os.path.exists(os.path.join(a.out, "plan.json")):
            json.dump(plan(a), open(os.path.join(a.out, "plan.json"), "w"), indent=1)
        st = build_stats(a)
    json.dump(st, open(os.path.join(a.out, "stats.json"), "w"), indent=1, default=str)
    if not a.profile:
        sys.exit("build needs --profile")
    prof = json.load(open(a.profile)); png = render(a, st, prof)
    keys = ("mode", "posts", "impressions", "streaks", "topics", "user_type", "user_type_rule",
            "best_post", "best_liked_post", "reply_share")
    print(json.dumps({k: st[k] for k in keys if k in st}, indent=1, default=str)); print(png)

if __name__ == "__main__":
    main()
