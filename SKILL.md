---
name: x-wrapped
description: When the user (or an @bot tag on X) asks for "my X wrapped", a year-in-review card, or X stats for the year, build a shareable 1080x1350 "My 2026 on X, wrapped" PNG card from public X data and send it in chat.
---

# X Wrapped card

Goal: someone tags @bot on X with "show me my X wrapped" (Grok Bot forwards the tag to their own main bot, see https://docs.grok.com/grok-bot/tag-on-x), or just asks their bot for it. You reply in their chat with a bold, shareable PNG card. Nothing is posted anywhere.

## Whose card
- Tagged-on-X request: the requester is the handle of the post author. Use that handle. Do not build it for someone else unless the owner types another handle.
- Asked in the owner's own chat: use the owner's connected X handle (`get_users_me`) unless they name one.
- Protected, suspended or empty accounts: say so and stop.

## Rules
- Use only Grok Bot's built-in public X reads (the `x` tools). Never ask for or use a token, never call api.x.com yourself.
- Never invent a number. Everything on the card is computed from the data you pulled, and anything estimated carries a "~". No follower or view "ranks": X gives no data for them.
- Posting the card to X is a separate step. Only do it if the owner asks, through the normal create_posts draft card.
- Limits: 30 X reads a minute and 1,000 a day. A sample run costs about 100-200 reads; a full run costs about 1 read per 25 posts plus 1 per empty day. Stay under 25 calls in any minute and never retry in a loop. If a call hits the per-minute limit, wait for the reset it names.

## Steps
1. Get the generator. `git clone https://github.com/tut9492/x-wrapped ~/x-wrapped` once (or `git -C ~/x-wrapped pull` if it exists). No git: fetch `https://raw.githubusercontent.com/tut9492/x-wrapped/main/wrapped.py`. It needs only python3 and google-chrome or chromium. Work in `~/x-wrapped/runs/<handle>/` (not in a folder named dist, build or out).
2. Profile: `get_users_by_username` with `user.fields=created_at,description,profile_image_url,public_metrics,verified,name,username`. Save the JSON response as `profile.json`.
3. Pick a mode from the profile's post count (`public_metrics.tweet_count` is lifetime, so judge by the account's age): light poster (roughly under 1,500 posts this year, about 70 reads or fewer) -> **full mode**, exact numbers; heavy poster -> **sample mode** (default), about 100-200 reads. Full mode: add `--mode full` to `plan` and `build`; `plan` then writes one window per day, and you page each window to the end (see pagination). When unsure, use sample. Plan: `python3 wrapped.py plan <handle> --year 2026 --tz <owner tz, e.g. America/Toronto> --out runs/<handle>`. It writes `plan.json`: up to 48 one-day windows, spread over the year, with weekdays balanced. (New accounts: add `--start YYYY-MM-DD`.)
4. Fetch each window with `search_posts_all`:
   - `query`: `from:<handle>`, `start_time` / `end_time` from the plan, `max_results` 25 (the hard cap), `post.fields` = `created_at,public_metrics,text,referenced_tweets,entities,in_reply_to_user_id`.
   - Save every result to a file (set write_to_file true on CallDynamicTool) so thousands of posts never enter your context. Copy the files into `runs/<handle>/raw/`. If a saved file is just a truncation note pointing to a full file, use the full file and drop the note (the builder skips non-JSON files).
   - Pagination: if a page returns exactly 25 posts, call again with `pagination_token` = `meta.next_token` and the same window. A page with fewer than 25 is the end of that day even when a next_token is present (the follow-up comes back empty). In sample mode stop at 4 pages per day (a day that hits the cap counts as a lower bound). In full mode keep paging while a next_token exists until a page comes back empty.
   - Independent windows can go in the same tool block, about 20 at a time, then check which came back (a rate-limit error comes back as an error, not a file). Re-run any window that failed. A day with truly zero posts returns `{"meta":{"result_count":0}}`, which is fine.
   - X search has no engagement filter (min_likes / min_faves are ignored), so the "best post" can only come from the sampled days. The card says so.
5. Build: `python3 wrapped.py build <handle> --raw runs/<handle>/raw --profile runs/<handle>/profile.json --year 2026 --tz <tz> --out runs/<handle>`. It writes `stats.json`, `card.html` and `<handle>-x-wrapped-2026.png` (1080x1350).
6. Look at the PNG before sending it (text must not overlap or be cut off, avatar loaded).
7. Reply in chat with the PNG attached, plus a few short lines: the headline numbers. Sample mode: say they are estimates from N sampled days (about ±10% on posts, wider on views and likes). Full mode: say they are exact counts. Offer, don't do: a caption for sharing, or a full exact count for a heavy poster (about 500 reads, a good half of the daily limit).

## What each number is
| Card item | How it is computed | Exact? |
|---|---|---|
| Posts | (full mode: exact count) mean posts per sampled day x days elapsed in the year (replies and reposts-as-posts included, as X counts posts) | ~ |
| Views | sum of `impression_count` per sampled day, same scaling | ~ (heavy tail) |
| Likes | sum of `like_count` received, same scaling | ~ (heavy tail) |
| Days posted | share of sampled days with at least one post (a true streak needs every day) | ~ |
| Busiest day | weekday with the highest mean posts across sampled days (about 7 samples each) | ~ |
| Top word | most common word in sampled posts, minus stopwords, URLs, handles and #tags | from sample |
| Replies | share of sampled posts that are replies; most-replied-to = most frequent leading @handle in replies | from sample |
| Best sampled post | highest `like_count` among sampled non-reply posts | from sample |
| Persona | rule-based from posts/day and reply share (REPLY MACHINE, NEVER LOGS OFF, COMMENT SECTION LEGEND, MAIN CHARACTER, SELECTIVE POSTER, STEADY SIGNAL) | derived |
| Followers | `public_metrics.followers_count` at run time | exact |

`stats.json` also holds standard errors, per-weekday means, the top 10 words and top 5 replied-to accounts. Quote ranges from it if the user asks how accurate a number is.

## Design (so every card matches)
1080x1350 portrait. Dark swirled purple, green and blue gradient. Black pill "X WRAPPED 2026". Huge bold italic headline "MY 2026 ON X, WRAPPED." with the second line in neon green. A cream rounded panel with avatar, name, @handle and follower count, the persona in heavy caps, a 2-column stats grid (small grey caps labels over big bold italic values), a "best post we sampled" strip, neon-green pill badges, and a small "Estimated from N sampled days" footer. This is our own layout; do not copy another site's branding or wording.

## Updates
The generator lives at https://github.com/tut9492/x-wrapped. `git pull` before each run to pick up fixes.

## Failure notes
- No chrome/chromium on the box: install one or open `card.html` at 1080x1350 and screenshot it.
- Avatar fetch fails: the card falls back to an initial letter.
- Fonts: the card prefers Archivo (falls back to Inter, Helvetica, Arial). Other fonts change widths slightly; check for overflow.
- Account with under ~100 posts in the year: lower `--days` or fetch every day; the estimate is then close to exact.

## Full mode numbers (exact)
Posts, views and likes are sums over every post in the year. Longest streak = longest run of consecutive local days with at least one post. Busiest day = the single calendar day with the most posts. Best post = highest `like_count` among non-reply posts. Top word, reply share and most-replied-to come from all posts. No "~" marks and no "estimated" footer. Views come from `impression_count`, which X only reports for recent posts, so very old posts may count as 0.
