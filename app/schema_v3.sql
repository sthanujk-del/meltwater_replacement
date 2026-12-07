-- Echo v3 additions. Idempotent: applied on first tick / admin init of each instance.
CREATE TABLE IF NOT EXISTS jobs (
  id BIGSERIAL PRIMARY KEY,
  type TEXT NOT NULL,
  payload JSONB NOT NULL DEFAULT '{}',
  dedupe_key TEXT UNIQUE,
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','failed')),
  attempts INT NOT NULL DEFAULT 0,
  priority INT NOT NULL DEFAULT 5,
  run_after TIMESTAMPTZ NOT NULL DEFAULT now(),
  locked_at TIMESTAMPTZ,
  last_error TEXT,
  result JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS jobs_claim_idx ON jobs (status, priority, run_after);
CREATE TABLE IF NOT EXISTS ticks (
  id BIGSERIAL PRIMARY KEY,
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  source TEXT,
  jobs_run INT NOT NULL DEFAULT 0,
  seconds REAL,
  error TEXT
);

-- Media list (spec 3.2)
CREATE TABLE IF NOT EXISTS media_outlets (
  id SERIAL PRIMARY KEY,
  name TEXT NOT NULL,
  name_key TEXT NOT NULL,                 -- normalised name for idempotent import
  slug TEXT UNIQUE,
  type TEXT NOT NULL DEFAULT 'digital_news',
  language TEXT,
  tier INT NOT NULL DEFAULT 2,
  beat TEXT,
  website TEXT,
  rss_urls TEXT[] NOT NULL DEFAULT '{}',
  sitemap_url TEXT,
  paywall TEXT NOT NULL DEFAULT 'none' CHECK (paywall IN ('none','metered','hard')),
  instagram TEXT, facebook TEXT, tiktok TEXT, youtube TEXT, x TEXT,
  country TEXT NOT NULL DEFAULT 'MY',
  notes TEXT,
  source TEXT NOT NULL DEFAULT 'seed',    -- seed | xlsx | csv | discovered | manual
  active BOOLEAN NOT NULL DEFAULT TRUE,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS media_outlets_key_idx ON media_outlets (name_key, COALESCE(website, ''));
CREATE TABLE IF NOT EXISTS outlet_domains (
  outlet_id INT NOT NULL REFERENCES media_outlets(id) ON DELETE CASCADE,
  domain TEXT NOT NULL,
  section_hint TEXT,
  PRIMARY KEY (domain, outlet_id)
);
CREATE TABLE IF NOT EXISTS outlet_handles (
  id SERIAL PRIMARY KEY,
  outlet_id INT NOT NULL REFERENCES media_outlets(id) ON DELETE CASCADE,
  platform TEXT NOT NULL,
  handle TEXT NOT NULL,
  url TEXT,
  verified BOOLEAN NOT NULL DEFAULT FALSE,
  checked_at TIMESTAMPTZ,
  check_note TEXT,
  UNIQUE (outlet_id, platform, handle)
);
CREATE INDEX IF NOT EXISTS outlet_handles_lookup ON outlet_handles (platform, lower(handle));
CREATE TABLE IF NOT EXISTS client_owned_domains (
  account_id INT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  domain TEXT NOT NULL,
  PRIMARY KEY (account_id, domain)
);
CREATE TABLE IF NOT EXISTS client_owned_handles (
  account_id INT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  platform TEXT NOT NULL,
  handle TEXT NOT NULL,
  PRIMARY KEY (account_id, platform, handle)
);

-- Item extensions (articles read properly, owned vs earned, stories)
ALTER TABLE items DROP CONSTRAINT IF EXISTS items_source_type_check;
ALTER TABLE items ADD CONSTRAINT items_source_type_check CHECK (source_type IN ('news','social','story'));
ALTER TABLE items ADD COLUMN IF NOT EXISTS outlet_id INT REFERENCES media_outlets(id) ON DELETE SET NULL;
ALTER TABLE items ADD COLUMN IF NOT EXISTS owned_by INT REFERENCES accounts(id) ON DELETE SET NULL;
ALTER TABLE items ADD COLUMN IF NOT EXISTS extraction_method TEXT;   -- direct | jina | snippet_only | caption
ALTER TABLE items ADD COLUMN IF NOT EXISTS word_count INT;
ALTER TABLE items ADD COLUMN IF NOT EXISTS paywall BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE items ADD COLUMN IF NOT EXISTS author TEXT;
ALTER TABLE items ADD COLUMN IF NOT EXISTS lead_image TEXT;
ALTER TABLE items ADD COLUMN IF NOT EXISTS canonical_url TEXT;
ALTER TABLE items ADD COLUMN IF NOT EXISTS story_cluster_id BIGINT;
ALTER TABLE items ADD COLUMN IF NOT EXISTS simhash BIGINT;
ALTER TABLE items ADD COLUMN IF NOT EXISTS discovered_via TEXT;      -- rss | google_news | serper | gdelt | apify | youtube | scenario
ALTER TABLE items ADD COLUMN IF NOT EXISTS is_discovered BOOLEAN NOT NULL DEFAULT FALSE;  -- social: account not on media list
ALTER TABLE items ADD COLUMN IF NOT EXISTS storage_url TEXT;        -- stories
CREATE INDEX IF NOT EXISTS items_outlet_idx ON items (outlet_id);
CREATE INDEX IF NOT EXISTS items_cluster_idx ON items (story_cluster_id);
ALTER TABLE searches DROP CONSTRAINT IF EXISTS searches_category_check;
ALTER TABLE searches ADD CONSTRAINT searches_category_check
  CHECK (category IN ('company','competitor','industry','spokesperson','issues','campaign'));
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS key_messages TEXT[] NOT NULL DEFAULT '{}';
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS spokespeople TEXT[] NOT NULL DEFAULT '{}';
ALTER TABLE ai_verdicts ADD COLUMN IF NOT EXISTS enrichment JSONB;
ALTER TABLE ai_verdicts ADD COLUMN IF NOT EXISTS input_chars INT;

-- Article discovery → fetch queue (spec 5.1/5.2)
CREATE TABLE IF NOT EXISTS pending_urls (
  id BIGSERIAL PRIMARY KEY,
  url TEXT NOT NULL,
  url_hash TEXT UNIQUE NOT NULL,
  source TEXT NOT NULL,              -- rss | sitemap | google_news | serper | gdelt | scenario
  outlet_id INT,
  title_hint TEXT,
  snippet TEXT,
  published_hint TIMESTAMPTZ,
  status TEXT NOT NULL DEFAULT 'pending',   -- pending | done | failed | skipped
  attempts INT NOT NULL DEFAULT 0,
  item_id BIGINT,
  note TEXT,
  tag TEXT,                          -- e.g. scenario key
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS pending_urls_status_idx ON pending_urls (status, created_at);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v JSONB, updated_at TIMESTAMPTZ NOT NULL DEFAULT now());

-- Task 6: social collection via Apify (spec 6)
CREATE TABLE IF NOT EXISTS social_sources (
  id SERIAL PRIMARY KEY,
  platform TEXT NOT NULL,
  purpose TEXT NOT NULL,            -- posts | keyword | stories
  actor TEXT NOT NULL,
  price_per_result NUMERIC NOT NULL DEFAULT 0.005,
  rank INT NOT NULL DEFAULT 1,      -- lower = tried first
  active BOOLEAN NOT NULL DEFAULT TRUE,
  note TEXT,
  UNIQUE (platform, purpose, actor)
);
CREATE TABLE IF NOT EXISTS apify_runs (
  run_id TEXT PRIMARY KEY,
  actor TEXT NOT NULL,
  platform TEXT NOT NULL,
  purpose TEXT NOT NULL,
  tag TEXT,
  payload JSONB,
  status TEXT NOT NULL DEFAULT 'RUNNING',
  dataset_id TEXT,
  est_usd NUMERIC DEFAULT 0,
  cost_usd NUMERIC,
  items_found INT,
  items_new INT,
  ingested BOOLEAN NOT NULL DEFAULT FALSE,
  error TEXT,
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS apify_runs_open ON apify_runs (ingested, started_at);
