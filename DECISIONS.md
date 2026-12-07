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

# Echo v3 overnight run (8 Dec, from 04:33 MYT)

- **Spec:** CLAUDE.md replaced with Thanuj's v3 spec ("Echo by VoxEureka"). Media list xlsx saved to `data/media_list.xlsx`.
- **Deploy:** no Vercel token in the sandbox, so `vercel link` / CLI deploys are impossible. Deploying = pushing to `sthanujk-del/vox_monitoring` main, which the existing `voxmonitoring` project auto-deploys to production. Mirrored to `meltwater_replacement`.
- **Timetable:** the run started at 04:33 MYT, about 4.5 h later than the spec's schedule assumed. Rule 0.1's "past 06:30, jump to the last task" is shifted to **08:30 MYT**, which leaves the same ~90 min for task 10 before the 10:00 deadline.
- **Tick:** `/api/jobs/tick` accepts GET and POST, with `Authorization: Bearer CRON_SECRET` or `?secret=`. An authorised call always returns HTTP 200 (errors are in the JSON body) so cron-job.org never auto-disables the job. Recurring work is enqueued by tick itself using a time-bucket dedupe key (`sched:<type>:<bucket>`), so no other scheduler is needed. The old Vercel crons and GitHub Actions scheduler remain as a backstop.
- **Password gate removed** (spec 8.1). `/login` now redirects to `/`.
- **Spend guard v3:** caps for Apify (USD 10), Serper (300 queries), Jina (5,000 pages, free key), Anthropic (USD 20), Gemini (counted, not capped; stops on 429). Bright Data and its Web Unlocker are disabled: the guard refuses them unless `BRIGHTDATA_ENABLED=1`.
- **Health page** at `/admin/health`: ticks, jobs by type and status, recent errors, config. "Run a tick now" runs the queue from the UI (no secret needed, since the UI has no login per 8.1; the spend caps bound misuse).
- **Media list import:** outlets are matched on domain (+ section hint such as `/cbt`) first, then on the normalised name, so "Paul Tan" in the xlsx merges into the seeded "Paul Tan's Automotive News". Legend fills: yellow `FFFFFF00` = not found, red `FFFF0000`/`FFC00000` = no longer published, theme-2 grey (tint −0.5) = repeated, theme-9 = personal account (→ journalist). Rows with no website and no social links (section labels such as "Podcasts") are skipped. Result: 183 outlets, 130 domains, 651 handles; 62+2 rows skipped. TikTok handles from the xlsx are verified=true (spec 9.1); other xlsx handles verified=false; the six seeded outlets keep verified=true.
- **Handle confirmation:** spec 3.2 asks for one lightweight profile lookup per handle. Not done for the ~560 unverified xlsx handles tonight (cost and time); the six scenario outlets are verified by Thanuj, and xlsx TikTok handles were checked by the agency. Collectors only iterate verified handles.
- **Roda Roda** domain guessed as `rodaroda.my` (not confirmed).
- **Design system:** tokens exactly as spec 8.3, on `[data-theme]`, set by an inline head script before first paint (localStorage `echo-theme`, else `prefers-color-scheme`). Inter from Google Fonts. Icons are inline lucide-style SVGs (monochrome, `currentColor`). Old class names (`.card`, `.btn`, `.pill`…) are kept as aliases so existing pages inherit the new look.
- **Production is not observable from the build sandbox.** Its network policy blocks voxmonitoring.vercel.app, Serper, Jina, GDELT, Google News and outlet sites, and Thanuj's computer (my browser bridge) went to sleep at ~04:50. So production runs **unattended via cron-job.org ticks**: a `bootstrap` job (once per deployed commit, keyed on `VERCEL_GIT_COMMIT_SHA`) seeds the media list, imports the xlsx, seeds v3 searches and tags items; scheduled jobs then collect, read, filter and score. Pipelines are tested locally with mocks; production numbers are on `/api/status` and `/admin/health` for the morning. (A GitHub Actions "probe" to observe production from CI was considered and not used.)
- **Google News links** are resolved with the googlenewsdecoder method: old-style ids embed the URL in base64; new-style `AU_yqL…` ids → fetch the article page, read `data-n-a-sg` / `data-n-a-ts`, one `batchexecute` (Fbv4je) call. Unresolved links are dropped, never stored. The old v2 Google News collector and the legacy `/api/cron/*` paths now route to the queue tick.
- **Paywalls:** hard paywall (Malaysiakini) → never fetched, title + snippet only. Metered (The Edge, The Star, Utusan) → we keep the text the public page serves to a normal browser (no bypass), set `paywall=true`, and fall back to the snippet when the page withholds it.
- **Fetching:** extraction runs in 6 threads; DB writes and Jina calls are sequential (psycopg connections are not thread-safe and Jina is spend-guarded). `fetch_pending` re-enqueues itself while URLs remain so a tick keeps draining.
- **Story clusters:** 64-bit SimHash over word 3-shingles; Hamming ≤ 6 within 21 days ⇒ same `story_cluster_id` (the earliest item's id).

### Task 5 (05:00 MYT)
- Mention windows: brand/spokesperson paragraphs are chosen first, then matched Boolean terms, each with one neighbour either side, total capped at 2,500 chars. The character count sent is stored in ai_verdicts.input_chars.
- Enrichment runs only on relevant verdicts, inside the same `ai_filter` job (filter first, then up to 20 enrichments per tick), so no extra scheduler is needed.
- Press-release pickup: the nearest owned item for the same account within ±3 days is passed to the enrichment prompt; Claude returns the similarity and whether the item adds independent commentary.
- Brief: Sonnet sees only enriched, non-owned items; bullets end with [#id] citations, rendered as links that open the item drawer.

### Task 6 (05:03 MYT)
- Apify runs are started asynchronously with an ad-hoc webhook to /api/webhooks/apify?secret=CRON_SECRET; `apify_poll` checks runs older than 3 min as a fallback. Each run is capped with `maxItems` and `maxTotalChargeUsd` (1.5× our estimate).
- Spend: the estimate (price per result × limit × handles) is reserved in spend_log at start, then replaced by the run's real `usageTotalUsd` at ingest. The USD 10 guard therefore holds even with runs in flight.
- Actor IDs live in `social_sources` (seeded, editable). If a run fails with zero records the next-ranked actor is tried once.
- In TEST_MODE the recurring collector only covers the six verified core outlets (spec 9 table), 10 posts per handle per 6 h, to protect the Apify cap. The full xlsx list (89 verified TikTok handles) is collected only on demand.
- Joint posts (e.g. Carlist × Hans Cheong collabs) share one URL, so url_hash keeps one item; the outlet is taken from the owner or any coauthor on the media list.
- YouTube: uploads playlist paged back to the window start (≤6 pages of 50 per channel), then videos.list for stats; Shorts flagged by duration ≤60 s.
- Social items from accounts not on the media list are stored with is_discovered=true; the drawer offers "Add to media list".
- Facebook keyword discovery actor (datafinch) is seeded but inactive: untested, and Facebook is the weakest source.

### Task 7 (05:06 MYT)
- No coverage tracker for Scenario A was supplied, so A runs as "partial truth": recall per platform = items found from the 6 outlets ÷ tracker count (FB 24, IG 22, YT 15, TikTok 14), capped at 100%. If tests/ground_truth/bmw_france_drive.xlsx is added, every URL in it is used instead.
- Precision = judged items in the window (not owned) that are in the ground truth or that the AI judged relevant ÷ all judged items. For A, items that contain an exclusion term (Motorrad, battery recycling, Denza, coach driver) count as wrong even if the AI kept them, and are listed.
- Missed-URL reasons, in order: filtered by Boolean (stored, no match), AI verdict, rejected by AI (fingerprint), extraction failed / still queued (pending_urls), not collected.
- Ground-truth URLs are never injected into collection; they are only used for scoring.
- Production runs: I cannot press buttons in production, so the bootstrap job queues each scenario once per version key; scores are saved automatically later.

### Task 8 (05:09 MYT)
- GEO is job-sized: geo_run queues one geo_ask job per prompt × engine; each answer queues its own geo_analyse job. Gemini jobs are staggered 6 s apart to stay inside the free-tier rate limit.
- Gemini: gemini-2.5-flash with google_search → on 429 gemini-2.5-flash-lite with google_search → then lite without grounding (grounded=false). Gemini returns redirect citation URIs; the source domain is taken from the chunk title.
- Claude: claude-haiku-5-5 with the web search tool (max_uses 2, user location MY); tries web_search_20260318 then falls back to web_search_20250305. Search requests are added to spend at USD 0.01 each.
- "Sources" metric = citations in answers that name the brand. Pitch target = a domain cited at least twice with at most 1 relevant earned item from that outlet in 90 days.
- Website audit is deterministic and free (httpx + regex + trafilatura). Score = pass 1, warn 0.5, fail 0, averaged.

### Task 9 (05:12 MYT)
- Storage adapter: Google Drive if OAuth (client id + secret + refresh token + folder id) or service account + Shared Drive are set; otherwise Vercel Blob via its REST API (PUT blob.vercel-storage.com/<path>, x-api-version 7, no random suffix). Files are served through /stories/file/<item id> (redirect for Blob, streamed for Drive) so the app never exposes Drive credentials.
- The story file is saved before Boolean matching, so the client folder is usually "Unassigned" at save time; the item's client is shown in the UI from its matches.
- Irrelevant stories: the AI filter deletes the item as usual; `story_purge` then deletes any file whose item no longer exists (and anything older than 90 days). This avoids touching the relevance code.
- The stories actor chain from spec 6.3 is seeded in social_sources; if the first actor fails with nothing, the next is tried.

### Task 10 (05:22 MYT)
- Kept the existing highlighted-textarea Boolean editor instead of swapping in CodeMirror: it already highlights operators, strings, fields and comments, shows warnings inline and drives the live count/diff; a rewrite at 05:00 risked the headline demo.
- Reach proxy on the outlets table = social views + articles × a tier estimate (T1 500k, T2 100k, T3 20k). It is labelled as a proxy.
- Share of voice = client earned items ÷ (client earned + stored media-list items mentioning a tracked competitor) in the same period.
- Apify actor inputs re-checked against Apify's published examples: TikTok uses downloadSubtitlesOptions/excludePinnedPosts; Facebook posts carry a top-level thumbnail.
