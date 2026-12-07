# CLAUDE.md: Echo (by VoxEureka), v3 overnight build

Hard deadline: a working, demo-ready prototype by **10:00 MYT** (Thanuj submits at 10:30). Thanuj is asleep from about 04:00 to 07:15. You work unattended until then.

## 0. Operating rules for the unattended run

1. Work through the TASK QUEUE (section 12) strictly in order. Run `date` (MYT = UTC+8) at the start of each task and check its time budget. If a task overruns its budget by 50%, cut its scope to the smallest thing that passes its acceptance test, write down what you dropped, and move on. If it is past 06:30 MYT, jump to the last task.
2. After each task: run its acceptance test, then append to `PROGRESS.md` (time, task, PASS or FAIL, evidence such as row counts, a URL that returns 200 or test output) and commit to git.
3. Never stop to ask questions. Make the most reasonable choice and record it in `DECISIONS.md`.
4. Never exceed the spend caps (section 3.6).
5. Never drop tables or delete data except as the relevance and retention rules here require. Never print or commit secrets.
6. **Keep the existing stack and framework in this repo.** Fix and extend; do not rewrite working parts.
7. Deploy to the **existing** Vercel project `voxmonitoring` (production URL https://voxmonitoring.vercel.app). Run `vercel link` to that project; never create a new one, because its environment variables live there. The cron job calls https://voxmonitoring.vercel.app/api/jobs/tick every 5 minutes with `Authorization: Bearer $CRON_SECRET`. So in Task 1, deploy to **production** early, as soon as `/api/jobs/tick` exists and returns 200 (it can be a stub that only checks the secret). Otherwise cron-job.org will switch the job off after repeated failures. The endpoint must accept GET and POST. After that, deploy to production after each phase that passes its checks.
8. Finish with `REVIEW.md`: what works (with evidence), the test-scenario scores, what doesn't work, the demo click path, and the top five fixes for the morning.

## 1. What we are building (read carefully)

VoxEureka is a **PR agency**. The platform tracks **media coverage** of its clients, not the clients' own social accounts. "Media" means news outlets, digital publications, independent motoring and business journalists, and creators. Everything starts from a **media list**: a library of media titles with their websites and their social accounts. We monitor what those media publish, on their websites and on their social channels, then filter it twice (Boolean search, then AI) and show it in a dashboard per client.

The three pillars:
1. **Media monitoring:** articles from media websites.
2. **Social media coverage:** posts, videos, reels and stories published by media accounts on Instagram, Facebook, TikTok and YouTube, plus keyword discovery beyond the list.
3. **GEO audit (sample):** how AI answers describe the client, compared with competitors.

The demo accounts are **BMW Group Malaysia** and **Zurich Malaysia**. The headline features are the Boolean editor, the two-stage relevance filter, and **reading the articles properly** (section 5).

## 2. Platform constraints. Design around these

- **Vercel Hobby:** functions stop after 300 seconds at most, and Vercel's own cron runs at most once a day. Every unit of work must finish in under 60 seconds and be safe to retry. Never run a long job inside one request.
- **Scheduling:** an external scheduler (cron-job.org) calls `GET /api/jobs/tick?secret=CRON_SECRET` every 5 minutes. "Run now" buttons and incoming webhooks also trigger tick.
- **Neon Postgres:** use pooled connections and short, indexed queries.
- **Scrapers are asynchronous:** start a run, then ingest when the webhook arrives (or when a tick sees the run has finished).

## 3. Architecture

### 3.1 Postgres job queue

Table `jobs`: id, type, payload jsonb, dedupe_key (unique), status (queued | running | done | failed), attempts, run_after, locked_at, last_error, timestamps.

- `tick()` claims jobs with `FOR UPDATE SKIP LOCKED` and runs them until 50 seconds have passed.
- Retries: at most 3, with backoff of 1, 5 and 15 minutes. Jobs stuck in "running" for more than 5 minutes are reset to queued.
- Every handler is idempotent: upsert by unique keys.

### 3.2 Media list: the source library

`media_outlets`:
- name, type (newspaper | digital_news | motoring | business | insurance_trade | tech_lifestyle | broadcaster | journalist | creator), language(s), tier (1–3), beats
- website, rss_urls, sitemap_url, paywall (none | metered | hard)
- instagram, facebook, tiktok, youtube, x
- country = MY, notes, active

Also:
- `outlet_domains`: outlet_id and domain. One outlet can have several domains.
- `outlet_handles`: outlet_id, platform, handle, url, verified (bool). This is what the social collectors iterate over.

UI: a "Media list" page with search, filters and inline edit, plus CSV import and export (columns = the fields above). Every item stores its `outlet_id` when its domain or handle is known, so dashboards can show results by outlet and tier.

Seed: see section 9. Mark any handle you could not confirm as verified=false. Confirm a handle with a single lightweight profile lookup per handle, and record the result.

### 3.3 Owned vs earned

`client_owned_domains` and `client_owned_handles` (for example zurich.com.my, bmw.com.my, and the brands' own social accounts) are tagged **owned**. Owned items are kept for context (for example the press release) but excluded from earned-coverage counts. The brands' own social accounts are **not** collected.

### 3.4 Two-stage relevance (searches run on the stored items)

- `match_items` runs the compiled Boolean searches (cached per search version) on each new item.
- `ai_filter_batch` (Claude Haiku) decides relevant, irrelevant or uncertain, using the **mention windows** from section 5.4, not just the first paragraphs.
  - **Uncertain:** send to triage.
  - **Irrelevant:** delete the match. Delete the item if no other account still matches it. Write a row to `rejected_fingerprints` (purged after 30 days).
- `enrich_item` (Claude Haiku, relevant items only): see section 5.5.
- Editing a Boolean search re-runs matching on stored items only. It never triggers a paid call.

### 3.5 Storage adapter (story files)

Use Google Drive if `GOOGLE_*` credentials are set (section 7.3). Otherwise use Vercel Blob. Story files are deleted after 90 days.

### 3.6 Spend guard (TEST_MODE=1 tonight)

| Provider | Cap |
| --- | --- |
| Apify | USD 10 |
| Serper | Free 2,500 queries; use at most 300 tonight |
| Jina Reader | Free key |
| Anthropic | USD 20 |
| Gemini | Free tier only, so stop on 429 errors |
| YouTube | Free quota |
| Bright Data | Disabled |

An admin page shows the spend so far and what is left.

### 3.7 Read path

`rollup_account` pre-computes daily numbers per account into `rollups_daily`. Feeds use keyset pagination.

## 4. Environment variables

DATABASE_URL, ANTHROPIC_API_KEY, APIFY_TOKEN, SERPER_API_KEY, JINA_API_KEY, GEMINI_API_KEY, YOUTUBE_API_KEY, CRON_SECRET, BLOB_READ_WRITE_TOKEN, TEST_MODE=1. Optional: GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET, GOOGLE_OAUTH_REFRESH_TOKEN, GOOGLE_DRIVE_FOLDER_ID (or GOOGLE_SERVICE_ACCOUNT_JSON plus GOOGLE_SHARED_DRIVE_ID). If a key is missing, show "not configured" and skip that pipeline; never crash.

## 5. How articles are read (critical: get this right)

### 5.1 Discovery: find article URLs

Each source is its own job type.

1. **Outlet feeds:** RSS feeds and sitemaps (the news sitemap where one exists) for every outlet on the media list. This is the backbone for fresh coverage.
2. **Google News RSS:** per collection term, in the en-MY, ms-MY and zh-MY editions. Google News links are **redirect URLs**: resolve each one to the real article URL before storing (follow redirects, or decode the article ID; record the method in `DECISIONS.md`). Never store news.google.com URLs as article URLs.
3. **Serper (Google Search API):** for anything older or targeted, including backfills and test scenarios. Search with a custom date range and `site:` restrictions built from the media list (for example `"Zurich" "MediAsas" site:theedgemalaysia.com`), and also unrestricted searches with `gl=my`. This is how we reach coverage from more than a few weeks ago.
4. **GDELT DOC API:** free, supplementary. Use explicit start and end dates. Treat it as best effort.

Every URL found is canonicalised (strip tracking parameters, resolve amp versions), checked against `rejected_fingerprints` and `items`, and queued for fetching only if new.

### 5.2 Fetch and extract

- Fetch directly with a normal browser user agent and timeouts. Extract with trafilatura (or Mozilla Readability if the repo uses Node): title, author, published date (with a date-extraction fallback), language, lead image, canonical URL and main text.
- **Fallback:** if extraction fails or returns fewer than 300 characters, fetch through **Jina Reader** (`r.jina.ai/<url>`, which renders JavaScript and returns markdown). Use this for Carlist, Piston and other JavaScript-heavy or blocked sites. It replaces the Bright Data Web Unlocker.
- **Paywalls** (The Edge, The Star premium): store the title, the search snippet and the paywall flag. Never try to bypass a paywall. The AI judges these on the title and snippet, and they are marked "partial text".
- Store body_text, a word count, and `extraction_method` (direct | jina | snippet_only), so data quality is visible.

### 5.3 De-duplication and stories

- Exact duplicates: same canonical URL.
- Syndicated copies (for example one Bernama story run by 10 outlets): group them using a near-duplicate check on the body (MinHash/SimHash, or embedding similarity above 0.92) into a `story_cluster`. The dashboard counts pickups and shows the cluster once.

### 5.4 Mention windows: what Claude actually reads

For each item × account match, build the input from:
- the title
- the first 600 characters of the body
- **every paragraph (up to 6) that contains a matched Boolean term or a brand or spokesperson name, plus one paragraph either side**

Cap the total at about 2,500 characters. This stops long articles that mention the client only in paragraph 15 from being misjudged.

### 5.5 Enrichment (relevant items only, one Haiku call, JSON output)

Return:
- summary_en (2 sentences, in English even when the source is Malay or Chinese)
- brand-level sentiment (positive | neutral | negative, with a one-line reason)
- prominence (headline | lead | body | passing)
- number of brand mentions
- spokespeople quoted (name, role, and a quote of 25 words or fewer, verbatim)
- topics
- competitors mentioned
- article type (news | feature | review | opinion | press-release rewrite | interview)
- key-message pull-through (from the account's key messages)
- **press-release pickup**: when the account has an owned press release from the same day ±3, a similarity score and whether the item adds independent commentary

### 5.6 The AI brief (Sonnet)

Generated from enriched items only. Every claim links to its items.

## 6. Social media coverage (media accounts, via Apify)

### 6.1 Primary: account-based collection

For each verified handle in `outlet_handles`, pull posts in a date window and keep the public metrics.

| Platform | Actor | Notes |
| --- | --- | --- |
| Instagram (posts and reels) | `apify/instagram-scraper` | Mode for user posts, with a "newer than" date |
| TikTok | `clockworks/tiktok-scraper` | Profile videos, with an oldest-post date |
| Facebook | `apify/facebook-posts-scraper` | Page URL, with newer-than and older-than dates |
| YouTube | Existing YouTube Data API code | Channel uploads within the window |

Keep actor IDs in a `social_sources` config table so they can be swapped without code changes. If an actor fails a tiny test run (5 results), try the next best-rated actor for that job and record the pick in `DECISIONS.md`.

Then: normalise to items (source_type=social, with outlet_id), match against Boolean searches, run the AI filter and enrich, exactly like articles. The caption, plus the transcript where the actor provides one, is the text the AI reads.

### 6.2 Secondary: keyword discovery

Keyword discovery beyond the media list: TikTok keyword search, Instagram hashtag and reels search, Facebook keyword post search (candidates: `datafinch/facebook-keyword-search-scraper`, `calm_builder/facebook-search-scraper`). Mark results from accounts not on the media list as "discovered", and offer a one-click "add to media list" button.

### 6.3 Stories

For each verified Instagram handle on the media list, `capture_stories` fetches the account's currently active stories. Candidate actors, in order:
1. `instagram-scrapers/instagram-stories-scraper-downloader`
2. `datavoyantlab/instagram-story-downloader`
3. `lance_api/instagram-stories-scraper-api`

Story media URLs expire, so download each file immediately and `put` it into storage under `Client-or-Unassigned/Stories/YYYY-MM-DD/outlet/`. Record it as an item (source_type=story), then run it through matching and the AI filter. For image stories, use Claude vision to read any text on the image. If the AI marks a story irrelevant, delete the file. Stories expire after 24 hours, so they can only be captured going forward, never backfilled. Schedule capture every 6 hours for each outlet.

### 6.4 Webhooks

Start Apify runs asynchronously with a webhook (ACTOR.RUN.SUCCEEDED and FAILED) pointed at `POST /api/webhooks/apify?secret=CRON_SECRET`, which queues `ingest_social_run`. As a fallback, `tick` checks the status of runs older than 3 minutes.

## 7. GEO audit (sample module)

Keep this as specified.

### 7.1 Data

`geo_prompts`, `geo_runs`, `geo_answers` (grounded bool), `geo_mentions` (brand, is_client, position, sentiment_0_100, recommended, quote), `geo_citations` (url, domain, outlet_id when the domain is on the media list, source_type), `site_audits`.

### 7.2 Engines

- **Gemini:** `gemini-2.5-flash` with the `google_search` tool (free tier). On a 429 error, retry once with `gemini-2.5-flash-lite`. If that also fails, run without grounding and store grounded=false.
- **Claude:** `claude-haiku-5-5` with the web search tool (`max_uses: 2`).
- Both engines use one shared interface.

### 7.3 Prompts

Seed 10 per account: 6 in English, 2 in Malay, 2 in Chinese, written as a Malaysian consumer would ask them.

- BMW examples: best luxury car brand in Malaysia; best EV under RM300k in Malaysia; BMW vs Mercedes-Benz aftersales Malaysia; most reliable premium SUV in Malaysia; is the new BMW i3 worth it in Malaysia; kereta mewah terbaik di Malaysia; 马来西亚最值得买的豪华电动车.
- Zurich examples: best car insurance in Malaysia; best takaful provider in Malaysia; fastest claims insurer in Malaysia; best travel insurance Malaysia; what is MediAsas and which insurers offer it; insurans kereta terbaik Malaysia; 马来西亚最好的汽车保险.

Tracked brands:
- BMW (client: BMW, MINI, BMW Motorrad): Mercedes-Benz, Audi, Porsche, BYD, Denza, Volvo, Tesla, Zeekr.
- Zurich (client): Allianz, Etiqa, AIA, Great Eastern, Prudential, Takaful Malaysia, Tokio Marine, Generali, MSIG.

Run each prompt once per engine.

### 7.4 Analysis, metrics and dashboard

Analysis (Haiku, JSON): every tracked brand mentioned, in order. For each one: position, a sentiment score from 0 to 100, whether the answer recommends it, and a quote of 20 words or fewer. Also flag wrong or outdated claims about the client.

Metrics, shown with the client's rank among tracked brands (for example "3/9"): Visibility (% of answers mentioning the client), Share of voice, Avg position, Sentiment (0–100), Recommendation rate, and Sources.

Dashboard (modelled on Peec AI and Profound):
1. KPI row with ranks
2. Competitor table
3. Gemini vs Claude heat map
4. Prompt table that opens each answer, with brands highlighted and citations listed
5. Top cited sources, joined to the media list: "pitch target" = a source cited often where the client has little recent earned coverage
6. Accuracy flags
7. Website audit card
8. A banner stating the sample size and that answers vary between runs

### 7.5 Website audit (deterministic, free)

For bmw.com.my and zurich.com.my, check and score:
- Whether robots.txt allows GPTBot, OAI-SearchBot, ClaudeBot, PerplexityBot and Google-Extended
- Whether llms.txt exists
- Whether the main text is in the HTML without JavaScript
- JSON-LD types (Organization, Product, FAQPage)
- Title, meta description, canonical tag, sitemap
- Whether an About or facts page exists

Each check gets pass, warn or fail and a one-line fix.

### 7.6 Google Drive notes for the storage adapter

- If the Drive account is a personal Gmail, use OAuth (client ID, secret and refresh token) and a folder ID. A service account cannot upload into a personal My Drive, because it has no storage quota.
- If it is Google Workspace, a service account plus a Shared Drive works.
- Either backend can belong to a different Google account from everything else.

## 8. Dashboard design system (UI quality is part of the deliverable)

The dashboard must look sleek, professional and calm, like a top-tier analytics product (think Linear, Vercel or Stripe dashboards). Build the design system **first** (task 3b), so every page inherits it.

### 8.1 Access

There is no login for now; remove or bypass any APP_PASSWORD gate (a proper login comes later). Keep CRON_SECRET on `/api/jobs/*` and `/api/webhooks/*`. The spend guard caps limit any misuse of the "Run now" buttons.

### 8.2 Themes

Provide light and dark themes. They follow the system setting by default, with a sun/moon toggle in the top bar, and the choice is remembered in localStorage (wrapped in try/catch). Implement them as CSS variables on `[data-theme]`; if the repo uses Tailwind, map the tokens into Tailwind's theme. There must be no flash of the wrong theme on load: set the attribute in an inline script in `<head>`.

### 8.3 Colour tokens

The brand blue is **"VoxEureka Blue" #3550E6**: a deep, slightly indigo royal blue, clearly different from BMW's cyan-leaning blue. Every text pairing below passes WCAG AA contrast (checked).

| Token | Light | Dark |
| --- | --- | --- |
| bg | #F7F8FB | #0B1020 |
| surface (cards) | #FFFFFF | #121829 |
| surface-2 (hover, table stripes, inputs) | #F1F3F8 | #1A2236 |
| border | #E3E7EF | #263049 |
| text | #0F172A | #E6EAF2 |
| text-muted | #5B6478 | #9AA4BA |
| primary | #3550E6 | #7C93FF |
| primary-hover | #2A41C4 | #95A8FF |
| primary-soft (selected rows, pills) | #EEF1FF | #1D2650 |
| on-primary (text on primary buttons) | #FFFFFF | #0B1020 |
| positive | #15803D | #4ADE80 |
| negative | #DC2626 | #F87171 |
| warning | #B45309 | #FBBF24 |
| neutral | #64748B | #94A3B8 |
| focus ring | 2px #3550E6 at 40% | 2px #7C93FF at 50% |

Chart palette, in order:

| Theme | Colours |
| --- | --- |
| Light | #3550E6, #0EA5A4, #F59E0B, #8B5CF6, #EC4899, #64748B |
| Dark | #7C93FF, #2DD4BF, #FBBF24, #A78BFA, #F472B6, #94A3B8 |

Colour rules:
- Sentiment always uses the positive, neutral and negative tokens, **plus an icon and a label**, never colour alone.
- Platform badges use monochrome icons (lucide or simple-icons) in text-muted, not each platform's brand colours. That keeps the page calm.
- Use blue sparingly: primary buttons, active navigation, links, the client's series in charts, and focus states. Everything else is neutral.

### 8.4 Typography and spacing

- **Font:** Inter (or Geist) from a self-hosted or Google Fonts link; system fallback.
- **Sizes:** 12 (meta), 13 (tables), 14 (body), 16 (card titles), 20 (page titles), 28 (KPI numbers, semibold). Use tabular numerals for every number.
- **Spacing:** 4px base, using 8, 12, 16, 24 and 32.
- **Cards:** 12px radius and 1px border. In light mode add a very soft shadow (0 1px 2px rgb(15 23 42 / 0.04)); dark mode has no shadow.
- **Content:** maximum width 1440px; 24px gutters.
- **Number formats:** 12.4k, 1.2M, 64%. **Dates:** "8 Dec 2026", in MYT. Relative times ("3h ago") get the exact time on hover.

### 8.5 App shell

- **Left sidebar** (240px, collapsible to 64px icons): logo wordmark "Echo" (small "by VoxEureka" underneath; browser tab title "Echo"; package name `echo`); then Home, Clients (expandable list), Searches, Media list, Triage (with a count badge), Test scenarios, Admin. On phones it becomes a hamburger drawer.
- **Top bar:** client switcher (combobox), date-range picker (presets 24h, 7d, 30d, 90d, Custom), a global search, the theme toggle, and the "Run now" menu.
- **Detail drawer:** clicking any item opens a right-side drawer (560px) with the full article or post, AI verdict and reason, enrichment, matched searches, metrics and a link to the original. It does not navigate away. Esc closes it; J and K move through items.

### 8.6 Client overview, top to bottom

1. **AI brief card:** five bullets, each linking to its items, with a "regenerate" button and the time it was generated.
2. **KPI row (4 cards):** Earned coverage (items), Share of voice, Net sentiment, AI visibility. Each card shows the big number, the change against the previous period (an arrow, coloured by whether it's good or bad), and a 30-day sparkline.
3. **Coverage over time:** stacked bars by channel (articles, Instagram, Facebook, TikTok, YouTube), with a sentiment line on a second axis toggle. Clicking a bar filters the feed.
4. **Two columns:** "Top stories" (story clusters, with pickup counts and outlet logos as initials) and "Top social posts" (a thumbnail grid with views and engagement).
5. **Top outlets table:** outlet, tier, items, reach proxy, sentiment split mini-bar.
6. **GEO snapshot:** visibility and rank against competitors, with a link to the GEO tab.

### 8.7 Other pages

- **Feed (Articles and Social tabs):** a dense list with a filter bar of chips (platform, outlet, tier, sentiment, prominence, language, verdict) and saved views. Each row shows the outlet avatar, headline or caption, summary, sentiment pill and metrics. Load more with infinite scroll.
- **Search editor:** a code editor (CodeMirror) with Boolean syntax highlighting and inline warnings on the left. On the right: the live match count, the top 20 preview, a +added/−removed diff against the saved version, and the version history with revert.
- **Triage:** a split view, list on the left and detail on the right, with large R (relevant) and X (irrelevant) buttons plus their keyboard shortcuts, and a progress bar.
- **Media list:** a data table with sticky header, inline editing, platform columns with verified ticks, and CSV import and export.
- **Test scenarios:** a scorecard per scenario: overall recall and precision as large numbers, per-platform progress bars against the target line, and a "missed items" table with reasons.
- **GEO:** the layout from section 7.4, using the same card and table components.
- **Stories:** a 9:16 thumbnail grid grouped by outlet and day; click to play or view in the drawer.

### 8.8 States and polish

- **Loading:** skeleton loaders, never spinners on a blank page.
- **Empty:** an icon, one sentence and a primary "Collect now" button.
- **Error:** the message and a retry button. A missing key shows a "Not configured" badge.
- **Toasts** confirm actions ("Search saved; 34 added, 12 removed").
- **Motion:** 150ms ease transitions on hover and the drawer; nothing flashy.
- **Charts:** no 3D and no pies. One small donut is allowed for sentiment split. Subtle gridlines, axis labels in text-muted, tooltips with exact values, and the client's series in primary with competitors in neutral or palette colours.
- **Accessibility:** visible focus rings, keyboard navigation, aria labels on icon buttons, and charts with a text summary.
- **Responsive:** checked at 1280, 1440 and 390 widths. KPI cards drop to 2 columns, then 1.

### 8.9 Self-check

After the UI pass, if Playwright is available, take screenshots of every page in both themes at 1440 and 390 widths and fix any overflow, clipped text, low contrast or misalignment. List the screenshots in `REVIEW.md`.

## 9. Media list seed

Seed these. The handles below were supplied by Thanuj and are already verified.

| Outlet | Type | Website | Instagram | Facebook | TikTok | YouTube |
| --- | --- | --- | --- | --- | --- | --- |
| Carlist.my | motoring | carlist.my | carlistmy | Carlist.my | carlistmy | @carlist_my |
| Hans Cheong (Carlist editor) | journalist | (none) | hans.cheong.my | (none) | (none) | (none) |
| Paul Tan's Automotive News | motoring | paultan.org | paultancars | paultanautonews | paultancars | @paultanautonews |
| Careta.my | motoring | careta.my | careta_malaysia | caretadotmy | caretamalaysia | @CaretaTV |
| Hezeri Samsuri | journalist | (none) | hezerisamsuri | hezeri.samsuri.2025 | (none) | (none) |
| SoyaCincau | tech_lifestyle | soyacincau.com | mysoyacincau | mysoyacincau | soyacincautiktok | @soyacincautv |

Also seed (website and RSS; social handles to be resolved and marked verified=false): The Star, New Straits Times, Malay Mail, Free Malaysia Today, Bernama, Malaysiakini, The Edge Malaysia, theSun, Business Today, The Malaysian Reserve, Focus Malaysia, Berita Harian, Harian Metro, Sinar Harian, Utusan Malaysia, Kosmo, RTM Berita, Sin Chew Daily, China Press, Oriental Daily, Nanyang Siang Pau, Insurance Info (insuranceinfo.com.my), Marketech APAC, Insurance Asia, Asia Insurance Review, Juniper's Journal, WapCar, Piston (thepistonshow.com), Zigwheels, BigWheels, Autofreaks, Motoqar, Roda Roda.

Owned (never counted as earned): bmw.com.my, mini.my, zurich.com.my, and the brands' own social accounts.

### 9.1 Full media list import (`data/media_list.xlsx`)

The agency's master media list is in `data/media_list.xlsx` (seven tabs: Lifestyle (Mags), Lifestyle (Online), Auto, Lifestyle (Newspaper), Business, TV & Broadcast, Tech). Write `scripts/import_media_list.py` and run it once in Task 1, after the six seeds above:
- Each tab has a name column, then WEBSITE, FACEBOOK, INSTAGRAM, X, YOUTUBE and TIKTOK (Lifestyle (Online) has two Instagram columns; use whichever is filled). The header row is the row whose cell says FACEBOOK. Sub-section labels sit in merged cells in column A (e.g. language).
- Skip: rows with no name; the legend rows at the bottom; and rows whose name cell is filled with a legend colour (yellow = publication not found, red = no longer in publication, plus the "Repeated" colour). Mark "Personal accounts/channels" rows as type=journalist.
- Website → `outlet_domains` (strip to the bare domain, keep a path such as `/cbt` or `/cn` as a section hint). Social URLs → `outlet_handles` (parse the handle from the URL), verified=false. The six handles above stay verified=true and win on conflict.
- Tab → `outlets.beat` (lifestyle, auto, business, broadcast, tech). The language label in column A → `outlets.language`.
- There is a TIKTOK column (right of YOUTUBE). Parse `tiktok.com/@handle` into `outlet_handles` (platform=tiktok, verified=true — each was checked against the live profile). Blank means no account was found; do not guess handles.
- Import must be idempotent (upsert on normalised outlet name + domain). Log the counts: outlets, domains, handles, rows skipped.

## 10. Test scenarios (the definition of "working")

Build `/admin/scenarios` to run each scenario end to end with TEST_MODE caps and score it against its ground truth. Show recall (ground-truth items found, by URL match after canonicalisation), precision (items kept that an AI judge plus the ground truth agree are on-topic), per-platform counts, and every missed URL with the reason (not collected, filtered by Boolean, rejected by AI, or extraction failed). Save each run's score so improvements are visible.

### Scenario A: BMW, "New BMW i3 and M350 media drive in France", social-first

| Parameter | Value |
| --- | --- |
| Window | 18 October to 23 November 2026, MYT |
| Media accounts | Carlist.my, Hans Cheong, Paul Tan's Automotive News, Careta.my, Hezeri Samsuri, SoyaCincau, on every platform each has (section 9) |
| Search | The BMW campaign search in section 11.3, scoped to the media list |
| Ground truth | `tests/ground_truth/bmw_france_drive.xlsx`, Thanuj's coverage tracker. If it is missing, use the counts below and mark the scenario "partial truth". |

Expected results:
- About 75 social items: Facebook 24, Instagram 22, YouTube 15, TikTok 14. About 17 of the 75 are iX4 content.
- Joint Carlist × Hans Cheong posts are counted once.
- Paul Tan has iX4 content only, with no i3 or M350 drive content.
- Very few articles.

Must exclude:
- Reveal content from 29 September to 1 October
- BMW Motorrad posts
- Battery-recycling posts
- Careta's Denza D9 short
- Hezeri's coach-driver post

Pass targets (recall):

| Platform | Target |
| --- | --- |
| YouTube | 90% or more |
| TikTok | 80% or more |
| Instagram | 70% or more |
| Facebook | 50% or more |

Facebook is the weakest source, so report its misses honestly. Precision should be 90% or more, and metrics should be within 15% of the tracker (numbers have grown since).

### Scenario B: Zurich, "2 September 2026 campaign launch and MediAsas comments", articles-first

| Parameter | Value |
| --- | --- |
| Window | 2 to 10 September 2026, MYT |
| Collection | Serper with that date range, using the Zurich v2 search terms and the MediAsas issue search, plus `site:` searches across the media list; also GDELT for the same dates |
| Ground truth | `tests/ground_truth/zurich_sep2.csv`. If Thanuj adds a Meltwater export, use that; otherwise seed this file with the URLs below |

Ground-truth URLs to seed:
- theedgemalaysia.com/node/816617 (2 Sept; MediAsas; Junior Cho quoted)
- berita.rtm.gov.my/niaga/senarai-berita-niaga/senarai-artikel/mediasas-langkah-positif-tingkat-akses-insurans-kesihatan-rakyat/ (2 Sept; Malay; MediAsas)
- thestar.com.my/metro/metro-news/2026/09/04/zurich-malaysia-launches-two-new-products (4 Sept)
- insuranceinfo.com.my/zurich-malaysia-unveils-ready-for-every-change-as-next-chapter-of-brand-campaign/ (3 Sept)
- thesun.my/spotlight/zurich-malaysia-refreshes-brand-campaign-with-focus-on-changing-customer-needs/ (9 Sept)
- marketech-apac.com/zurich-malaysia-evolves-care-for-what-matters-with-ready-for-every-change-campaign/ (9 Sept)
- junipersjournal.com/zurich-malaysia-reimagines-care-for-what-matters-through-lifes-constant-changes/ (2 Sept)
- **Owned:** zurich.com.my/about-zurich/zurich-in-the-news/2026/2026-09-02 (the press release; it must be tagged owned and excluded from earned counts)

Expected tags:
- Every earned item has Junior Cho as a quoted spokesperson.
- Topics include "Ready For Every Change" campaign, MediAsas, Travel Guard Pro / travel protection, and critical illness campaign.
- Sentiment is positive or neutral.
- Items quoting Junior Cho on MediAsas are tagged as **independent commentary**, not a press-release rewrite (MediAsas is not in the press release).
- At least one Malay item is summarised in English.

Pass targets: recall 80% or more of the ground truth; the owned release excluded; all spokesperson and topic tags present on at least 80% of items.

## 11. Boolean searches

Seed each account with **two versions** of its Company search: v1 exactly as supplied (for the version-history demo), and v2, which is active. Also seed the campaign and issue searches in 11.3.

Parser rules:
- AND, OR and NOT, with operators case-insensitive; two terms side by side with no operator count as AND (with a warning)
- Straight and curly quotes; a `*` suffix wildcard
- `NEAR/n` between any sub-expressions, using token positions
- `caseSensitive:(...)`
- Chinese matched by substring (characters ÷ 2 as the word distance for NEAR)
- `!!comments!!` ignored; errors give a position and never crash
- **New fields:**
  - `country:my` is true when the item comes from a Malaysian outlet, a media-list outlet, or a .my domain
  - `source:medialist` is true when the item's outlet is on the media list
  - `source:<outlet-slug>` matches one outlet
  - `platform:(instagram OR tiktok OR facebook OR youtube OR web)` matches by platform
  - `sourceID:` is ignored with a warning

### 11.1 BMW Group Malaysia

v1, as supplied (the original typos are kept on purpose):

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

v2, active. Changes from v1:
- Typos fixed: the curly quote, "BMWM340i" changed to "BMW M340i", and the missing OR after "MINI品牌"
- Operators normalised
- The Neue Klasse models added to both model lists: "BMW i3", "BMW i3 50 xDrive", "BMW M350", "BMW M350 xDrive", "BMW iX4", "BMW iX3 L", "Neue Klasse", "BMW 3 Series", plus i3, M350 and iX4 in the short lists. **v1 contains none of these, so it would miss Scenario A.**
- The Meltwater source IDs replaced with `source:medialist`

=== BMW V2 START ===
(("BMW Group Malaysia" OR "BMW Malaysia" OR "MINI Malaysia" OR "马来西亚MINI" OR "大马MINI" OR "BMW Motorrad Malaysia" OR "大马BMW集团" OR "马来西亚BMW集团" OR "大马 BMW 集团" OR "马来西亚 BMW 集团" OR "大马宝马集团" OR "马来西亚宝马集团" OR "大马宝马集团" OR "马来西亚宝马集团" OR "ENvision.NEXT")

OR

!!Link to name of country!!
(
(("BMW Group" OR "BMW Motorrad" OR "BMW Shorties" OR "BMW Concept" OR "BMW i" OR "Retail.NEXT" OR "Envision.NEXT" OR "BMW Charging" OR "BMW Wallbox" OR "BMW i Wallbox" OR "BMW 330e" OR "BMW 530e" OR "BMW 740Le" OR "BMW M" OR "BMW M2" OR "BMW M3" OR "BMW M4" OR "BMW M5" OR "BMW M6" OR "BMW M8" OR "BMW M340i" OR "BMW X1" OR "BMW X2" OR "BMW X3" OR "BMW X4" OR "BMW X5" OR "BMW X6" OR "BMW X7" OR "BMW i3s" OR "BMW i8 Coupe" OR "BMW i8 Roadster" OR "BMW iX" OR "BMW iX1" OR "BMW iX2" OR "BMW iX3" OR "BMW XM" OR "BMW Z4" OR "BMW i4" OR "BMW i5" OR "BMW i7" OR "BMW i8" OR "BMW i3" OR "BMW i3 50 xDrive" OR "BMW M350" OR "BMW M350 xDrive" OR "BMW iX4" OR "BMW iX3 L" OR "Neue Klasse" OR "BMW 3 Series" OR "MINI Countryman" OR "MINI Clubman" OR "MINI Aceman" OR "MINI Paceman" OR "MINI Cooper S" OR "MINI Cooper SE" OR "MINI Electric" OR "MINI 3 Door" OR "MINI 5 Door" OR "MINI Convertible" OR "MINI Hatch" OR "MINI John Cooper Works" OR "MINI JCW" OR "John Cooper Works" OR "Clubhouse")

OR

(("1 Series" OR "2 Series" OR "3 Series" OR "4 Series" OR "5 Series" OR "6 Series" OR "7 Series" OR "8 Series" OR "i Series" OR "X Series" OR "Shorties" OR "HP4 Race" OR "S 1000 RR" OR "R 1200 RS" OR "K 1600 B" OR "K 1600 Grand America" OR "K 1600 GTL" OR "K 1600 GT" OR "R 1200 RT" OR "R 1200 R" OR "S 1000 R" OR "G 310 R" OR "R nineT" OR "R nineT Pure" OR "R nineT Racer" OR "R nineT Scrambler" OR "R nineT Urban GS" OR "R 1200 GS Adventure" OR "R 1200 GS" OR "S 1000 XR" OR "F 850 GS" OR "G 310 GS" OR "C 650 Sport" OR "C 650 GT" OR "C 400 GT" OR "C 400 X" OR "R 1250 RT" OR "F 750 GS" OR "S 1000 RR" OR "R 18 First Edition" OR "CE 02" OR "CE 04" OR "CE02" OR "CE04" OR "iX" OR "iX1" OR "iX2" OR "iX3" OR "i4" OR "i5" OR "i7" OR "i8" OR "i3" OR "M350" OR "iX4" OR "XM" OR "Z4" OR "Sports Activity Vehicle" OR "SAV" OR "Sports Activity Coupe" OR "SAC") NEAR/10 "BMW")

OR

(("Sashi Ambi" OR "Sashi Ambihaipahan" OR "Benjamin Nagel" OR "Matthias Schlesiger" OR "Linnet Yew" OR "David Kim" OR "Tan Ju-Leen" OR "Florian Kuenstner") NEAR/20 ("BMW" OR "MINI" OR "Motorrad"))

OR

(("recall" OR "fire" OR "thermal runaway" OR "airbag" OR "expensive" OR "not worth" OR "overrated" OR "tyre blowup" OR "headlamps" OR "service" OR "aftersales") NEAR/20 ("BMW" OR "MINI" OR "Motorrad")))

NEAR/10
(Malaysia* OR Malay OR "Msia" OR "M'sia" OR 马来西亚 OR 馬來西亞 OR "🇲🇾"))

OR


!!Link to language and location!!
((("BMW Group" OR "BMW集团" OR "BMW 集团" OR "BMW Motorrad" OR "BMW Shorties" OR "BMW Concept" OR "BMW i" OR "Retail.NEXT" OR "Envision.NEXT" OR "BMW Charging" OR "BMW Wallbox" OR "BMW i Wallbox" OR "BMW 330e" OR "BMW 530e" OR "BMW 740Le" OR "BMW M" OR "BMW M2" OR "BMW M3" OR "BMW M4" OR "BMW M5" OR "BMW M6" OR "BMW M8" OR "BMW M340i" OR "BMW X1" OR "BMW X2" OR "BMW X3" OR "BMW X4" OR "BMW X5" OR "BMW X6" OR "BMW X7" OR "BMW i3s" OR "BMW i8 Coupe" OR "BMW i8 Roadster" OR "BMW iX" OR "BMW iX1" OR "BMW iX2" OR "BMW iX3" OR "BMW XM" OR "BMW Z4" OR "BMW i4" OR "BMW i5" OR "BMW i7" OR "BMW i8" OR "BMW i3" OR "BMW i3 50 xDrive" OR "BMW M350" OR "BMW M350 xDrive" OR "BMW iX4" OR "BMW iX3 L" OR "Neue Klasse" OR "BMW 3 Series" OR "MINI品牌" OR "MINI Countryman" OR "MINI Clubman" OR "MINI Aceman" OR "MINI Paceman" OR "MINI Cooper S" OR "MINI Cooper SE" OR "MINI Electric" OR "MINI 3 Door" OR "MINI 5 Door" OR "MINI Convertible" OR "MINI Hatch" OR "MINI John Cooper Works" OR "MINI JCW" OR "John Cooper Works" OR "218 Gran Coupe")

OR

(("1 Series" OR "2 Series" OR "3 Series" OR "4 Series" OR "5 Series" OR "6 Series" OR "7 Series" OR "8 Series" OR "i Series" OR "X Series" OR "Shorties" OR "HP4 Race" OR "S 1000 RR" OR "R 1200 RS" OR "K 1600 B" OR "K 1600 Grand America" OR "K 1600 GTL" OR "K 1600 GT" OR "R 1200 RT" OR "R 1200 R" OR "S 1000 R" OR "G 310 R" OR "R nineT" OR "R nineT Pure" OR "R nineT Racer" OR "R nineT Scrambler" OR "R nineT Urban GS" OR "R 1200 GS Adventure" OR "R 1200 GS" OR "S 1000 XR" OR "F 850 GS" OR "G 310 GS" OR "C 650 Sport" OR "C 650 GT" OR "C 400 GT" OR "C 400 X" OR "R 1250 RT" OR "F 750 GS" OR "S 1000 RR" OR "R 18 First Edition" OR "CE 02" OR "CE 04" OR "CE02" OR "CE04" OR "iX" OR "iX1" OR "iX2" OR "iX3" OR "i4" OR "i5" OR "i7" OR "i8" OR "i3" OR "M350" OR "iX4" OR "XM" OR "Z4" OR "Sports Activity Vehicle" OR "SAV" OR "Sports Activity Coupe" OR "SAC") NEAR/20 "BMW")

OR

(("Sashi Ambi" OR "Sashi Ambihaipahan" OR "Benjamin Nagel" OR "Matthias Schlesiger" OR "Linnet Yew" OR "David Kim" OR "Tan Ju-Leen" OR "Florian Kuenstner") NEAR/20 ("BMW" OR caseSensitive:(MINI) OR "Motorrad"))

OR

(("recall" OR "fire" OR "thermal runaway" OR "airbag" OR "expensive" OR "not worth" OR "overrated" OR "tyre blowup" OR "headlamps" OR "service" OR "aftersales") NEAR/20 ("BMW" OR caseSensitive:(MINI) OR "Motorrad")))))

AND
(country:my OR source:medialist)
=== BMW V2 END ===

### 11.2 Zurich Malaysia

v1, as supplied (the end of the NOT block was completed by Claude because the original was cut off):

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

v2, active. Changes from v1:
- Added MediAsas and Medi Asas near Zurich, plus Travel Guard Pro and Urban Climate Resilience
- Added Erin Hwang as a spokesperson
- Added the Chinese name 苏黎世 near Malaysia terms, and "insurans" as a Malay insurance term

=== ZURICH V2 START ===
(
  "Zurich Malaysia" OR "Zurich Insurance Malaysia" OR
  "Zurich General Insurance Malaysia" OR "Zurich Life Insurance Malaysia" OR
  "Zurich General Takaful Malaysia" OR "Zurich Takaful Malaysia" OR
  "Zurich Takaful" OR ZGIMB OR ZLIMB OR ZGTMB OR ZTMB OR
  "苏黎世马来西亚" OR "大马苏黎世"
)
OR
(
  "Zurich" NEAR/10 (
    "Malaysia" OR "Malaysian" OR "Kuala Lumpur" OR "takaful" OR
    "Bank Negara" OR BNM OR PIAM OR LIAM OR "Ringgit" OR "MediAsas" OR "Medi Asas"
  )
)
OR
(
  "苏黎世" NEAR/10 ("马来西亚" OR "大马" OR "保险" OR "国家银行")
)
OR
(
  "Care For What Matters" OR "Ready For Every Change" OR
  "Zurich EduMax" OR "Takaful ProAspire" OR "Z Buddy" OR
  "Zurich Wallet Protection" OR "Cyber Fraud Protect" OR
  "Z-Alliance Cyber Protect" OR "Zurich Education Planner" OR
  "Zurich Cares" OR "Travel Guard Pro" OR "Urban Climate Resilience"
)
OR
(
  (
    "Junior Cho" OR "Pauline Teoh" OR "Nur Fatihah Mustafa" OR
    "Shamsul Azman" OR "Teo Mye Lene" OR "Anthony Seeto" OR
    "Randhir Singh" OR "Teresa Wong" OR "Evelyn Ng" OR
    "Ally Robertson" OR "Foo Chuen Hou" OR "Erin Hwang"
  )
  AND ("Zurich" OR "takaful" OR "insurance" OR "insurer" OR "insurans" OR "苏黎世")
)
NOT
(
  "Zurich Airport" OR "Zürich Airport" OR "Zurich Classic" OR
  "FC Zurich" OR "FC Zürich" OR "Zurich Film Festival" OR "Lake Zurich" OR
  "Zurich Marathon" OR "Zurich, Switzerland"
)
=== ZURICH V2 END ===

### 11.3 Scenario searches

BMW campaign search "Neue Klasse 3 Series media drive (France, Oct 2026)":
("BMW i3" OR "i3 50" OR "BMW M350" OR "M350" OR "Neue Klasse" OR "BMW iX4" OR "iX4" OR "new 3 Series" OR "3 Series baharu" OR "全新3系" OR "宝马i3" OR "Marseille" OR "Aix-en-Provence")
AND source:medialist
NOT ("BMW Motorrad" OR Motorrad OR "battery recycling" OR Denza OR "i3s" OR "i3 L")

Zurich issue search "MediAsas commentary":
("MediAsas" OR "Medi Asas" OR "MediAsas plan")
AND ("Zurich" OR "Junior Cho" OR "苏黎世")

## 12. TASK QUEUE (in order; times are MYT)

| # | Task | Budget | Acceptance test |
| --- | --- | --- | --- |
| 1 | Audit the repo and write `STATUS.md` with evidence | 15 min | `STATUS.md` exists with a pass/fail line per feature |
| 2 | Job queue, tick endpoint, spend guard, TEST_MODE, health page | 30 min | A dummy job runs; a retry works; tests pass |
| 3 | Media list: tables, seed, Media list page, CSV import/export, owned tagging | 25 min | 39+ outlets seeded; the 6 BMW-scenario outlets have verified handles |
| 3b | Design system: tokens, light and dark theme with toggle, app shell (sidebar, top bar, detail drawer), shared components (cards, KPI card, tables, pills, skeletons, empty states); remove the password gate | 25 min | Both themes render the shell with no theme flash; contrast tokens exactly as in 8.3 |
| 4 | Article pipeline: discovery (feeds, Google News with resolved links, Serper date-range, GDELT), fetch and extract with Jina fallback, de-duplication and clusters | 40 min | 200+ fresh articles with body text; under 10% snippet-only; no news.google.com URLs stored |
| 5 | Boolean v1/v2 plus new fields; matching; AI filter with mention windows; enrichment | 35 min | Both v2 searches parse; enrichment JSON stored for relevant items |
| 6 | Social account-based collection (Apify) plus YouTube for media-list handles, by date window | 40 min | Posts with metrics from all 4 platforms for at least 3 of the 6 outlets |
| 7 | Scenarios page and ground-truth scoring; run Scenario B, then Scenario A | 35 min | Both scenarios scored; misses explained; scores in `REVIEW.md` |
| 8 | GEO module (prompts, engines, analysis, metrics, site audit) and its dashboard | 40 min | Answers from at least 1 engine for both accounts; metrics and site audit shown |
| 9 | Stories: capture plus storage for media-list Instagram handles | 25 min | At least 1 story file saved and viewable from a media-list account |
| 10 | UI pass across all pages to section 8 (client overview, feeds, editor, triage, media list, scenarios, GEO, stories); screenshot self-check; production deploy; `REVIEW.md` and `DEMO.md` | 45 min | Every page matches section 8 in both themes at 1440 and 390 widths; the production URL works |

If you are short of time: finish tasks 1–3b, 4–7 and 10 first. GEO (8) and stories (9) are next in priority.

## 13. DEMO.md outline (8 minutes)

1. The media list: the library of outlets with their sites and social accounts.
2. Scenario B (Zurich, 2 September): the articles found; Junior Cho's MediAsas quotes surfaced as independent commentary; the owned press release excluded; the recall score.
3. The Boolean editor: open BMW v1 against v2 and show why v1 misses the i3 and M350 (the diff in matches).
4. Scenario A (BMW France drive): social coverage by outlet and platform with metrics; the recall score per platform against the manual tracker.
5. Triage: decide 3 items with the keyboard.
6. A captured story opened from storage.
7. GEO: KPI row, competitor table, one answer with its citations, pitch targets, website audit.
8. Admin: spend and health.
