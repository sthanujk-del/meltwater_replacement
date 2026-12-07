# STATUS: audit at the start of the Echo v3 run (8 Dec 2026, 04:36 MYT)

Evidence: the live app at https://voxmonitoring.vercel.app (checked in the browser), the local test suite, and the code.

| Feature | Status | Evidence |
| --- | --- | --- |
| Flask app on Vercel (wsgi:app), Neon Postgres | PASS | production loads; /admin shows DATABASE_URL set; 842 items stored |
| Password gate | REMOVED (v3 8.1) | /admin loads without sign-in after deploy b828eb4 |
| /api/jobs/tick (GET+POST, CRON_SECRET) | PASS | unauthenticated GET and POST → 401 in production; local test with secret → 200 and runs jobs |
| Postgres job queue + retries | PASS (local) | noop job → done; fail_test → re-queued with 1-min backoff |
| Spend guard | PASS (v2 providers) | Anthropic, Bright Data, YouTube and Unlocker caps on /admin. Apify, Serper, Jina and Gemini added in Task 2 |
| Boolean engine | PASS | 64/64 pytest (59 Boolean + 5 pipeline) including both v1 searches; v3 fields still to add (source:, platform:) |
| News: Google News RSS + outlet RSS | PARTIAL | 509 items in the last 7-day backfill; Google News links are stored as news.google.com redirects (v3 needs them resolved) |
| Full-text extraction | PARTIAL | trafilatura direct only; Carlist returns 403 and Piston times out; no Jina fallback yet |
| De-duplication | PASS | URL hash + title similarity; no story clusters yet |
| AI relevance filter (Haiku) | PASS | 70 verdicts stored; irrelevant → fingerprint (8 rows) |
| Enrichment, mention windows | MISSING | v3 Task 5 |
| Social: Bright Data IG/TikTok | PASS but disabled in v3 | 82 IG + 39 TikTok posts collected 7 Dec; v3 moves to Apify |
| Social: Apify, media-list handles | MISSING | v3 Task 6 |
| YouTube Data API | PRESENT, untested on media-list channels | key set |
| Media list tables / page / import | MISSING | v3 Task 3 |
| Owned vs earned | MISSING | v3 Task 3 |
| Dashboard pages (home, client, feed, editor, triage, item, admin) | PASS (v2 design) | all render in production; v3 design system pending (3b) |
| Test scenarios + scoring | MISSING | v3 Task 7 |
| GEO module | MISSING | v3 Task 8 |
| Stories | MISSING | v3 Task 9; BLOB_READ_WRITE_TOKEN and Google OAuth are **not set** |
| Env keys present in Vercel | — | set: DATABASE_URL, ANTHROPIC, APIFY, SERPER, JINA, GEMINI, YOUTUBE, CRON_SECRET, TEST_MODE. **Missing: BLOB_READ_WRITE_TOKEN, GOOGLE_OAUTH_* / service account** |
