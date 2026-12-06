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
- Limits: 30 X reads a minute and 1,000 a day. A sample run costs about 100-200 reads; a full run costs about 1 read per 25 posts plus 1 per empty day. Stay under 25 calls in any minute and never retry in a loop. If a call hits the per-minute limit, wait for the reset it names.

## Steps
1. Get the generator. `git clone https://github.com/tut9492/x-wrapped ~/x-wrapped` once (or `git -C ~/x-wrapped pull` if it exists). No git: fetch `https://raw.githubusercontent.com/tut9492/x-wrapped/main/wrapped.py`. It needs only python3 (Pillow optional, for the mesh background) and google-chrome or chromium. Work in `~/x-wrapped/runs/<handle>/` (not in a folder named dist, build or out).
2. Profile: `get_users_by_username` with `user.fields=created_at,description,profile_image_url,public_metrics,verified,name,username`. Save the JSON response as `profile.json`.
3. Pick a mode from the profile's post count (`public_metrics.tweet_count` is lifetime, so judge by the account's age): light poster (roughly under 1,500 posts this year, about 70 reads or fewer) -> **full mode**, exact numbers; heavy poster -> **sample mode** (default), about 100-200 reads. Full mode: add `--mode full` to `plan` and `build`; `plan` then writes one window per day, and you page each window to the end (see pagination). When unsure, use sample. Plan: `python3 wrapped.py plan <handle> --year 2026 --tz <owner tz, e.g. America/Toronto> --out runs/<handle>`. It writes `plan.json`: up to 48 one-day windows, spread over the year, with weekdays balanced. (New accounts: add `--start YYYY-MM-DD`.)
4. Fetch each window with `search_posts_all`:
   - `query`: `from:<handle>`, `start_time` / `end_time` from the plan, `max_results` 25 (the hard cap), `post.fields` = `created_at,public_metrics,text,referenced_tweets,entities,in_reply_to_user_id`.
   - Save every result to a file (set write_to_file true on CallDynamicTool) so thousands of posts never enter your context. Copy the files into `runs/<handle>/raw/`. If a saved file is just a truncation note pointing to a full file, use the full file and drop the note (the builder skips non-JSON files).
   - Pagination: if a page returns exactly 25 posts, call again with `pagination_token` = `meta.next_token` and the same window. A page with fewer than 25 is the end of that day even when a next_token is present (the follow-up comes back empty). In sample mode stop at 4 pages per day (a day that hits the cap counts as a lower bound). In full mode keep paging while a next_token exists until a page comes back empty.
   - Independent windows can go in the same tool block, about 20 at a time, then check which came back (a rate-limit error comes back as an error, not a file). Re-run any window that failed. A day with truly zero posts returns `{"meta":{"result_count":0}}`, which is fine.
   - X search has no engagement filter (min_likes / min_faves are ignored), so in sample mode the "best post" can only come from the sampled days. The card says so. Full mode uses every post, so the best post is the year's true leader by impressions.
5. Build: `python3 wrapped.py build <handle> --raw runs/<handle>/raw --profile runs/<handle>/profile.json --year 2026 --tz <tz> --out runs/<handle>`. Add `--mode full` for exact counts. It writes `stats.json`, `card.html` and `<handle>-x-wrapped-2026.png` (1080x1620).
6. Look at the PNG before sending it (text must not overlap or be cut off, avatar loaded, tiles readable on the gradient).
7. Reply in chat with the PNG attached, plus a few short lines: the headline numbers. Sample mode: say they are estimates from N sampled days (about ±10% on posts, wider on impressions). Full mode: say they are exact counts. Offer, don't do: a caption for sharing, or a full exact count for a heavy poster (about 500 reads, a good half of the daily limit).

## What each number is
| Card item | How it is computed | Exact? |
|---|---|---|
| Impressions | sum of `impression_count` (full) or mean per sampled day × days elapsed (sample). Shown compact on the card (e.g. 9.0m). X may report 0 for very old posts | full: exact from returned fields; sample: ~ |
| Posts | count of all posts in the span, including replies and reposts-as-posts (full), or the same estimate as above (sample) | full: exact; sample: ~ |
| Longest streak | longest run of consecutive local-timezone days with at least one post, with start and end dates | full only |
| Current streak | consecutive posting days ending today (0 if they have not posted today) | full only |
| Days posted | sample mode only: share of sampled days with at least one post | ~ |
| Topics | top 2 or 3 themes from fixed keyword/phrase lexicons (AI agents, NFTs & art, Trading). A theme is kept if it covers at least 2% of all posts or 7% of original posts. A lower theme is dropped when more than 70% of its posts already sit in a higher one. If a repeated product/brand token is in at least 40% of a theme's posts, its name is folded in (e.g. "AGNT & agents") | derived, reproducible |
| Type | exactly one of Art, Founder, Educator, Reply Guy, Smart, Creator. First match wins (rules below) | derived, reproducible |
| Best post | the post with the highest `impression_count` (snippet + impressions, likes, reposts, replies, quotes). If a different non-reply post leads in likes, the card says so and shows that post's likes and impressions | from all posts in full mode; from the sample otherwise |
| Followers | not shown on the card. `public_metrics.followers_count` is still in the profile if you need it in chat | exact |

`stats.json` also holds reply share, the type rule that fired, per-theme shares, and the runner-up most-liked post. Quote those if the user asks how a label was chosen.

## User type rules (first match wins)
These are implemented in `wrapped.py` (`topics_and_type`). Percentages are of original (non-reply) posts unless noted.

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
- Account with under ~100 posts in the year: lower `--days` or fetch every day; the sample estimate is then close to exact.
