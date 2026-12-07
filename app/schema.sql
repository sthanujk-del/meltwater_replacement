-- Idempotent schema. Safe to run on every deploy / init.
CREATE TABLE IF NOT EXISTS accounts (
  id SERIAL PRIMARY KEY,
  name TEXT NOT NULL,
  slug TEXT UNIQUE NOT NULL,
  relevance_brief TEXT NOT NULL DEFAULT '',
  false_positives TEXT NOT NULL DEFAULT '',
  competitors TEXT[] NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS collection_terms (
  id SERIAL PRIMARY KEY,
  account_id INT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  platform TEXT NOT NULL,            -- news | facebook | instagram | tiktok | youtube
  term_or_handle TEXT NOT NULL,
  type TEXT NOT NULL CHECK (type IN ('keyword','hashtag','account')),
  confirmed BOOLEAN NOT NULL DEFAULT FALSE,
  UNIQUE (account_id, platform, term_or_handle)
);

CREATE TABLE IF NOT EXISTS searches (
  id SERIAL PRIMARY KEY,
  account_id INT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  category TEXT NOT NULL CHECK (category IN ('company','competitor','industry','spokesperson','issues')),
  query_text TEXT NOT NULL,
  version INT NOT NULL DEFAULT 1,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_by TEXT NOT NULL DEFAULT 'seed'
);

CREATE TABLE IF NOT EXISTS search_versions (
  id SERIAL PRIMARY KEY,
  search_id INT NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
  version INT NOT NULL,
  query_text TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_by TEXT NOT NULL DEFAULT 'seed',
  note TEXT,
  UNIQUE (search_id, version)
);

CREATE TABLE IF NOT EXISTS items (
  id BIGSERIAL PRIMARY KEY,
  source_type TEXT NOT NULL CHECK (source_type IN ('news','social')),
  platform TEXT NOT NULL,            -- web | facebook | instagram | tiktok | youtube
  url TEXT NOT NULL,
  url_hash TEXT UNIQUE NOT NULL,
  outlet_or_author TEXT,
  title TEXT,
  body TEXT,
  language TEXT,
  published_at TIMESTAMPTZ,
  metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
  media_url TEXT,
  is_malaysian_source BOOLEAN NOT NULL DEFAULT FALSE,
  is_sample BOOLEAN NOT NULL DEFAULT FALSE,   -- seeded demo data, labelled in the UI
  title_key TEXT,                             -- normalised title for syndication de-dup
  fetched_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS items_published_idx ON items (published_at DESC);
CREATE INDEX IF NOT EXISTS items_title_key_idx ON items (title_key);

CREATE TABLE IF NOT EXISTS matches (
  item_id BIGINT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  search_id INT NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
  account_id INT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  matched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (item_id, search_id)
);
CREATE INDEX IF NOT EXISTS matches_account_idx ON matches (account_id);

CREATE TABLE IF NOT EXISTS ai_verdicts (
  item_id BIGINT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  account_id INT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  verdict TEXT NOT NULL CHECK (verdict IN ('relevant','irrelevant','uncertain')),
  reason TEXT,
  sentiment TEXT CHECK (sentiment IN ('positive','neutral','negative')),
  topics TEXT[] NOT NULL DEFAULT '{}',
  model TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (item_id, account_id)
);

CREATE TABLE IF NOT EXISTS triage_decisions (
  id SERIAL PRIMARY KEY,
  item_id BIGINT,                    -- no FK: the item may be deleted after an 'irrelevant' decision
  account_id INT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  decision TEXT NOT NULL CHECK (decision IN ('relevant','irrelevant')),
  "user" TEXT NOT NULL DEFAULT 'demo',
  title TEXT,
  outlet TEXT,
  snippet TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rejected_fingerprints (
  url_hash TEXT NOT NULL,
  account_id INT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  reason TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (url_hash, account_id)
);

CREATE TABLE IF NOT EXISTS spend_log (
  id BIGSERIAL PRIMARY KEY,
  provider TEXT NOT NULL,            -- anthropic | brightdata | youtube
  units NUMERIC NOT NULL,
  est_cost_usd NUMERIC NOT NULL DEFAULT 0,
  note TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS source_health (
  source TEXT PRIMARY KEY,
  last_success TIMESTAMPTZ,
  last_attempt TIMESTAMPTZ,
  last_error TEXT,
  last_count INT
);

CREATE TABLE IF NOT EXISTS social_snapshots (
  snapshot_id TEXT PRIMARY KEY,
  platform TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'running',
  expected_records INT NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS daily_counts (
  account_id INT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  day DATE NOT NULL,
  source_type TEXT NOT NULL,
  platform TEXT NOT NULL,
  sentiment TEXT NOT NULL,
  n INT NOT NULL,
  PRIMARY KEY (account_id, day, source_type, platform, sentiment)
);

CREATE TABLE IF NOT EXISTS ai_briefs (
  id SERIAL PRIMARY KEY,
  account_id INT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  body TEXT NOT NULL,
  model TEXT,
  is_sample BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS job_runs (
  id BIGSERIAL PRIMARY KEY,
  job TEXT NOT NULL,
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at TIMESTAMPTZ,
  ok BOOLEAN,
  summary TEXT
);
