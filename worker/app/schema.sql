-- Idempotent: runs on every boot. Safe on a database created by version 1 (keeps all jobs, documents, people).

CREATE TABLE IF NOT EXISTS profile (
  id int PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  cv_text text NOT NULL DEFAULT '',
  extra_facts text NOT NULL DEFAULT '',
  updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO profile (id) VALUES (1) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS sources (
  id serial PRIMARY KEY,
  name text UNIQUE NOT NULL,
  kind text NOT NULL,
  config jsonb NOT NULL DEFAULT '{}',
  enabled boolean NOT NULL DEFAULT true,
  last_run_at timestamptz,
  last_status text,
  last_count int,
  last_new int,
  last_error text
);
ALTER TABLE sources ADD COLUMN IF NOT EXISTS last_rejected jsonb;
ALTER TABLE sources ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now();

CREATE TABLE IF NOT EXISTS jobs (
  id serial PRIMARY KEY,
  source_id int REFERENCES sources(id) ON DELETE SET NULL,
  ext_id text,
  fingerprint text UNIQUE NOT NULL,
  title text NOT NULL,
  company text NOT NULL DEFAULT '',
  location text NOT NULL DEFAULT '',
  country text NOT NULL DEFAULT '',
  remote boolean NOT NULL DEFAULT false,
  url text NOT NULL DEFAULT '',
  description text NOT NULL DEFAULT '',
  posted_at timestamptz,
  fetched_at timestamptz NOT NULL DEFAULT now(),
  -- pipeline stage:
  --   new -> screening -> screened | needs_description
  --   screen_queued (asked for by hand) -> screening
  --   gen_queued (asked for by hand, or auto) -> generating -> ready | qc_failed
  --   error
  status text NOT NULL DEFAULT 'new',
  claimed_at timestamptz,
  fit_score int,
  fit jsonb,
  error text,
  -- your decision: open (not decided) | shortlisted | applied | screening | interview | offer | rejected | skipped
  user_status text NOT NULL DEFAULT 'open',
  user_status_at timestamptz
);
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS level text;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS category text;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS language text;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS prefilter int NOT NULL DEFAULT 0;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS salary text NOT NULL DEFAULT '';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS work_mode text NOT NULL DEFAULT '';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS screened_at timestamptz;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS requested_at timestamptz;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS starred boolean NOT NULL DEFAULT false;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS notes text NOT NULL DEFAULT '';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS seen boolean NOT NULL DEFAULT false;

-- version 1 statuses -> version 2
UPDATE jobs SET status = 'screened' WHERE status IN ('low_fit', 'queued');
UPDATE jobs SET status = 'new', claimed_at = NULL WHERE status = 'scoring';

CREATE INDEX IF NOT EXISTS jobs_status_idx ON jobs (status, user_status);
CREATE INDEX IF NOT EXISTS jobs_posted_idx ON jobs (posted_at DESC NULLS LAST);
CREATE INDEX IF NOT EXISTS jobs_fit_idx ON jobs (fit_score DESC NULLS LAST);
CREATE INDEX IF NOT EXISTS jobs_country_idx ON jobs (country);

CREATE TABLE IF NOT EXISTS documents (
  job_id int PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
  cv jsonb,
  cv_html text,
  cover_letter text,
  changes jsonb,
  qc jsonb,
  qc_passed boolean,
  attempts int,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS contacts (
  id serial PRIMARY KEY,
  job_id int NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  org text NOT NULL DEFAULT '',
  name text NOT NULL,
  title text NOT NULL DEFAULT '',
  linkedin_url text NOT NULL DEFAULT '',
  email text NOT NULL DEFAULT '',
  apollo_id text,
  source text NOT NULL DEFAULT 'manual',
  note text NOT NULL DEFAULT '',
  message text NOT NULL DEFAULT '',
  warning text,
  status text NOT NULL DEFAULT 'to_contact',
  status_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS contacts_job_idx ON contacts (job_id);

-- settings edited in the panel; anything missing falls back to the defaults in settings.py / .env
CREATE TABLE IF NOT EXISTS settings (
  key text PRIMARY KEY,
  value jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- postings you deleted with "delete and block": never imported again
CREATE TABLE IF NOT EXISTS blocked (
  fingerprint text PRIMARY KEY,
  title text NOT NULL DEFAULT '',
  company text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS runs (
  id serial PRIMARY KEY,
  kind text NOT NULL,
  trigger text NOT NULL DEFAULT 'manual',
  status text NOT NULL DEFAULT 'running',
  started_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  summary jsonb,
  error text
);
CREATE INDEX IF NOT EXISTS runs_started_idx ON runs (started_at DESC);

CREATE TABLE IF NOT EXISTS llm_usage (
  day date NOT NULL,
  task text NOT NULL,
  calls int NOT NULL DEFAULT 0,
  input_tokens bigint NOT NULL DEFAULT 0,
  output_tokens bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (day, task)
);

-- version 1 had one Adzuna source per country; version 2 has one Adzuna source that follows the selected countries
DO $$
DECLARE g int; n int;
BEGIN
  SELECT id INTO g FROM sources WHERE name = 'Adzuna Germany' AND kind = 'adzuna';
  SELECT id INTO n FROM sources WHERE name = 'Adzuna Netherlands' AND kind = 'adzuna';
  IF g IS NOT NULL AND NOT EXISTS (SELECT 1 FROM sources WHERE name = 'Adzuna') THEN
    UPDATE sources SET name = 'Adzuna', config = '{}' WHERE id = g;
    IF n IS NOT NULL THEN
      UPDATE jobs SET source_id = g WHERE source_id = n;
      DELETE FROM sources WHERE id = n;
    END IF;
  END IF;
END $$;
