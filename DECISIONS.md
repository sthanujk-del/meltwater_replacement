# Decisions log

Choices made while building autonomously (per CLAUDE.md). Newest context first where it matters.

## Hosting and runtime
- **Vercel instead of Railway** (Thanuj, 7 Dec). Flask runs on Vercel's Python runtime; `pyproject.toml` sets `[tool.vercel] entrypoint = "wsgi:app"`. Python pinned to 3.13 via `.python-version`. Dependencies are listed in both `requirements.txt` and `pyproject.toml`.
- **Vercel Postgres (Neon)**: `DATABASE_URL` (falls back to `POSTGRES_URL`). Use Neon's *pooled* connection string. One psycopg connection per request, `prepare_threshold=None` so it works through PgBouncer.
- **No APScheduler worker / Procfile.** Jobs are HTTP endpoints: `/api/cron/news`, `/api/cron/social`, `/api/cron/filter`, `/api/cron/all`. They check `Authorization: Bearer $CRON_SECRET` when `CRON_SECRET` is set (Vercel sends this header automatically).
- **Vercel Hobby only allows daily cron jobs** (more frequent schedules fail deployment), so `vercel.json` schedules the three jobs once a day (06:00–06:40 MYT). For the spec's 15-minute news / 2-hour social polling, `.github/workflows/scheduler.yml` calls the same endpoints on that schedule once the repo secrets `APP_URL` and `CRON_SECRET` are set. On Vercel Pro you can instead change the `vercel.json` schedules to `*/15 * * * *` and `0 */2 * * *`.
- **Time budget**: every job stops after `JOB_TIME_BUDGET` (240 s) and leaves the rest for the next run, to stay inside Vercel's 300 s function limit.
- **Schema setup**: idempotent `app/schema.sql`. Run it from the setup page (first visit), Admin → "Re-run schema + seed", `GET /api/cron/init`, or `python scripts/init_db.py`.
- **Front-end libraries vendored** (`app/static/vendor/`: htmx 2.0.4, Chart.js 4.4.7) so the demo does not depend on a CDN.
- **Optional password**: set `APP_PASSWORD` to require a sign-in (simple password form at `/login`, signed session cookie; HTTP basic auth also accepted) on every page except cron and `/healthz`. Added because the browser pane used for remote testing cannot show basic-auth dialogs.

## Data and sample data
- **Blocked checkpoints stubbed with labelled sample data.** At build time this environment had no API keys (Anthropic, Bright Data, YouTube) and outbound access to Google News and Malaysian outlets was blocked by the sandbox network policy. All ingestion code is written against the real APIs, but the seeded demo uses 45 fictional items (`app/seed_data/sample_data.py`) with `is_sample = TRUE`, URLs on `sample.invalid`, a purple **SAMPLE** pill everywhere, and a banner. They go through the real Boolean engine and the real verdict/deletion code; their verdicts are pre-labelled (model shown as "sample (pre-labelled)") instead of coming from Claude. No quotes are attributed to real people. Remove them with Admin → "Remove sample data".
- Items the Boolean search newly matches after an edit show as **"awaiting AI filter"** in the feed until the next filter run. Editing never calls a paid API.
- `triage_decisions` keeps a snapshot of title/outlet/snippet and has no foreign key to `items`, because an "irrelevant" decision deletes the item but the decision must survive as a few-shot example.
- Extra tables beyond the spec: `source_health`, `social_snapshots`, `daily_counts`, `ai_briefs`, `job_runs`; extra columns `accounts.false_positives`, `items.is_sample`, `items.title_key`, `collection_terms.confirmed`.
- **Irrelevant verdicts**: delete the match and verdict, write `rejected_fingerprints (url_hash, account_id)`, and delete the item only if no other account still matches it. Re-runs of searches skip fingerprinted (item, account) pairs, so a rejected item is never re-matched or re-paid. Ingestion skips any URL with a fingerprint. Fingerprints are purged after 30 days by the filter job.
- **De-duplication**: SHA-256 of a normalised URL (https, no `www.`/`m.`, tracking params stripped, sorted query, no trailing slash), plus a normalised-title check (drop " - Outlet" suffix; exact match or ≥ 0.9 similarity with the same 12-character prefix) against the last 10 days, for syndicated copies.
- **Daily counts** are pre-computed into `daily_counts` (Malaysia time) after every job, search save, revert and triage decision. Dashboard volume and sentiment charts read from it.

## Boolean engine (`app/boolean/engine.py`)
- **Precedence** (loosest first): binary `NOT` < `OR` < `AND` / implicit AND < `NEAR/n` < unary `NOT`. Binary `NOT` excludes everything to its right from everything to its left, so the Zurich search reads as `(four OR blocks) NOT (exclusions)`, which is what the agency intends. `A AND NOT B` also works.
- **BMW top-level structure parses exactly as required**: `(block 1 OR (country-linked group NEAR/10 Malaysia terms) OR language-linked group) AND (country:my OR sourceID… OR sourceID…)`. Covered by `test_bmw_top_level_structure`.
- **NEAR/n** counts the words strictly between the two matches (`a NEAR/0 b` matches "a b"), in either order, between any sub-expressions including groups. Field terms (`country:my`) have no position and cannot satisfy NEAR.
- **Chinese**: every CJK character is its own token worth 0.5 word, so Chinese phrases match as substrings (with or without spaces, e.g. "大马 BMW 集团" = "大马BMW集团") and **NEAR distance involving Chinese ≈ characters ÷ 2**. Emoji and flag regional indicators are single symbol tokens, so "🇲🇾" matches.
- Matching is case-insensitive and accent-insensitive (Zürich = Zurich); `caseSensitive:(…)` keeps case for the terms inside (accents still folded). Punctuation separates words, so "M'sia" matches "M'sia" and "M sia", and "Retail.NEXT" matches "Retail NEXT".
- Wildcard `*` only at the end of a word (`Malaysia*`), also at the end of a phrase.
- `country:my` = `items.is_malaysian_source`. `sourceID:` is Meltwater-only: always false, with a warning. `language:xx` is supported as a bonus. Unknown fields, unbalanced parentheses/quotes/comments, empty groups and dangling operators return an error with the character position (Unicode code points; the editor converts to JS string offsets). Deep nesting never crashes.
- **Warnings** surfaced in the editor: curly quotes normalised, implicit AND, lower-case operators, duplicate terms *within the same OR group* (cross-group repeats are intentional in these searches), sourceID ignored, and a heuristic for glued model names (`BMWM340i` → "looks like a missing space").
- The search runs in Python over title + body of every stored item; prepared documents are cached per warm serverless instance so live counts in the editor take tens of milliseconds at prototype volume.

## AI filter
- `claude-haiku-5-5` for relevance (batches of 20, structured JSON output via `output_config.format`, effort `low`, per-account system prompt marked `cache_control` and kept free of timestamps so it caches across batches). Inputs: relevance brief, known false positives, up to 10 recent triage decisions, and per item title, 1,200-character excerpt, outlet/author, platform, language.
- `claude-sonnet-5-5` for the five-bullet weekly brief (effort `medium`), generated on demand from the dashboard.
- Spend guard: every Anthropic call checks the remaining USD before calling and logs the estimated cost from `usage` (Haiku 5.5 $0.10/$0.50 per M tokens, Sonnet 5.5 $2/$10; cache writes ×1.25, reads ×0.1).

## News
- Google News RSS search for each news collection term with `when:7d`/`when:1d`, editions en-MY (`hl=en-MY&gl=MY&ceid=MY:en`), ms-MY (`hl=ms&gl=MY&ceid=MY:ms`) and zh (`hl=zh-CN&gl=MY&ceid=MY:zh-Hans`; Google has no zh-MY edition code, so this is the closest). `is_malaysian_source` comes from the `<source>` URL. Google News links are redirects, so these items keep title + summary only.
- Direct RSS feeds for the 16 outlets in the spec (plus The Star Business). Feed URLs are best known; any that fail show on Admin → Source health. Direct-feed items are kept only if they contain a collection term (cheap pre-filter), then trafilatura extracts full text except for paywalled domains (The Edge, The Star, Utusan, Malaysiakini), which keep title + summary + URL.
- GDELT not added (optional).

## Social
- **Bright Data** Web Scraper API, async and serverless-friendly: one run triggers a snapshot per platform (`POST /datasets/v3/trigger?dataset_id=…&type=discover_new&discover_by=url`, inputs `{url, num_of_posts, start_date}`), later runs poll `/progress/{id}` and download `/snapshot/{id}`. Dataset IDs are environment variables with defaults for the Facebook, Instagram and TikTok "posts by profile URL" scrapers; **verify them in the Bright Data control panel** before the first run. Record field names differ per scraper, so the mapper tries several aliases and stores only the metrics present. Records are counted against the 5,000-record cap; the guard reserves `profiles × BD_POSTS_PER_PROFILE` before triggering.
- **Tracked social accounts are seeded unconfirmed** (best-guess URLs for BMW Malaysia, MINI Malaysia, BMW Motorrad Malaysia, Zurich Malaysia). Nothing is collected for an account, and no Bright Data spend happens, until it is confirmed on the Admin page. Hashtags are seeded but hashtag discovery is not wired to Bright Data yet.
- **YouTube Data API**: `channels.list` (forHandle) → uploads playlist → `playlistItems.list`, `videos.list` for stats, up to 2 `search.list` keyword/hashtag queries per run (100 units each, regionCode MY), `commentThreads.list` for the top 20 comments. Quota is tracked per Pacific day against a 9,000-unit cap (free quota is 10,000).
- Social items from tracked accounts and MY-region searches are treated as Malaysian sources.
- 24-hour metric re-snapshots: metrics are refreshed whenever a post is collected again (merged into `items.metrics`); no separate 24 h job yet.

## Not done (stretch / out of scope)
- Google Drive story archiving and the Word daily summary (stretch) are not built.
- No user accounts: triage decisions are recorded as user "demo".

## Open questions for Thanuj
- Confirm the exact social profile URLs (Admin → Collection terms → Confirm).
- Confirm the Zurich NOT-block terms added after the original was cut off at `"FC` (FC Zurich, FC Zürich, Zurich Film Festival, Lake Zurich, Zurich Marathon, "Zurich, Switzerland").
- Vercel plan (Hobby vs Pro) decides whether to use Vercel Cron alone or the GitHub Actions scheduler.

## 7 Dec, evening: targeted test run
- Bright Data trigger body fixed to the documented shape `{"input": [...]}`; "discover posts by profile URL" uses `discover_by=url` for Instagram/Facebook and `discover_by=profile_url` for TikTok (dataset IDs `gd_lk5ns7kz21pck8jpis` Instagram posts, `gd_lu702nij2f790tmv9h` TikTok posts, per Bright Data API reference). Instagram records shaped as profiles with a `posts` array are flattened.
- New **Admin → Targeted test run** page: one topic, chosen websites (Google News `site:` search + the site's WordPress search feed `/?s=…&feed=rss2`, full text via trafilatura), chosen Instagram/TikTok profiles, date windows (Bright Data `start_date`/`end_date`, MM-DD-YYYY) and a per-window post cap. The topic Boolean search is saved as a normal versioned search on the account.
- First use: BMW Group Malaysia × Universiti Malaya second-life EV battery / rural electrification story, on Carlist.my and Piston.my. Windows 12–25 Jan 2026 (partnership announcement, ~15–16 Jan) and 5–18 Aug 2026 (campus chargers / rural electrification update, ~10 Aug). 30 posts max per profile per window = at most 180 Bright Data records.
- New Admin button **Collect Bright Data snapshots** downloads finished snapshots without triggering new ones.
- piston.my added to Malaysian domains and outlet RSS feeds.

## 8 Dec, early: Bright Data Web Unlocker for blocked websites

- carlist.my returns 403 and piston.my times out when fetched from Vercel. Their own site search can't be read directly.
- Added `app/ingest/unlocker.py`: the same `BRIGHTDATA_API_KEY` plus a Web Unlocker zone name in `BRIGHTDATA_UNLOCKER_ZONE` (default `website_scrape`, the zone Thanuj created), requested through a Malaysian IP (`country: my`). It's used only after a direct fetch fails.
- New spend cap `unlocker`: 2,000 pages by default (`CAP_UNLOCKER_REQUESTS`), about USD 3 at USD 1.50 per 1,000. Targeted runs read at most 15 article pages per site through it.
- Site search accepts a bare domain (the WordPress `?s=…&feed=rss2` feed is assumed) or a search URL template with `{q}`. An HTML results page is parsed for article links on the same domain.
