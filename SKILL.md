---
name: x-wrapped
description: When the user (or an @bot tag on X) asks for "my X wrapped", a year-in-review card, or X stats for the year, build a shareable 1080x1620 "X Wrapped" PNG card from public X data and send it in chat.
---

# X Wrapped card

Goal: someone tags @bot on X with "show me my X wrapped" (Grok Bot forwards the tag to their own main bot, see https://docs.grok.com/grok-bot/tag-on-x), or just asks their bot for it. You reply in their chat with a bold, shareable PNG card. Nothing is posted anywhere.

## Whose card
- Tagged-on-X request: the requester is the handle of the post author. Use that handle. Do not build it for someone else unless the owner types another handle.
- Asked in the owner's own chat: use the owner's connected X handle (`get_users_me`) unless they name one.
- Protected, suspended or empty accounts: say so and stop.

## Rules
- Use only Grok Bot's built-in public X reads (the `x` tools). Never ask for or use a token, never call api.x.com yourself.
- Never redesign the card or generate a replacement image. The template in wrapped.py is fixed.
- Never invent a number. Everything on the card is computed from the data you pulled, and anything estimated carries a "~". No follower or view "ranks": X gives no data for them.
- Posting the card to X is a separate step. Only do it if the owner asks, through the normal create_posts draft card.
- Limits: 30 X reads a minute and 1,000 a day, at most 25 posts per read. Cost is about posts/25 plus one confirm read per window: a light poster (~400 posts/year) is ~60 reads; a heavy poster on the tiered strategy is ~150. Never retry in a loop. If a call hits the per-minute limit, wait for the reset it names.

## Steps (fast collector)
The script plans every read; you just fire them in parallel and hand back the files. Do not plan windows yourself.

1. Get the generator. `git clone https://github.com/tut9492/x-wrapped ~/x-wrapped` once (or `git -C ~/x-wrapped pull`). No git: fetch `https://raw.githubusercontent.com/tut9492/x-wrapped/main/wrapped.py` and `gradient.png`. Needs python3 (Pillow optional) and google-chrome or chromium. Work in `~/x-wrapped/runs/<handle>/` (not a folder named dist, build or out). Keep that folder: it is the per-handle **cache**.
2. Probe (2 reads, same tool block): `get_users_by_username` with `user.fields=created_at,description,profile_image_url,public_metrics,verified,name,username` (save the JSON as `profile.json`), and `search_posts_all` with `query` `from:<handle>`, no time window, `max_results` 25, `post.fields` `created_at,public_metrics,text,referenced_tweets,in_reply_to_user_id,note_tweet` (write_to_file true). Then:
   `python3 wrapped.py probe <handle> --profile runs/<handle>/profile.json --recent <that result file> --year 2026 --tz <owner tz> --out runs/<handle>`
   It estimates the year's volume (max of lifetime rate and the recent page's rate) and picks the strategy: **full** (exact, every post) under about 5,000 posts/year, otherwise **tiered**. Override with `--strategy full|tiered` only if the owner asks.
3. Loop until done:
   - `python3 wrapped.py next <handle> --out runs/<handle> --calls runs/<handle>/calls.json` writes up to 28 calls.
   - **Fire every call in that file in ONE tool block, in parallel** (`search_posts_all`, the exact `arguments` given, write_to_file true). Never one call per step.
   - `python3 wrapped.py ingest <handle> <path1> <path2> ... --out runs/<handle>` with the result paths **exactly as the tool returned them, in call order**. Use `none` for a call that came back as an error (add `--errors N` for errors that still cost a read, e.g. invalid request). Do not pick files with `ls`: one result can create two files (a truncation note plus the full text); `ingest` follows the note itself.
   - Repeat while `ingest` prints `"done": false`. Keep each block at or under 28 calls; if the minute's reads run out, wait for the reset the error names.
4. Build: `python3 wrapped.py build <handle> --cache runs/<handle> --profile runs/<handle>/profile.json --out runs/<handle>`. Writes `stats.json`, `sample.json`, `card.html` and `<handle>-x-wrapped-2026.png` (1080x1620). `stats.json` includes `reads`, `minutes` and the strategy. `sample.json` is a compact sample of about 60–80 top original posts by impressions plus a few random ones, with text, metrics, reply share and posting stats. This step uses no new X reads.
5. Pick topics and type yourself from that sample (no extra X reads). Open `runs/<handle>/sample.json`, follow **How to pick topics and type** below, and write `runs/<handle>/ai.json` as:
   `{"topics": ["Chip One", "Chip Two"], "user_type": "Founder"}`
   (`topics` is 2 or 3 chips; `user_type` is exactly one allowed type). Then re-run the same `build` command so the card uses your picks. If `ai.json` is missing or invalid, the card keeps the old lexicon fallback (often a poor fit outside crypto/NFTs). `stats.json` records `topics_source` as `ai` or `lexicon`.
6. Look at the PNG before sending it (no overlap or cut-off text, avatar loaded).
7. Reply in chat with the PNG plus a few short lines. Full: exact counts. Tiered: posts and impressions are estimates (~, replies sampled), streaks and best post are exact; topics and type are your picks (or the lexicon fallback). Offer, don't do: a caption, or an exact full count for a heavy poster (~1 read per 25 posts, often half the daily limit).
8. Sharing: X's create_posts draft holds text only, so a call with media.media_ids is refused and nothing is drafted. Don't try. Send the PNG in chat plus an `https://x.com/intent/post?text=<url-encoded caption>` link, and tell them to open it, attach the saved PNG in X, and post. Say it up front.

Timing: tell them at the start that it takes a few minutes (about 3 for a light poster; a heavy poster's first run can take 5 or more, and re-runs are faster from the cache).

Re-runs: run `probe` again with the same `--out`; only the stretch since the last run is fetched (plus day checks). Delete the folder to start over.

### How the collector works (why it is fast)
- **Big windows + parallel batches.** One window for the whole span, split in half by expected posts until there are 28 live windows; each batch is 28 parallel reads. Reads come to about posts/25, not one window per day.
- **No next_token.** After each page, the window's end moves down to the oldest post returned (a page is always the newest posts of its window). X often returns **short pages (5-20 posts) that are not the end**, and every page carries a next_token, even an empty one. So a window closes only on an empty page, or on a short page with under 6 hours left below it. Results are matched to calls by time, so a misordered file cannot corrupt coverage.
- **Tiered (heavy posters).** Originals and reposts exactly (`from:<handle> -is:reply`): best post and original impressions. Replies (`is:reply`) are counted on two whole days a month and scaled up (stratified mean). Then one 10-result read on every day that had no original gives exact streaks (a day counts if any post exists). Topics and type are chosen from a sample of those originals after the reads are done (see below).
- **Cache.** `runs/<handle>/cache.json` keeps posts and covered intervals per query, so re-runs only read new days.
- `get_users_posts` is not used: it is also capped at 25 per read and the timeline only reaches the ~3,200 newest posts. `until_id` cannot be combined with `start_time` (invalid request, still costs a read). Archive-wide counts do not exist (`get_posts_counts_recent` covers 7 days only).

Legacy: `plan` / `build --raw` (sample and day-by-day full modes) still work but are slower and are no longer the recommended path.

## What each number is
| Card item | How it is computed | Exact? |
|---|---|---|
| Impressions | sum of `impression_count` (full); tiered: exact originals + replies estimated from the sampled days; legacy sample: mean per sampled day × days elapsed. Shown compact on the card (e.g. 9.0m). X may report 0 for very old posts | full: exact from returned fields; sample: ~ |
| Posts | count of all posts in the span, including replies and reposts (full); tiered: exact originals + estimated replies | full: exact; tiered/sample: ~ |
| Longest streak | longest run of consecutive local-timezone days with at least one post, with start and end dates | full and tiered: exact |
| Current streak | consecutive posting days ending today (0 if they have not posted today) | full and tiered: exact |
| Days posted | sample mode only: share of sampled days with at least one post | ~ |
| Topics | 2 or 3 short chips you pick after reading `sample.json` (1–3 words, title case, specific to this person). If `ai.json` is missing or invalid, the script falls back to fixed keyword lexicons (AI agents, NFTs & art, Trading) | derived (your pick, or lexicon fallback) |
| Type | exactly one of Art, Founder, Educator, Reply Guy, Smart, Creator, picked from the sample and the guidance below. Lexicon fallback if `ai.json` is missing or invalid | derived (your pick, or lexicon fallback) |
| Best post | the post with the highest `impression_count` (snippet + impressions, likes, reposts, replies, quotes). If a different non-reply post leads in likes, the card says so and shows that post's likes and impressions | full: all posts; tiered: all originals (a reply is almost never the top post); legacy sample: sampled days |
| Followers | not shown on the card. `public_metrics.followers_count` is still in the profile if you need it in chat | exact |

`stats.json` also holds reply share, `topics_source` (`ai` or `lexicon`), the type rule that fired (or "AI pick from sample.json"), per-theme lexicon shares, and the runner-up most-liked post. Quote those if the user asks how a label was chosen.

## How to pick topics and type
Do this by reading `sample.json` yourself. Do not fetch more posts and do not call X again. The sample is already biased toward high-impression originals, with a few random posts mixed in so you see the wider range. Reply share and posting totals are in the file.

**Topics.** Pick 2 or 3 chips that name what this person actually posted about this year.
- 1–3 words each, Title Case (keep product spellings: AGNT, NFTs, AI).
- Be specific to them, not generic. Name a product or brand when it is central (e.g. "AGNT & Agents").
- Prefer concrete themes ("Startups", "Philosophy", "NFTs & Art") over vague ones ("Thoughts", "Updates", "Random").
- Do not default to the crypto/NFT lexicon unless it genuinely fits the sample. A philosophy or startup account should not come out "Trading" or "AI Agents" just because a few posts used those words.

**Type.** Pick exactly one of: Art, Founder, Educator, Reply Guy, Smart, Creator. Use this guidance, in this order — a stronger identity wins even when they also reply a lot:

1. **Art** — originals are clearly about making or showing art, NFTs, or visual work as the main identity, not just occasional mentions.
2. **Founder** — they repeatedly talk about building, shipping, or running a product, company, or project, especially if a named product or brand shows up often. A heavy-reply founder is still Founder.
3. **Educator** — a large share of originals are long-form teaching: explainers, guides, how-tos, or threads that teach.
4. **Reply Guy** — reply share is at least 65% **and** there is no stronger identity (Art, Founder, or Educator) that fits.
5. **Smart** — originals are mostly markets, trading, charts, or investing, and the types above do not fit.
6. **Creator** — everyone else: essays, culture, general posting, or audience-building without a tighter label.

Write only this shape (2 or 3 chips, one type):

```json
{"topics": ["AGNT & Agents", "NFTs & Art", "Trading"], "user_type": "Founder"}
```

### Lexicon fallback (only if ai.json is missing or invalid)
These are implemented in `wrapped.py` (`topics_and_type`). Percentages are of original (non-reply) posts unless noted. First match wins:

1. **Art** — ≥ 25% match the art/NFT lexicon (nft, 1/1, artwork, artist, art, pfp, mint, collection, gallery, and similar).
2. **Founder** — ≥ 10% match the shipping/company lexicon (building, built, shipped, launch/launched, our product/app/users/team, startup, founder, PMF, and similar) **and** a repeated product/brand token is present in ≥ 6% of original posts (or a $ticker in ≥ 3%); **or** the shipping lexicon alone is ≥ 18%. A brand token is a non-generic word (URLs stripped) that clears that bar.
3. **Educator** — ≥ 30% of original posts are long-form (≥ 200 characters) **and** ≥ 8% match a teaching lexicon (here's how, thread, breakdown, explained, guide, how to, and similar).
4. **Reply Guy** — reply share ≥ 65% of all posts.
5. **Smart** — ≥ 25% match the trading/markets lexicon (trading, chart, market cap, perps, airdrops, and similar).
6. **Creator** — everyone else.

A heavy-reply founder still comes out Founder, because Founder is checked before Reply Guy.

## Design (locked — do not change)
The HTML/CSS in `wrapped.py` is the locked default design for every user. **Run `wrapped.py` and send the PNG it writes.** Do not redesign the card, do not restyle it, do not hand-edit the HTML, and do not use image generation (or any other model) to draw a new card. If something looks off, fix data or re-run the script; do not invent a new layout.

1080×1620 (2:3 portrait). Thin black page border around a rounded card. The card background is a baked gradient (`gradient.png`, built by bilinear interpolation of a fixed colour grid sampled from the locked mockup, then blurred ~80px): a large near-black top-left third, blue sweeping from the top-right down the left edge, pink/magenta through the middle-right, lavender-pink in the bottom-left, a dark purple pocket in the lower centre, and orange in the bottom-right. No heart, no dollar-amount artwork, no other site's branding, no dark wash over the gradient.

- Header: large round pfp (about 220px) with a thick white ring, huge bold display name, @handle in a large lighter weight, and a top-right outlined pill "X WRAPPED 2026" (2px white border, letter-spaced, translucent dark fill).
- Type sits directly on the gradient (not in a tile): a small letter-spaced caps "TYPE" label over a very large bold white word.
- Then a 2×2 grid of glass tiles (rgba white 0.08–0.12 fill, backdrop blur, 1.5px white 0.35 border, 28px radius): Impressions (compact lowercase unit, e.g. 9.0m), Posts, Longest streak (days + date range), Current streak (or Days posted / Replies in sample mode).
- A full-width Topics glass tile with translucent white chips, then a full-width Best post tile (large quoted snippet, metrics row with lighter labels and bold numbers, and a note if a different post led in likes).
- Empty gradient space below the best-post tile. Footer is only the bottom-right credit, about 40px: **always** `by tut™ and Grok Bot`, with "tut™" bold, for every user's card. No post-count line at the bottom left.
- Font: Inter (or Inter Tight / Helvetica Neue). All text is white. Do not put follower count, top word, most-replied-to, busiest day, or likes as headline tiles; likes appear only in the best-post block.

## Updates
The generator lives at https://github.com/tut9492/x-wrapped. `git pull` before each run to pick up fixes.

## Failure notes
- No chrome/chromium on the box: install one or open `card.html` at 1080x1620 and screenshot it.
- Pillow missing: the card falls back to a CSS gradient (same colours, slightly flatter).
- Avatar fetch fails: the card falls back to an initial letter.
- Fonts: the card prefers Geist, then Inter. Other fonts change widths slightly; check for overflow.
- Very light accounts are cheap on the full strategy (a few dozen reads); no special handling needed.
