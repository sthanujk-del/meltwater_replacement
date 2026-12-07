> **Hosting override (confirmed by Thanuj, 7 Dec 2026):** deploy on **Vercel** (Flask via the Python runtime, entrypoint `wsgi:app`), database **Vercel Postgres (Neon)** via `DATABASE_URL`, background jobs via **Vercel Cron** (`vercel.json`) plus the GitHub Actions scheduler, instead of Railway / APScheduler / Procfile. Wherever this file says Railway, read Vercel. See DECISIONS.md.

# Claude Code build prompt: VoxEureka Monitoring Prototype (deadline 10:00 MYT)

Save this file as `CLAUDE.md` in a new, empty project folder, so Claude Code reloads it in every session. Put the BMW Monitor notes in `docs/`.

---

You are building a working prototype of an in-house replacement for Meltwater for VoxEureka, a Malaysian PR agency. It must be live on Railway and demo-ready by **10:00 Malaysia time tomorrow**. Work autonomously. Do not stop to ask questions: make the most reasonable choice, write it down in `DECISIONS.md`, and keep going. Commit after every checkpoint.

## 1. What the demo must show

Two client accounts: **BMW Group Malaysia** and **Zurich Malaysia**.

1. **Boolean search editor (headline feature).** Real agency Boolean searches (section 6) can be viewed, edited, validated, previewed and saved with version history and revert. Results update within seconds of saving, because searches re-run against stored items. Editing a search never triggers a paid API call.
2. **Two-stage relevance filter.** Stage 1 is the Boolean search. Stage 2 is Claude, which marks each matched item relevant, irrelevant or uncertain with a one-line reason. Irrelevant items are **deleted** (keep only a fingerprint, see 5.4). Uncertain items go to a triage queue.
3. **Client dashboard per account:** a feed of relevant news and social items with filters (source type, platform, sentiment, date, language), volume over time, sentiment split, top outlets, and an AI brief of the last 7 days.
4. **Social monitoring** on Facebook, Instagram, TikTok and YouTube, with public metrics for each post (likes, comments, views, shares, saves where public).

## 2. Scope

Must, in this order:
1. Foundation, schema and spend caps
2. News ingestion and 7-day backfill
3. Boolean engine that parses and runs both searches in section 6
4. AI relevance filter
5. Social ingestion (Bright Data for Facebook, Instagram, TikTok; YouTube Data API)
6. Dashboard: Boolean editor, feed, triage inbox, charts, AI brief
7. Railway deploy with seeded data

Stretch, only if everything above works:
- Save relevant Instagram and Facebook stories to Google Drive (one folder per client, delete files after 3 months)
- One-click daily summary in Word (python-docx)

Out of scope tonight: X, Threads, Reddit, GEO, alerts, Excel export, a React rewrite.

## 3. Stack

- This is a fresh project. Read the BMW Monitor notes in `docs/` first and reuse their conventions, competitor order, outlet rules and any working code patterns they describe. Stack: Python, Flask, PostgreSQL on Railway.
- Deploy with the Railway CLI (`railway up`) from this folder; GitHub is optional. Run `git init` and commit locally at every checkpoint. Server-rendered templates with HTMX (and Alpine.js if useful) for interactivity. Chart.js for charts. No React tonight.
- Background jobs: APScheduler inside a separate worker process (Procfile `web` and `worker`).
- Libraries: feedparser, trafilatura, httpx, psycopg (or SQLAlchemy), anthropic, google-api-python-client, google-auth, python-docx (stretch).
- Secrets come only from environment variables. Never hard-code or log them. Never commit `.env`.

Environment variables: DATABASE_URL, BRIGHTDATA_API_KEY, YOUTUBE_API_KEY, ANTHROPIC_API_KEY, GOOGLE_SERVICE_ACCOUNT_JSON, GOOGLE_SHARED_DRIVE_ID.

Models: `claude-haiku-5-5` for bulk relevance and tagging; `claude-sonnet-5-5` for the AI brief.

## 4. Data model (minimum)

- `accounts` (id, name, slug, relevance_brief text, competitors text[])
- `collection_terms` (account_id, platform, term_or_handle, type: keyword | hashtag | account)
- `searches` (id, account_id, name, category: company | competitor | industry | spokesperson | issues, query_text, version, is_active, updated_at, updated_by)
- `search_versions` (search_id, version, query_text, created_at, created_by, note)
- `items` (id, source_type: news | social, platform, url, url_hash unique, outlet_or_author, title, body, language, published_at, metrics jsonb, media_url, is_malaysian_source bool, fetched_at)
- `matches` (item_id, search_id, account_id, matched_at)
- `ai_verdicts` (item_id, account_id, verdict: relevant | irrelevant | uncertain, reason, sentiment: positive | neutral | negative, topics text[], model, created_at)
- `triage_decisions` (item_id, account_id, decision, user, created_at), used as examples for the AI filter
- `rejected_fingerprints` (url_hash, account_id, reason, created_at), purged after 30 days
- `spend_log` (provider, units, est_cost_usd, created_at)

Store every item once, however many accounts match it.

## 5. Pipelines

### 5.1 Spend caps (build first)

Every paid call goes through one guard function that checks the spend log and refuses once a cap is hit. Hackathon caps: Bright Data 5,000 records in total; Anthropic USD 30; YouTube within the free daily quota (search.list costs 100 units, so use it sparingly). Show the remaining budget on an admin page.

### 5.2 News

- Sources: Google News RSS for each account's collection terms (editions en-MY, ms-MY, zh-MY), plus direct RSS feeds from Malaysian outlets (The Star, NST, Malay Mail, FMT, Bernama, Malaysiakini, The Edge headlines, Berita Harian, Sinar Harian, Utusan, Sin Chew, China Press, Oriental Daily, paultan.org, Carlist, WapCar). Optionally add GDELT for Malaysia.
- Collection terms (broad, cheap): BMW, "BMW Malaysia", MINI, Motorrad, 宝马, Zurich, "Zurich Malaysia", takaful. Boolean precision happens locally, not in collection.
- Extract full text with trafilatura. For paywalled pages, keep the title, summary and URL.
- De-duplicate by normalised URL hash, plus title similarity for syndicated copies.
- Set `is_malaysian_source` from a list of Malaysian domains.
- Backfill 7 days now; then poll every 15 minutes.

### 5.3 Social

- **Bright Data Web Scraper API** for Facebook, Instagram and TikTok. Check Bright Data's docs for the dataset ID of each scraper (profiles, posts by profile URL, comments, hashtag or keyword discovery). Flow: trigger, then poll for snapshot status, then download. Limit results per run; collect at most the top 20 comments per post.
- Tracked accounts (confirm the exact URLs with Thanuj, and put them in `collection_terms`): BMW Malaysia, MINI Malaysia, BMW Motorrad Malaysia, Zurich Malaysia, each on Facebook, Instagram and TikTok where they exist. Hashtags: #BMWMalaysia, #MINIMalaysia, #ZurichMalaysia.
- **YouTube Data API v3:** playlistItems.list for tracked channels, videos.list for stats, a few search.list keyword queries a day, and commentThreads.list for the top comments.
- Store public metrics in `items.metrics`: likes, comments, views, shares, saves, with only the fields the platform makes public. Snapshot metrics again 24 hours later if time allows.
- Backfill 7 days now; then poll every 2 hours.
- Social items go through the same Boolean and AI filter as news.

### 5.4 AI relevance filter

- Runs on each new match (item × account). Batch requests, and cache each account's relevance brief in the system prompt.
- Inputs: the account's relevance brief, known false positives, up to 10 recent triage decisions as examples, and the item's title, body excerpt, outlet or author and language.
- Output (JSON): verdict, a one-line reason, brand-level sentiment (towards the client, not the article), topics.
- Relevant: shown on the dashboard. Uncertain: sent to the triage inbox. Irrelevant: delete the match and verdict, delete the item if no other account still matches it, and write a row to `rejected_fingerprints` so it is never re-collected or paid for again.
- Relevance briefs to seed:
  - **BMW Group Malaysia:** BMW, MINI and BMW Motorrad in Malaysia: the local company, its leadership, models sold in Malaysia, dealers, events, aftersales, recalls, EVs and charging, local motoring coverage. Not relevant: global BMW news with no Malaysian angle, used-car and rental listings, "mini" as an ordinary word, unrelated people with the same names.
  - **Zurich Malaysia:** Zurich General Insurance Malaysia, Zurich Life Insurance Malaysia, Zurich General Takaful Malaysia, Zurich Takaful Malaysia, their products, campaigns and spokespeople, and Malaysian insurance and takaful industry news involving them. Not relevant: the Swiss city, FC Zürich, Zurich Airport, the Zurich Classic golf event, and global Zurich Insurance Group news with no Malaysian angle.

## 6. Boolean engine

Build a tolerant parser for Meltwater-style syntax and compile it to Python matching over each item's normalised title and body. At this volume, run it in Python on new items and on re-runs; Postgres full-text search is optional.

Must support:
- AND, OR, NOT, parentheses. Operators are case-insensitive (`or`, `near/10` must work).
- Two terms side by side with no operator count as AND. Log a warning so the editor can show it.
- "Exact phrases", with straight or curly quotes (normalise “ ” to ").
- Wildcard suffix `*` (Malaysia* matches Malaysian).
- `NEAR/n` between any two sub-expressions, including groups: true if some match from the left side is within n words of some match from the right side. This needs token positions.
- `caseSensitive:(MINI)`: a case-sensitive match for that term only.
- Non-Latin text (Chinese, Malay, emoji such as 🇲🇾): match Chinese terms by substring, because Chinese has no spaces between words. For NEAR involving Chinese, count characters ÷ 2 as a rough word distance and note it in `DECISIONS.md`.
- Comment markers: ignore anything between `!!` and `!!`.
- `country:my` means the item's `is_malaysian_source` is true.
- `sourceID:"rss:..."` is Meltwater-specific. Ignore it (treat it as false inside an OR) and show a warning in the editor.
- Unbalanced parentheses or unknown fields: return a clear error with the character position, and never crash.

Write pytest tests covering every rule above, plus both full searches below, with at least 10 sample texts each that should match or not match. Both searches must parse without errors (warnings are fine).

Editor behaviour: a syntax-highlighted textarea; live validation; a live match count against stored items (debounced); a preview of the top 20 matches; a diff on save (+N added, −M removed against the saved version); version history with one-click revert. Editing never calls a paid API.

Seed these as each account's active "Company" search. Copy them byte for byte, including the original typos, because the editor demo fixes them live.

=== BMW GROUP MALAYSIA BOOLEAN START ===
(("BMW Group Malaysia" OR "BMW Malaysia" OR "MINI Malaysia" OR "马来西亚MINI" OR "大马MINI" OR "BMW Motorrad Malaysia" OR "大马BMW集团" or "马来西亚BMW集团" OR "大马 BMW 集团" or "马来西亚 BMW 集团" OR "大马宝马集团" or "马来西亚宝马集团" OR "大马宝马集团" or "马来西亚宝马集团"or "ENvision.NEXT")

OR

!!Link to name of country!!
(
(("BMW Group" OR "BMW Motorrad" OR "BMW Shorties" OR "BMW Concept" OR "BMW i" OR "Retail.NEXT" OR "Envision.NEXT" OR "BMW Charging" OR "BMW Wallbox" OR "BMW i Wallbox" OR "BMW 330e" OR "BMW 530e" OR "BMW 740Le" OR "BMW M" OR "BMW M2" OR "BMW M3" OR "BMW M4" OR "BMW M5" OR "BMW M6" OR "BMW M8" OR "BMWM340i" OR "BMW X1" OR "BMW X2" OR "BMW X3" OR "BMW X4" OR "BMW X5" OR "BMW X6" OR "BMW X7" OR "BMW i3s" OR "BMW i8 Coupe" OR "BMW i8 Roadster" OR "BMW iX" OR "BMW iX1" OR "BMW iX2" OR "BMW iX3" OR "BMW XM" OR "BMW Z4" OR "BMW i4" OR "BMW i5" OR "BMW i7" OR "BMW i8" OR "MINI Countryman" OR "MINI Clubman" OR "MINI Aceman" OR "MINI Paceman" OR "MINI Cooper S" OR "MINI Cooper SE" OR "MINI Electric" OR "MINI 3 Door" OR "MINI 5 Door" OR "MINI Convertible" OR "MINI Hatch" OR "MINI John Cooper Works" OR "MINI JCW" OR "John Cooper Works" or "Clubhouse")

OR

(("1 Series" OR "2 Series" OR "3 Series" OR "4 Series" OR "5 Series" OR "6 Series" OR "7 Series" OR "8 Series" OR "i Series" OR "X Series" OR "Shorties" OR "HP4 Race" OR "S 1000 RR" OR "R 1200 RS" OR "K 1600 B" OR "K 1600 Grand America" OR "K 1600 GTL" OR "K 1600 GT" OR "R 1200 RT" OR "R 1200 R" OR "S 1000 R" OR "G 310 R" OR "R nineT" OR "R nineT Pure" OR "R nineT Racer" OR "R nineT Scrambler" OR "R nineT Urban GS" OR "R 1200 GS Adventure" OR "R 1200 GS" OR "S 1000 XR" OR "F 850 GS" OR "G 310 GS" OR "C 650 Sport" OR "C 650 GT" OR "C 400 GT" OR "C 400 X" OR "R 1250 RT" OR "F 750 GS" OR "S 1000 RR" OR "R 18 First Edition" OR "CE 02" OR "CE 04" OR "CE02" OR "CE04" OR "iX" OR "iX1" OR "iX2" OR "iX3" OR "i4" OR "i5" OR "i7" OR "i8" OR "XM" OR "Z4" OR "Sports Activity Vehicle" OR "SAV" OR "Sports Activity Coupe" OR "SAC") NEAR/10 "BMW")

OR

(("Sashi Ambi" OR "Sashi Ambihaipahan" OR "Benjamin Nagel" OR "Matthias Schlesiger" OR "Linnet Yew" OR "David Kim" OR "Tan Ju-Leen" OR "Florian Kuenstner") NEAR/20 ("BMW" OR "MINI" OR "Motorrad"))

OR

(("recall" OR "fire" OR "thermal runaway" OR "airbag" OR "expensive" OR "not worth" OR "overrated" OR "tyre blowup" OR "headlamps" OR "service" OR "aftersales") NEAR/20 ("BMW" OR "MINI" OR "Motorrad")))

near/10
(Malaysia* OR Malay OR "Msia" OR "M'sia" OR 马来西亚 OR 馬來西亞 OR "🇲🇾"))

OR


!!Link to language and location!!
((("BMW Group" OR "BMW集团" OR “BMW 集团" OR "BMW Motorrad" OR "BMW Shorties" OR "BMW Concept" OR "BMW i" OR "Retail.NEXT" OR "Envision.NEXT" OR "BMW Charging" OR "BMW Wallbox" OR "BMW i Wallbox" OR "BMW 330e" OR "BMW 530e" OR "BMW 740Le" OR "BMW M" OR "BMW M2" OR "BMW M3" OR "BMW M4" OR "BMW M5" OR "BMW M6" OR "BMW M8" OR "BMWM340i" OR "BMW X1" OR "BMW X2" OR "BMW X3" OR "BMW X4" OR "BMW X5" OR "BMW X6" OR "BMW X7" OR "BMW i3s" OR "BMW i8 Coupe" OR "BMW i8 Roadster" OR "BMW iX" OR "BMW iX1" OR "BMW iX2" OR "BMW iX3" OR "BMW XM" OR "BMW Z4" OR "BMW i4" OR "BMW i5" OR "BMW i7" OR "BMW i8" OR "MINI品牌" "MINI Countryman" OR "MINI Clubman" OR "MINI Aceman" OR "MINI Paceman" OR "MINI Cooper S" OR "MINI Cooper SE" OR "MINI Electric" OR "MINI 3 Door" OR "MINI 5 Door" OR "MINI Convertible" OR "MINI Hatch" OR "MINI John Cooper Works" OR "MINI JCW" OR "John Cooper Works" OR "218 Gran Coupe")

OR

(("1 Series" OR "2 Series" OR "3 Series" OR "4 Series" OR "5 Series" OR "6 Series" OR "7 Series" OR "8 Series" OR "i Series" OR "X Series" OR "Shorties" OR "HP4 Race" OR "S 1000 RR" OR "R 1200 RS" OR "K 1600 B" OR "K 1600 Grand America" OR "K 1600 GTL" OR "K 1600 GT" OR "R 1200 RT" OR "R 1200 R" OR "S 1000 R" OR "G 310 R" OR "R nineT" OR "R nineT Pure" OR "R nineT Racer" OR "R nineT Scrambler" OR "R nineT Urban GS" OR "R 1200 GS Adventure" OR "R 1200 GS" OR "S 1000 XR" OR "F 850 GS" OR "G 310 GS" OR "C 650 Sport" OR "C 650 GT" OR "C 400 GT" OR "C 400 X" OR "R 1250 RT" OR "F 750 GS" OR "S 1000 RR" OR "R 18 First Edition" OR "CE 02" OR "CE 04" OR "CE02" OR "CE04" OR "iX" OR "iX1" OR "iX2" OR "iX3" OR "i4" OR "i5" OR "i7" OR "i8" OR "XM" OR "Z4" OR "Sports Activity Vehicle" OR "SAV" OR "Sports Activity Coupe" OR "SAC") NEAR/20 "BMW")

OR

(("Sashi Ambi" OR "Sashi Ambihaipahan" OR "Benjamin Nagel" OR "Matthias Schlesiger" OR "Linnet Yew" OR "David Kim" OR "Tan Ju-Leen" OR "Florian Kuenstner") NEAR/20 ("BMW" OR caseSensitive:(MINI) OR "Motorrad"))

OR

(("recall" OR "fire" OR "thermal runaway" OR "airbag" OR "expensive" OR "not worth" OR "overrated" OR "tyre blowup" OR "headlamps" OR "service" OR "aftersales") NEAR/20 ("BMW" OR caseSensitive:(MINI) OR "Motorrad")))))

AND
(country:my OR sourceID:"rss:3c59b1ca1a3b3ff35d3e824b79f7fa0a85071f0ecaed515daa3835259770f610" OR sourceID:"rss:a1580365ee4c3da6c74b7d0bdcc9d743073f2d8ee9cf64355d070c3269524995")
=== BMW GROUP MALAYSIA BOOLEAN END ===

Known issues in the BMW search. Keep them in the seeded version; the editor should surface them as warnings:
- A curly quote before `BMW 集团"` (normalise it).
- No operator between `"MINI品牌"` and `"MINI Countryman"`, so it reads as an implicit AND.
- `"BMWM340i"` is probably a typo for `"BMW M340i"`.
- Lower-case `or` and `near/10` operators, including one with no space before it (`"马来西亚宝马集团"or "ENvision.NEXT"`), so the tokeniser must split operators from closing quotes.
- Duplicate terms (`"大马宝马集团"`, `"S 1000 RR"`).
- The parentheses balance (checked), but the nesting is deep. Add a test that the top-level structure parses as: (block 1 OR (country-linked group NEAR/10 Malaysia terms) OR language-linked group) AND (country:my OR sourceID...). If your parser reads it differently, record how in `DECISIONS.md`.

=== ZURICH MALAYSIA BOOLEAN START ===
(
  "Zurich Malaysia" OR "Zurich Insurance Malaysia" OR
  "Zurich General Insurance Malaysia" OR "Zurich Life Insurance Malaysia" OR
  "Zurich General Takaful Malaysia" OR "Zurich Takaful Malaysia" OR
  "Zurich Takaful" OR ZGIMB OR ZLIMB OR ZGTMB OR ZTMB
)
OR
(
  "Zurich" NEAR/10 (
    "Malaysia" OR "Malaysian" OR "Kuala Lumpur" OR "takaful" OR
    "Bank Negara" OR BNM OR PIAM OR LIAM OR "Ringgit"
  )
)
OR
(
  "Care For What Matters" OR "Ready For Every Change" OR
  "Zurich EduMax" OR "Takaful ProAspire" OR "Z Buddy" OR
  "Zurich Wallet Protection" OR "Cyber Fraud Protect" OR
  "Z-Alliance Cyber Protect" OR "Zurich Education Planner" OR
  "Zurich Cares"
)
OR
(
  (
    "Junior Cho" OR "Pauline Teoh" OR "Nur Fatihah Mustafa" OR
    "Shamsul Azman" OR "Teo Mye Lene" OR "Anthony Seeto" OR
    "Randhir Singh" OR "Teresa Wong" OR "Evelyn Ng" OR
    "Ally Robertson" OR "Foo Chuen Hou"
  )
  AND ("Zurich" OR "takaful" OR "insurance" OR "insurer")
)
NOT
(
  "Zurich Airport" OR "Zürich Airport" OR "Zurich Classic" OR
  !!Original was cut off after "FC. Terms below were added by Claude; confirm with Thanuj!!
  "FC Zurich" OR "FC Zürich" OR "Zurich Film Festival" OR "Lake Zurich" OR
  "Zurich Marathon" OR "Zurich, Switzerland"
)
=== ZURICH MALAYSIA BOOLEAN END ===

## 7. Dashboard

Pages:
1. **Home:** both accounts as cards, each with relevant items in the last 7 days, the sentiment split, the triage count and the spend left.
2. **Client dashboard:** an AI brief at the top (Sonnet; five bullets on the last 7 days, regenerated on demand), then volume over time, sentiment, top outlets, top social posts by engagement, and the feed with filters. Clicking any chart point filters the feed.
3. **Search editor:** as described in section 6.
4. **Triage inbox:** uncertain items. Keyboard shortcuts: R relevant, X irrelevant, J/K move. Each decision is stored and used as an example for the filter.
5. **Item detail:** full text or post, metrics, AI verdict and reason, matched searches, and a link to the original.
6. **Admin:** spend caps and usage, source health (last successful fetch per source), a manual "run collection now" button.

Design: clean and minimal, one accent colour, readable at 1280px and on a phone. Pages must load fast, so pre-compute daily counts per account after each collection run.

## 8. Checkpoints (commit at each one)

1. App deploys on Railway; schema created; spend guard working; env vars read.
2. News backfill done; items stored; de-duplication working.
3. Boolean engine: all tests pass; both searches parse (with warnings) and return matches on real data.
4. AI filter: verdicts stored; irrelevant items deleted with fingerprints; triage queue filled.
5. Social: Bright Data posts with metrics for Facebook, Instagram and TikTok; YouTube videos with stats.
6. Dashboard pages working end to end with real data for both accounts.
7. Final: deployed, seeded, with the schedulers running. Write `DEMO.md`: a 5-minute click path covering 1) home, 2) BMW dashboard, 3) open the BMW search, fix "BMWM340i" live and show the diff, 4) Zurich: show how the exclusions remove Swiss noise (temporarily delete the NOT block, save, show the noise, then revert to the previous version), 5) triage inbox, 6) a social post with metrics, 7) the spend page.

If a checkpoint is blocked for more than 30 minutes, stub it with clearly labelled sample data, record that in `DECISIONS.md`, and move on. A working end-to-end demo matters more than completeness.
