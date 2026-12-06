# x-wrapped

A shareable "My 2026 on X, wrapped" card (1080x1620 PNG) for any X account, built from public X data. Our own layout, not affiliated with X.

## The easy way: tag @bot (Grok Bot)
1. Install this skill on your own Grok Bot: tell your bot **"use github.com/tut9492/x-wrapped"** (it reads `SKILL.md`).
2. On X, tag the bot account and say **"show me my X wrapped"**. Grok Bot forwards the tag to your main bot ([how tagging works](https://docs.grok.com/grok-bot/tag-on-x)).
3. Your bot pulls your public posts with Grok Bot's built-in X reads, runs `wrapped.py`, and sends the PNG in your chat. Nothing is posted for you.

Your bot needs the skill installed first; without it the tag does nothing special.

## Manual use
Needs python3 (stdlib; Pillow optional) and google-chrome or chromium. The script never talks to X: it plans the reads, you run them with Grok Bot's `x` tools (or any client that returns the same JSON), and it ingests the saved results.

```
python3 wrapped.py probe  HANDLE --profile profile.json --recent recent.txt --year 2026 --tz America/Toronto --out runs/HANDLE
python3 wrapped.py next   HANDLE --out runs/HANDLE --calls runs/HANDLE/calls.json   # up to 28 search_posts_all calls
#   ...run all of them in parallel, saving each result to a file...
python3 wrapped.py ingest HANDLE result1.txt result2.txt ... --out runs/HANDLE      # paths in call order, 'none' for errors
#   repeat next/ingest until ingest prints "done": true
python3 wrapped.py build  HANDLE --cache runs/HANDLE --profile profile.json --out runs/HANDLE
# writes sample.json; if you add ai.json (2-3 topic chips + one user type) and re-run, the card uses those picks
```

- `probe` picks the strategy: **full** (every post, exact) under ~5,000 posts a year, **tiered** above that (originals exact, replies sampled on two days a month, exact streaks from one read per day without an original).
- Big windows split to 28 parallel reads per batch; cost is about posts/25 plus one confirm read per window. `runs/HANDLE/cache.json` is a per-handle cache, so a re-run only reads new days.
- Benchmarks (Dec 2026): a light account (~400 posts/yr) took 63 reads / ~3 min (the old day-by-day method needed ~340 reads); a heavy account (~11k posts/yr) took ~146 reads / ~6 min tiered (posts −12%, impressions −0.2%, streaks and best post exact) vs 508 reads / 25 min before.
- The legacy `plan` / `build --raw` (sample and day-by-day full) commands still work.
- Topics and type: the bot reads `sample.json` and writes `ai.json` (2–3 short chips and one of Creator, Smart, Reply Guy, Art, Founder, Educator). If `ai.json` is missing or invalid, `wrapped.py` falls back to its fixed lexicons.

X limits reads to 30 a minute and 1,000 a day; don't loop retries. Output: `stats.json`, `card.html`, `<handle>-x-wrapped-<year>.png` (1080×1620). The card design in `wrapped.py` is fixed; the footer always reads “by tut™ and Grok Bot”.

## License
MIT
