#!/usr/bin/env python3
"""X Wrapped card generator.

Works for any X handle. It never talks to X itself: Grok Bot's built-in X reads (the `x`
tools) fetch the data, this script plans which days to sample and turns the saved results
into numbers and a 1080x1350 PNG card.

  wrapped.py plan  HANDLE [--year 2026] [--tz America/Toronto] [--days 48] [--start YYYY-MM-DD] [--end YYYY-MM-DD] --out DIR
      Writes DIR/plan.json: one 1-day search window per sampled day (weekdays balanced).
  wrapped.py build HANDLE --raw DIR_OF_RESULT_FILES --profile PROFILE.json --out DIR [same --year/--tz/--days/--start/--end]
      Reads every saved search_posts_all result in --raw (any file containing a JSON object with data[]),
      computes the stats, writes DIR/stats.json, DIR/card.html and DIR/<handle>-x-wrapped-<year>.png.

Needs only python3 (stdlib) and google-chrome / chromium for the PNG.
"""
import argparse, base64, collections, datetime as dt, glob, html, json, math, os, re, shutil, statistics, subprocess, sys, urllib.request
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc
STOP = set("""a about above after again all also am an and any are aren't as at be because been before being below between both but by can can't cannot could couldn't did didn't do does doesn't doing don't down during each few for from further get got had hadn't has hasn't have haven't having he her here hers him his how i i'd i'll i'm i've if in into is isn't it it's its just let's like me more most my no nor not now of off on once one only or other our out over own really same she should so some such than that that's the their them then there these they this those through to too under until up us very was wasn't we were weren't what when where which while who whom why will with won't would you your yours yourself im ive dont cant its thats youre theyre lol yeah yes ok okay lmao gonna going get got thing things know think see say said make much even still way back good new""".split())

def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["plan", "build"])
    ap.add_argument("--mode", choices=["sample", "full"], default="sample", help="sample (default): estimate from sampled days; full: exact numbers from every post in --raw")
    ap.add_argument("handle")
    ap.add_argument("--year", type=int, default=dt.date.today().year)
    ap.add_argument("--tz", default="America/Toronto")
    ap.add_argument("--days", type=int, default=48, help="max days to sample")
    ap.add_argument("--start"); ap.add_argument("--end")
    ap.add_argument("--raw"); ap.add_argument("--profile")
    ap.add_argument("--out", default=".")
    ap.add_argument("--chrome")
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
    n = total if a.mode == "full" else min(a.days, weeks)  # full mode: every day is a window (page each until empty)
    days = []
    for i in range(n):
        if a.mode == "full": d = start + dt.timedelta(days=i)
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

# ---------- data ----------
def load_posts(raw_dir):
    posts = {}
    for f in sorted(glob.glob(os.path.join(raw_dir, "*"))):
        try: t = open(f, encoding="utf-8", errors="replace").read()
        except Exception: continue
        i = t.find('{"')
        if i < 0: continue
        try: j, _ = json.JSONDecoder(strict=False).raw_decode(t[i:])
        except Exception: continue  # truncation stubs / non-JSON
        for p in j.get("data", []) if isinstance(j, dict) else []:
            if "id" in p and "created_at" in p: posts[p["id"]] = p
    return posts

def full_text(p):
    return (p.get("note_tweet") or {}).get("text") or p.get("text", "")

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

def compact(n):
    n = float(n)
    if n >= 1e6: v, s = n / 1e6, "M"
    elif n >= 1e3: v, s = n / 1e3, "K"
    else: return f"{round(n/10)*10:,.0f}" if n >= 100 else f"{n:.0f}"
    return (f"{v:.1f}" if v < 100 else f"{v:.0f}").rstrip("0").rstrip(".") + s

def build_stats(a):
    tz = ZoneInfo(a.tz)
    pl = json.load(open(os.path.join(a.out, "plan.json")))
    sample = {d["date"]: d for d in pl["days"]}
    elapsed = pl["elapsed_days"]
    posts = load_posts(a.raw)
    by_day = collections.defaultdict(list)
    for p in posts.values():
        d = dt.datetime.fromisoformat(p["created_at"].replace("Z", "+00:00")).astimezone(tz).date()
        if str(d) in sample: by_day[str(d)].append(p)
    n = len(sample)
    counts = [len(by_day.get(d, [])) for d in sample]
    def metric(p, k): return (p.get("public_metrics") or {}).get(k, 0) or 0
    per_day = lambda f: [sum(f(p) for p in by_day.get(d, [])) for d in sample]
    def est(vals):
        m = statistics.mean(vals); sd = statistics.pstdev(vals) if len(vals) > 1 else 0
        se = sd / math.sqrt(len(vals)) * elapsed
        return {"estimate": m * elapsed, "se": se, "sample_total": sum(vals), "per_day": m}
    st = {"handle": pl["handle"], "year": a.year, "sampled_days": n, "elapsed_days": elapsed,
          "sampled_posts": len(posts) if False else sum(counts)}
    st["posts"] = est(counts)
    st["likes"] = est(per_day(lambda p: metric(p, "like_count")))
    st["views"] = est(per_day(lambda p: metric(p, "impression_count")))
    active = sum(1 for c in counts if c > 0)
    st["active_days"] = {"sampled_active": active, "sampled": n, "share": active / n}
    # weekday
    wd = collections.defaultdict(list)
    for d, c in zip(sample, counts): wd[sample[d]["weekday"]].append(c)
    names = {"Mon": "Mondays", "Tue": "Tuesdays", "Wed": "Wednesdays", "Thu": "Thursdays", "Fri": "Fridays", "Sat": "Saturdays", "Sun": "Sundays"}
    wmean = {k: statistics.mean(v) for k, v in wd.items()}
    best = max(wmean, key=wmean.get)
    st["busiest_weekday"] = {"name": names[best], "mean_posts": wmean[best], "all": wmean}
    # replies, words, accounts
    allp = [p for d in by_day for p in by_day[d]]
    def is_reply(p): return any(r.get("type") == "replied_to" for r in p.get("referenced_tweets", []) or [])
    replies = [p for p in allp if is_reply(p)]
    st["reply_share"] = len(replies) / max(1, len(allp))
    words = collections.Counter(w for p in allp for w in tokens(full_text(p)))
    st["top_words"] = words.most_common(10)
    mentions = collections.Counter()
    for p in replies:
        m = re.match(r"\s*@(\w+)", p.get("text", ""))
        if m and m.group(1).lower() != pl["handle"].lower(): mentions[m.group(1)] += 1
    st["most_replied"] = mentions.most_common(5)
    orig = [p for p in allp if not is_reply(p)]
    top = max(orig or allp, key=lambda p: metric(p, "like_count"), default=None)
    if top: st["top_sampled_post"] = {"id": top["id"], "likes": metric(top, "like_count"), "views": metric(top, "impression_count"), "text": full_text(top)[:200], "created_at": top["created_at"]}
    P, R = st["posts"]["per_day"], st["reply_share"]
    st["persona"] = ("REPLY MACHINE" if P >= 20 and R >= .7 else "NEVER LOGS OFF" if P >= 20 else
                     "COMMENT SECTION LEGEND" if R >= .7 and P >= 5 else "MAIN CHARACTER" if R < .3 and P >= 2 else
                     "SELECTIVE POSTER" if P < 2 else "STEADY SIGNAL")
    return st

def build_stats_full(a):
    """Exact stats from every post found in --raw (all days of the span fetched)."""
    tz = ZoneInfo(a.tz); start, end = span(a, tz)
    handle = a.handle.lstrip("@")
    posts = load_posts(a.raw)
    allp, by_day = [], collections.Counter()
    for p in posts.values():
        d = dt.datetime.fromisoformat(p["created_at"].replace("Z", "+00:00")).astimezone(tz).date()
        if start <= d <= end:
            allp.append(p); by_day[d] += 1
    def metric(p, k): return (p.get("public_metrics") or {}).get(k, 0) or 0
    def is_reply(p): return any(r.get("type") == "replied_to" for r in p.get("referenced_tweets", []) or [])
    elapsed = (end - start).days + 1
    # longest run of consecutive days with at least one post
    best_run = run = 0; best_end = None; prev = None
    for d in sorted(by_day):
        run = run + 1 if prev and (d - prev).days == 1 else 1
        if run > best_run: best_run, best_end = run, d
        prev = d
    busiest = max(by_day.items(), key=lambda kv: kv[1]) if by_day else (None, 0)
    replies = [p for p in allp if is_reply(p)]
    words = collections.Counter(w for p in allp for w in tokens(full_text(p)))
    mentions = collections.Counter()
    for p in replies:
        m = re.match(r"\s*@(\w+)", p.get("text", ""))
        if m and m.group(1).lower() != handle.lower(): mentions[m.group(1)] += 1
    orig = [p for p in allp if not is_reply(p)]
    top = max(orig or allp, key=lambda p: metric(p, "like_count"), default=None)
    st = {"mode": "full", "handle": handle, "year": a.year, "elapsed_days": elapsed, "span": [str(start), str(end)],
          "posts": len(allp), "likes": sum(metric(p, "like_count") for p in allp),
          "views": sum(metric(p, "impression_count") for p in allp),
          "active_days": {"active": len(by_day), "elapsed": elapsed, "share": len(by_day) / elapsed},
          "longest_streak": {"days": best_run, "ends": str(best_end)},
          "busiest_day": {"date": str(busiest[0]), "posts": busiest[1]},
          "reply_share": len(replies) / max(1, len(allp)), "top_words": words.most_common(10),
          "most_replied": mentions.most_common(5)}
    if top: st["top_post"] = {"id": top["id"], "likes": metric(top, "like_count"), "views": metric(top, "impression_count"), "text": full_text(top)[:200], "created_at": top["created_at"]}
    P, R = len(allp) / elapsed, st["reply_share"]
    st["persona"] = ("REPLY MACHINE" if P >= 20 and R >= .7 else "NEVER LOGS OFF" if P >= 20 else
                     "COMMENT SECTION LEGEND" if R >= .7 and P >= 5 else "MAIN CHARACTER" if R < .3 and P >= 2 else
                     "SELECTIVE POSTER" if P < 2 else "STEADY SIGNAL")
    return st

# ---------- card ----------
def avatar_data(url):
    if not url: return None
    url = url.replace("_normal", "_400x400")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        b = urllib.request.urlopen(req, timeout=20).read()
        return "data:image/jpeg;base64," + base64.b64encode(b).decode()
    except Exception as e:
        print("avatar fetch failed:", e, file=sys.stderr); return None

CARD = r"""<!doctype html><meta charset="utf-8"><style>
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:1080px;height:1350px;overflow:hidden}
body{font-family:'Archivo','Inter','Helvetica Neue',Arial,sans-serif;position:relative;background:#120a2b;color:#fff}
.bg{position:absolute;inset:-200px;background:
 radial-gradient(closest-side at 15% 16%,#9a3dff 0,rgba(154,61,255,.0) 80%),
 radial-gradient(closest-side at 88% 10%,#19f0b0 0,rgba(25,240,176,0) 72%),
 radial-gradient(closest-side at 70% 38%,#2f6bff 0,rgba(47,107,255,0) 75%),
 radial-gradient(closest-side at 8% 52%,#19d9a0 0,rgba(25,217,160,0) 70%),
 radial-gradient(closest-side at 45% 22%,#c21fff 0,rgba(194,31,255,0) 60%),
 radial-gradient(closest-side at 62% 92%,#8a2be2 0,rgba(138,43,226,0) 75%),#160a38;filter:url(#swirl) blur(3px) saturate(1.25)}
.grain{position:absolute;inset:0;opacity:.18;mix-blend-mode:overlay;filter:url(#noise)}
.wrap{position:relative;padding:58px 56px 0}
.pill{display:inline-block;background:#000;color:#fff;font-weight:800;letter-spacing:.14em;font-size:27px;padding:15px 34px;border-radius:99px}
h1{margin-top:30px;font-style:italic;font-weight:900;font-stretch:112%;font-size:118px;line-height:.93;letter-spacing:-.02em;text-transform:uppercase}
h1 span{color:#b6ff2e;display:block}
.panel{position:absolute;left:44px;right:44px;top:408px;bottom:40px;background:#f6f0e1;border-radius:56px;color:#0b0b0b;padding:34px 46px 26px;display:flex;flex-direction:column;box-shadow:0 30px 80px rgba(0,0,0,.35)}
.who{display:flex;align-items:center;gap:26px}
.av{width:104px;height:104px;border-radius:50%;object-fit:cover;background:#ddd;border:5px solid #000;display:flex;align-items:center;justify-content:center;font-weight:900;font-size:56px;color:#000}
.nm{font-weight:900;font-size:50px;line-height:1.05;letter-spacing:-.01em}
.hd{font-weight:600;font-size:30px;color:#555;margin-top:4px}
.persona{margin-top:20px;font-weight:900;font-stretch:112%;font-size:__PSIZE__px;line-height:.98;letter-spacing:-.015em;text-transform:uppercase}
.grid{margin-top:22px;display:grid;grid-template-columns:1fr 1fr;gap:20px 30px}
.lb{font-weight:700;font-size:22px;letter-spacing:.12em;color:#8a8577;text-transform:uppercase}
.v{font-style:italic;font-weight:900;font-stretch:108%;font-size:62px;line-height:1.02;letter-spacing:-.02em;margin-top:2px;white-space:nowrap}
.top{margin-top:24px;border-top:3px solid #0b0b0b;padding-top:20px}
.top .t{font-weight:700;font-size:28px;line-height:1.2;margin-top:6px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.top .m{font-weight:800;font-size:22px;color:#555;margin-top:6px}
.badges{margin-top:auto;padding-top:14px;display:flex;gap:16px;flex-wrap:wrap}
.b{background:#b6ff2e;color:#000;border-radius:99px;padding:12px 26px;font-weight:800;font-size:23px;letter-spacing:.06em;text-transform:uppercase}
.b em{font-style:normal;font-weight:600;opacity:.65;margin-right:10px}
.foot{margin-top:16px;font-size:18px;font-weight:600;color:#8a8577;letter-spacing:.04em;display:flex;justify-content:space-between}
</style>
<svg width="0" height="0"><filter id="swirl" x="-20%" y="-20%" width="140%" height="140%"><feTurbulence type="fractalNoise" baseFrequency="0.0028 0.0045" numOctaves="3" seed="__SEED__"/><feDisplacementMap in="SourceGraphic" scale="520"/></filter>
<filter id="noise"><feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2"/><feColorMatrix type="saturate" values="0"/></filter></svg>
<div class="bg"></div><div class="grain" style="background:#888"></div>
<div class="wrap"><div class="pill">X WRAPPED __YEAR__</div>
<h1>My __YEAR__ on X,<span>wrapped.</span></h1></div>
<div class="panel">
 <div class="who">__AVATAR__<div><div class="nm">__NAME__</div><div class="hd">@__HANDLE__ · __FOLLOWERS__</div></div></div>
 <div class="persona">__PERSONA__</div>
 <div class="grid">__CELLS__</div>
 __TOP__
 <div class="badges">__BADGES__</div>
 <div class="foot"><span>__NOTE__</span><span>made with Grok Bot</span></div>
</div></html>"""

def render(a, st, prof):
    u = prof["data"]; name = u.get("name") or st["handle"]
    av = avatar_data(u.get("profile_image_url"))
    avatar = f'<img class="av" src="{av}">' if av else f'<div class="av">{html.escape(name[:1].upper())}</div>'
    followers = (u.get("public_metrics") or {}).get("followers_count")
    full = st.get("mode") == "full"
    ap = (lambda k: compact(st[k])) if full else (lambda k: "~" + compact(st[k]["estimate"]))
    word = st["top_words"][0][0] if st["top_words"] else "-"
    if full:
        bd = dt.date.fromisoformat(st["busiest_day"]["date"])
        cells = [("Posts", f'{st["posts"]:,}'), ("Views", ap("views")), ("Likes", ap("likes")),
                 ("Longest streak", "%d days" % st["longest_streak"]["days"]),
                 ("Busiest day", f'{bd.strftime("%b")} {bd.day}'), ("Top word", html.escape(word))]
    else: cells = [("Posts", ap("posts")), ("Views", ap("views")), ("Likes", ap("likes")),
             ("Days posted", "~%d%%" % round(st["active_days"]["share"] * 100)),
             ("Busiest day", st["busiest_weekday"]["name"]), ("Top word", html.escape(word))]
    cells_html = "".join(f'<div><div class="lb">{l}</div><div class="v">{v}</div></div>' for l, v in cells)
    badges = [f'<span class="b"><em>REPLIES</em>{"" if full else "~"}{round(st["reply_share"]*100)}% of posts</span>']
    if st["most_replied"]: badges.append(f'<span class="b"><em>MOST REPLIED TO</em>@{html.escape(st["most_replied"][0][0])}</span>')
    tp = st.get("top_post") if full else st.get("top_sampled_post"); top_html = ""
    if tp:
        txt = re.sub(r"\s+", " ", re.sub(r"https?://\S+", "", html.unescape(tp["text"]))).strip() or "(media post)"
        top_html = (f'<div class="top"><div class="lb">{"Best post of the year" if full else "Best post we sampled"}</div><div class="t">&ldquo;{html.escape(txt)}&rdquo;</div>'
                    f'<div class="m">{tp["likes"]:,} likes &middot; {tp["views"]:,} views</div></div>')
    note = (f'{st["posts"]:,} posts counted · {st["span"][0]} to {st["span"][1]}' if full else f'Estimated from {st["sampled_days"]} sampled days · {st["year"]}')
    pers = st["persona"]; psize = 78 if len(pers) <= 14 else 66 if len(pers) <= 18 else 54
    h = (CARD.replace("__PSIZE__", str(psize)).replace("__SEED__", str(sum(map(ord, st["handle"])) % 90 + 1))
         .replace("__YEAR__", str(st["year"])).replace("__AVATAR__", avatar).replace("__NAME__", html.escape(name))
         .replace("__HANDLE__", html.escape(st["handle"])).replace("__FOLLOWERS__", (compact(followers) + " followers") if followers else "")
         .replace("__PERSONA__", html.escape(pers)).replace("__CELLS__", cells_html).replace("__TOP__", top_html).replace("__BADGES__", "".join(badges)).replace("__NOTE__", note))
    hp = os.path.join(a.out, "card.html"); open(hp, "w").write(h)
    png = os.path.join(a.out, f'{st["handle"]}-x-wrapped-{st["year"]}.png')
    chrome = a.chrome or next((c for c in ("google-chrome", "chromium", "chromium-browser", "chrome") if shutil.which(c)), None)
    if not chrome: sys.exit("no chrome/chromium found; open card.html at 1080x1350 and screenshot it")
    subprocess.run([chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                    "--window-size=1080,1350", "--virtual-time-budget=3000", f"--screenshot={png}", "file://" + os.path.abspath(hp)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return png

def main():
    a = parse_args(); os.makedirs(a.out, exist_ok=True)
    if a.cmd == "plan":
        pl = plan(a); json.dump(pl, open(os.path.join(a.out, "plan.json"), "w"), indent=1)
        print(f"{len(pl['days'])} sample days, {pl['elapsed_days']} days elapsed -> {a.out}/plan.json")
        for d in pl["days"]: print(d["date"], d["weekday"], d["start_time"], d["end_time"])
    else:
        if a.mode == "full": st = build_stats_full(a)
        else:
            if not os.path.exists(os.path.join(a.out, "plan.json")): json.dump(plan(a), open(os.path.join(a.out, "plan.json"), "w"), indent=1)
            st = build_stats(a)
        json.dump(st, open(os.path.join(a.out, "stats.json"), "w"), indent=1, default=str)
        prof = json.load(open(a.profile)); png = render(a, st, prof)
        print(json.dumps({k: st[k] for k in ("posts", "likes", "views", "active_days", "longest_streak", "busiest_day", "busiest_weekday", "reply_share", "persona", "top_words", "most_replied") if k in st}, indent=1, default=str)); print(png)
main()
