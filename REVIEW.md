# REVIEW.md: Echo v3 overnight run (8 Dec 2026)

## Read this first: keys and what I could not verify

- **Production could not be observed from the build sandbox** after about 04:40 MYT: voxmonitoring.vercel.app and the external APIs are blocked from the cloud sandbox, and the browser on Thanuj's Mac was disconnected. Everything below is verified locally (89 automated tests, local Postgres, screenshots) and pushed to `vox_monitoring` main, which Vercel auto-deploys. **Production numbers must be read from https://voxmonitoring.vercel.app/api/status and /admin/health.**
- **Keys:** at the 04:36 audit Vercel had DATABASE_URL, ANTHROPIC_API_KEY, APIFY_TOKEN, SERPER_API_KEY, JINA_API_KEY, GEMINI_API_KEY, YOUTUBE_API_KEY, CRON_SECRET and TEST_MODE. **Missing then: BLOB_READ_WRITE_TOKEN and Google Drive credentials** (stories need one of them). Thanuj later said all variables were updated; /admin/health → Configuration shows each one as "✓ set" or "Not configured".
- Production self-seeds: on each deploy the `bootstrap` job (first tick) seeds the media list, imports `data/media_list.xlsx`, seeds v2 + campaign + issue searches and the Apify actor table, then queues Scenario B (+1 min), Scenario A (+5 min), one GEO run per client (+2 min) and both website audits. Scenario scores are saved automatically at +10, 25, 45, 90 and 180 minutes.

## What works (evidence)

| Area | Evidence |
| --- | --- |
| Job queue + `/api/jobs/tick` (GET/POST, CRON_SECRET) | tests/test_queue.py: 401 without secret, dummy job runs, retry with backoff, 3 attempts → failed, stuck jobs re-queued. Always 200 for an authorised call, so cron-job.org never disables it. |
| Spend guard | Apify USD 10 (reserved at start, settled to the run's real cost), Serper 300, Jina 5,000, Anthropic USD 20, YouTube daily quota, Gemini counted (stops on 429), Bright Data disabled. Admin page shows used / left. |
| Media list | 39 seeds + xlsx → 183 outlets, 130 domains, 651 handles (89 verified); idempotent import; inline edit; CSV import/export; owned domains/handles tagged and excluded from earned counts. |
| Article pipeline | Outlet RSS/sitemaps, Google News (links decoded, never stored as news.google.com), Serper with date ranges and site: searches, GDELT; trafilatura → Jina fallback below 300 chars; hard paywall → snippet only; SimHash story clusters. tests/test_articles.py. |
| Boolean v1/v2 + new fields | Both v2 searches parse; `source:medialist`, `source:<slug>`, `platform:(…)`, `country:my` ⊇ media list; v2 matches the i3 / M350 text, v1 does not (tests/test_v3_fields.py). |
| AI filter + enrichment | Mention windows (title, lead, up to 6 brand/term paragraphs ± 1, 2,500-char cap); Haiku verdicts; enrichment JSON (summary_en, sentiment + reason, prominence, mentions, spokespeople quotes, topics, competitors, article type, key messages, press-release pickup). Sonnet brief cites [#id] links. |
| Social (Apify + YouTube) | Async runs with webhook + 3-minute poll fallback; IG/TikTok/FB normalised with metrics; joint posts stored once; date windows; YouTube channel uploads with stats; keyword discovery + "Add to media list". tests/test_social.py. |
| Test scenarios | /admin/scenarios: recall, precision, per-platform bars against targets, missed URLs with reasons (not collected / filtered by Boolean / AI / extraction failed), owned-release check, tag checks, saved score history. tests/test_scenarios.py. |
| GEO | 10 prompts per client (6 en, 2 ms, 2 zh); Gemini 2.5 Flash with Google Search (lite fallback, then ungrounded) and Claude Haiku with web search (max_uses 2); Haiku analysis; metrics with ranks; heat map; prompt table with highlighted brands + citations; pitch targets; accuracy flags; deterministic website audit. tests/test_geo.py. |
| Stories | Capture every 6 h for verified IG handles; file downloaded at ingest into Blob/Drive under `Client/Stories/YYYY-MM-DD/outlet/`; Claude vision reads text on image stories; files purged when the item is deleted or after 90 days. tests/test_stories.py. |
| Triage | Split view (list left, full item right), large R / X buttons, J/K/R/X keys, progress bar, toasts; keyboard flow checked with Playwright (R on item 2 → 3 left became 2). |
| UI | Design tokens exactly as spec 8.3, light/dark with no flash, sidebar + top bar + detail drawer (J/K/Esc), client overview per 8.6, chip-filtered feed with tabs and infinite scroll. |

## Test-scenario scores

Not available from the sandbox. The production runs are queued automatically; scores appear on **/admin/scenarios** (score history at the bottom of each card). Locally, with no network, both score 0% recall with every miss reported as "not collected", which shows the scorer and the diagnosis work but says nothing about collection quality. Expected weak spots: Facebook (actor coverage) and paywalled Edge/Star pages (judged on title + snippet only).

## What does not work, or is unproven

- Nothing in production was observed after the 04:40 deploy; the first real Apify, Serper, Gemini and Claude web-search runs happen unattended.
- Apify actor inputs follow each actor's documented fields, but they were not run tonight; if one fails, the next-ranked actor in `social_sources` is tried once. The stories actors are the least certain.
- Scenario A has no tracker file, so it is scored on counts ("partial truth"), not URLs. Add `tests/ground_truth/bmw_france_drive.xlsx` for URL-level recall.
- The Vercel Blob upload uses the REST endpoint directly (no SDK); untested against a real token.
- Search editor uses the existing highlighted textarea with inline warnings rather than CodeMirror (kept because it already works and the demo depends on it).
- `/admin/scenarios` and `/geo` compute metrics on page load; fine at prototype volume.

## Demo click path

See DEMO.md (8 minutes: media list → Scenario B → Boolean v1 vs v2 → Scenario A → triage → a story → GEO → admin).

## Top five fixes for the morning

1. Open /api/status and /admin/health: confirm the bootstrap ran, ticks are arriving every 5 minutes and no job type is stuck in "failed". Re-run any failed job from "Run now".
2. Open /admin/scenarios: if Scenario B recall is below 80%, read the Missed reasons. "Not collected" → add a site: query in `app/scenarios.py`; "filtered by Boolean" → adjust the Zurich v2 search; "extraction failed" → check Jina.
3. Check /admin → Apify runs and spend: if an actor failed, switch the active actor in `social_sources` and press "Run scenario" for A.
4. If BLOB_READ_WRITE_TOKEN is still missing, add it (Vercel → Storage → Blob) so stories are saved; then press Capture now on /stories.
5. Regenerate both AI briefs after enrichment has run, so the dashboard brief cites real, enriched items.

## Screenshots (self-check, spec 8.9)

Taken with Playwright at 1440 and 390 widths in both themes for: home, BMW and Zurich overviews, GEO, scenarios, stories, media list, triage, searches, search editor, admin, health. Fixed during the pass: oversized icons in tables/cards, a dict-key clash in the outlets table, table overflow on phones, wrapping card headers. A selection is in `docs/screenshots/`.
