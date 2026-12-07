# VoxEureka Monitor

In-house, AI-native media monitoring prototype for VoxEureka (BMW Group Malaysia, Zurich Malaysia).
Spec: [CLAUDE.md](CLAUDE.md) · decisions: [DECISIONS.md](DECISIONS.md) · demo script: [DEMO.md](DEMO.md).

Stack: Python 3.13, Flask, HTMX, Chart.js, PostgreSQL (Vercel Postgres / Neon), Vercel (Python runtime + Cron),
Anthropic API, Bright Data Web Scraper API, YouTube Data API.

## Deploy on Vercel
1. Import this repository in Vercel (framework preset: Other; it detects Python from `pyproject.toml`, entrypoint `wsgi:app`).
2. Storage → create a **Postgres (Neon)** database and connect it to the project. This sets `DATABASE_URL` / `POSTGRES_URL`.
3. Project → Settings → Environment Variables:
   `ANTHROPIC_API_KEY`, `BRIGHTDATA_API_KEY`, `YOUTUBE_API_KEY`, `CRON_SECRET` (any long random string),
   optional `APP_PASSWORD`, `GOOGLE_SERVICE_ACCOUNT_JSON`, `GOOGLE_SHARED_DRIVE_ID` (stretch features, unused so far),
   optional `BD_DATASET_FACEBOOK_POSTS`, `BD_DATASET_INSTAGRAM_POSTS`, `BD_DATASET_TIKTOK_POSTS` to override the Bright Data dataset IDs.
4. Deploy, open the site, and press **Create schema and seed accounts** (tick "Include labelled sample data" for the demo).
5. Admin → confirm the tracked social accounts, then run "News 7-day backfill", "Social" and "Run AI filter".
6. Scheduling: `vercel.json` runs the jobs daily (Hobby limit). For 15-minute news / 2-hour social polling, add repository
   secrets `APP_URL` and `CRON_SECRET` so `.github/workflows/scheduler.yml` calls the cron endpoints, or move to Vercel Pro
   and tighten the `vercel.json` schedules.

## Run locally
```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt pytest
export DATABASE_URL=postgresql://localhost/vox
python scripts/init_db.py --samples
flask --app wsgi run
python scripts/run_job.py backfill   # needs network access; filter needs ANTHROPIC_API_KEY
pytest                               # set TEST_DATABASE_URL to a throwaway DB for the integration tests
```
