# Jobhunter

A self-hosted job-search engine. It collects postings from job boards, company career systems, any web page and
your own alert emails; checks each one against your CV with an AI model (QC); and, when you ask, writes a tailored
CV and cover letter that are fact-checked against your master CV before you see them.

```
sources (29 engines) ──► collect ──► rule filters ──► automatic QC ──► you decide ──► write CV + letter ──► fact check
                          dedupe      country, level,   fit score,       inbox, keys,     on request         every claim
                          blocklist   keywords, age     matches, gaps    bulk actions     (or auto, opt-in)  traced to your CV
```

Built-in scheduler, background queue, daily AI limits, and a panel for all of it. One FastAPI service plus Postgres.

## What runs automatically, and what waits for you

| Step | When | AI calls |
|---|---|---|
| Collect + rule filters | Every search (schedule or "Search now") | 0 |
| QC (fit score, verdict, matches, gaps, level, category, salary, visa) | After each search, capped per search and per day | 1 per posting |
| QC for a posting you open | When you press Run QC (`q`) | 1 |
| CV + cover letter + fact check | When you press Write (`w`), or automatically above a fit you set (off by default) | 2-4 |

Postings in a language you do not work in (German-only, Dutch-only...) get a fit of 10 without an AI call, unless they
state English is the working language. A daily cap on all AI calls stops runaway cost.

## Panel

- **Overview**: matches waiting, shortlist, ready to send, applications, interviews; 14-day chart; funnel; AI usage.
- **Inbox / Good matches / Shortlist / Ready to send / Skipped / All**: filter by country, category, level, posting
  date (including "date not given"), fit, stage, source, language, work mode, remote, starred, unread, has documents.
  Search by title, company or place. Sort by fit, posting date, found date, keyword score, company, title.
- **Bulk actions** on a selection or on everything matching the filter: shortlist, skip, undecide, run QC, write, delete,
  delete and block (a blocked posting never comes back in later searches). Applications in process are never deleted.
- **Keyboard triage**: `j`/`k` move, `s` shortlist, `d` skip, `a` applied, `u` undecide, `q` QC, `w` write, `x` select,
  `o` open posting, `Delete` delete, `/` search, `?` all keys.
- **Applications board**: applied, recruiter call, interview, offer, rejected; drag to move.
- **Job detail**: QC result, posting facts, paste-the-full-text for excerpt-only sources, cover letter editor, CV preview,
  Word downloads for CV and letter, print to PDF, people at the company with LinkedIn openers, notes.
- **Sources**: paste any URL and the right engine is detected; test a source without saving (shows what would be kept
  and why the rest is dropped); run one source; per-source health, counts and good matches.
- **Settings**: countries, remote policy, search queries, keyword rules, levels, posting languages, categories, QC
  limits, writing rules, what QC knows about you, AI provider and models, schedule, Telegram alerts, people search,
  clean-up, blocklist.
- **Activity**: every search, per source, with the reasons postings were dropped.
- Light and dark mode, works on a phone.

## Sources

| Group | Engines | Notes |
|---|---|---|
| Job boards | Bundesagentur für Arbeit, Arbeitnow, Adzuna, Jooble, Careerjet, Reed, The Muse | Adzuna, Jooble and Careerjet follow your selected countries. Adzuna, Jooble, Careerjet and Reed need a free key. |
| Remote boards | Remotive, RemoteOK, Jobicy, Himalayas, Working Nomads, We Work Remotely, Hacker News "Who is hiring" | |
| Company career systems | Greenhouse, Lever, Ashby, Workable, Personio, Recruitee, SmartRecruiters, BambooHR, Breezy, Teamtailor, Workday | Paste the careers URL; the token is detected. |
| Any source | RSS/Atom, JSON API (field mapping), any web page, email alerts | Web pages: schema.org JobPosting data first, then posting links, optionally with the AI model. Email alerts read LinkedIn/Indeed/StepStone/XING alert emails in your own inbox over IMAP. |

Never fetched: LinkedIn, Indeed, StepStone, XING, Glassdoor, Monster. Their terms forbid automated access and they
block servers. Use their email alerts (the "Email alerts" source) or paste a posting with "Add a posting".
Addresses inside your own network (other containers, localhost) are refused for user-added URLs.

## AI providers

OpenAI, Anthropic, or any OpenAI-compatible endpoint (OpenRouter, Groq, Gemini, Ollama). Separate models can be set
for QC (cheap is fine), writing, and the fact check (stronger catches more). Keys live in `.env`, never in the panel.

## Run

    cp .env.example .env                                   # DB_PASSWORD, PANEL_USER/PASS, WORKER_TOKEN, an AI key
    cp profile/master_cv.example.md profile/master_cv.md   # your CV; seeds the panel on first start (git-ignored)
    docker compose up -d --build
    docker compose logs -f jobhunter      # wait for "Application startup complete"

Two containers: `jobhunter` and `jobhunter-db`. The worker joins the `supabase_default` network so an existing Caddy
can reach `http://jobhunter:8000`; the panel listens on `127.0.0.1:8080` only.

Panel through Caddy:

    jobs.YOURDOMAIN.com {
        reverse_proxy jobhunter:8000
    }

Or an SSH tunnel: `ssh -L 8080:127.0.0.1:8080 root@SERVER`, then open http://localhost:8080.

Upgrading from version 1: see [UPGRADE.md](UPGRADE.md). The database is migrated in place on first start.

## Scheduling

The built-in scheduler runs a search every `schedule_minutes` (Settings > Schedule and alerts). If you prefer n8n,
switch the built-in schedule off and import `n8n/workflow_jobhunter.json`, which calls `POST /api/run/cycle`.
Use one of the two. Postgres advisory locks stop two runners from doing the same work twice either way.

## API

All endpoints need the panel login or the header `X-Token: <WORKER_TOKEN>`.

| Endpoint | Does |
|---|---|
| `POST /api/run` | Queue a search (returns at once) |
| `POST /api/run/cycle` | Run a search and return its summary (for n8n) |
| `GET /api/jobs?view=&country=&category=&level=&posted=&fit_min=&stage=&source=&q=&sort=&page=` | Filtered list |
| `POST /api/jobs/bulk` | `{ids or filter, action}`: `delete`, `delete_block`, `decision:<status>`, `screen`, `generate`, `star` |
| `POST /api/jobs/{id}/screen`, `/generate` | Queue QC or writing for one posting |
| `GET /api/jobs/{id}/cv.docx`, `/letter.docx`, `/cv.html` | Documents |
| `GET /api/export.csv?<filters>` | Export |
| `POST /api/sources/detect`, `/api/sources/test` | Detect an engine from a URL; dry-run a source |
| `GET/POST /api/settings` | Settings |
| `GET /api/dashboard`, `/api/runs`, `/api/facets` | Overview data |

## Tests

    cd worker && pip install -r requirements-dev.txt
    TEST_DATABASE_URL=postgresql://postgres@localhost:5432/jh_test pytest   # the AI model is mocked

24 tests: migration from version 1, country and remote rules, filters, collection with dedupe and blocklist, QC
caps per search and per day, language skip without AI calls, on-demand writing and fact-check failure, automatic
writing threshold, the daily AI cap, every API route used by the panel, and engines parsed from recorded-shape
payloads (Workday, Hacker News, RSS and Atom, JSON API, web page with JSON-LD, URL detection, internal-address refusal).
Live job-board APIs are not called by the tests.

## Layout

    worker/app/
      main.py        API and panel routes
      pipeline.py    collect, QC, writing, queue, runs
      scheduler.py   built-in schedule and background queue
      sources.py     29 engines and the keep/drop rules
      web.py         web pages: JSON-LD, links, engine detection
      countries.py   47 countries, cities, remote regions
      classify.py    keyword rules, level, category, posting language
      llm.py         providers, prompts, usage and daily cap
      qc.py          fact check (deterministic + AI reviewer)
      settings.py    panel settings with .env defaults
      render.py      CV as HTML and Word, letter as Word
      contacts.py    people at the company (Apollo or by hand)
      notify.py      Telegram alerts
      static/        panel (HTML, CSS, JS, self-hosted fonts)
