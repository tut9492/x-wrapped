# x-wrapped

A shareable "My 2026 on X, wrapped" card (1080x1620 PNG) for any X account, built from public X data. Our own layout, not affiliated with X.

## The easy way: tag @bot (Grok Bot)
1. Install this skill on your own Grok Bot: tell your bot **"use github.com/tut9492/x-wrapped"** (it reads `SKILL.md`).
2. On X, tag the bot account and say **"show me my X wrapped"**. Grok Bot forwards the tag to your main bot ([how tagging works](https://docs.grok.com/grok-bot/tag-on-x)).
3. Your bot pulls your public posts with Grok Bot's built-in X reads, runs `wrapped.py`, and sends the PNG in your chat. Nothing is posted for you.

Your bot needs the skill installed first; without it the tag does nothing special.

## Manual use
Needs python3 (stdlib only) and google-chrome or chromium. The script never talks to X: you save `search_posts_all` results (`from:HANDLE`, one window per day, fields `created_at,public_metrics,text,referenced_tweets,entities,in_reply_to_user_id`) to a folder, plus the profile JSON from `get_users_by_username` (include `profile_image_url,public_metrics,name`).

```
python3 wrapped.py plan  HANDLE --year 2026 --tz America/Toronto --out runs/HANDLE            # sample mode: ~48 day windows
python3 wrapped.py build HANDLE --raw runs/HANDLE/raw --profile runs/HANDLE/profile.json --year 2026 --tz America/Toronto --out runs/HANDLE

python3 wrapped.py plan  HANDLE --mode full ...   # one window per day; page each until an empty page
python3 wrapped.py build HANDLE --mode full ...   # exact numbers
```

- **sample** (default): estimates impressions and posts from sampled days, marked `~`. About 100-200 reads. Use for heavy posters. Streaks are omitted (a true streak needs every day).
- **full**: exact impressions, posts, longest and current streaks, and the true best post by impressions. Costs roughly one read per 25 posts. Use for light posters.
- Both modes also derive **topics** (top 2–3 keyword themes) and **type** (Art, Founder, Educator, Reply Guy, Smart, or Creator) from the same reproducible rules in `wrapped.py`.

X limits reads to 30 a minute and 1,000 a day; don't loop retries. Output: `stats.json`, `card.html`, `<handle>-x-wrapped-<year>.png` (1080×1620). The card design in `wrapped.py` is fixed; the footer always reads “by tut™ and Grok Bot”.

## License
MIT
