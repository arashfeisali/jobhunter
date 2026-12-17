"""collect -> screen (automatic, capped) -> write CV + letter + QC (when you ask, or automatic for strong matches)."""
import os, time, pathlib, traceback, datetime as dt
from concurrent.futures import ThreadPoolExecutor
from psycopg.types.json import Jsonb
from . import db, sources, llm, qc, render, contacts, settings, classify, notify

HERE = pathlib.Path(__file__).parent
SHORT = 400          # postings shorter than this are snippets: not enough to screen or tailor against
MAX_ATTEMPTS = 2


# ================================================================ boot
def startup():
    for i in range(30):
        try:
            db.q((HERE / "schema.sql").read_text())
            break
        except Exception:
            if i == 29:
                raise
            time.sleep(2)
    seeded = set(settings.internal("seeded_sources", []) or [])
    if not seeded:  # version 1 database: whatever exists already counts as seeded
        seeded = {r["name"] for r in db.q("SELECT name FROM sources")}
        seeded |= {"Adzuna Germany", "Adzuna Netherlands"}
    for name, kind, cfg, enabled in sources.SEED:
        if name in seeded:
            continue
        db.q("INSERT INTO sources (name, kind, config, enabled) VALUES (%s,%s,%s,%s) ON CONFLICT (name) DO NOTHING",
             (name, kind, Jsonb(cfg), enabled))
        seeded.add(name)
    settings.set_internal("seeded_sources", sorted(seeded))
    seed = pathlib.Path(os.environ.get("CV_SEED", "/app/profile/master_cv.md"))
    if seed.exists():
        db.q("UPDATE profile SET cv_text=%s WHERE id=1 AND cv_text=''", (seed.read_text(),))
    retag(only_missing=True)
    release_stale()


def release_stale():
    db.q("""UPDATE jobs SET status = CASE status WHEN 'screening' THEN 'new' ELSE 'gen_queued' END, claimed_at = NULL
            WHERE status IN ('screening', 'generating') AND (claimed_at IS NULL OR claimed_at < now() - interval '20 minutes')""")
    db.q("UPDATE runs SET status='error', error='interrupted (restart)', finished_at=now() "
         "WHERE status='running' AND started_at < now() - interval '2 hours'")


def retag(only_missing=False):
    """Recompute level, category, language and keyword score (after you change categories or keywords)."""
    cfg = settings.all()
    rows = db.q(f"SELECT id, title, description, fit FROM jobs {'WHERE level IS NULL' if only_missing else ''}")
    for r in rows:
        f = r["fit"] or {}
        lvl = f.get("level") if f.get("level") in classify.LEVELS and f.get("level") != "unknown" else \
            classify.level(r["title"], r["description"])
        cats = list((cfg.get("categories") or {}).keys())
        cat = f.get("category") if f.get("category") in cats else classify.category(r["title"], r["description"], cfg.get("categories"))
        db.q("UPDATE jobs SET level=%s, category=%s, language=%s, prefilter=%s WHERE id=%s",
             (lvl, cat, classify.language(r["description"]), classify.prefilter_score(r["title"], r["description"], cfg), r["id"]))
    return len(rows)


def profile():
    p = db.q1("SELECT * FROM profile WHERE id = 1")
    if not p or len(p["cv_text"].strip()) < 200:
        raise RuntimeError("Your CV is empty. Add it under My CV first.")
    return p


# ================================================================ runs
def start_run(kind, trigger):
    return db.val("INSERT INTO runs (kind, trigger) VALUES (%s,%s) RETURNING id", (kind, trigger))


def finish_run(rid, summary=None, error=None):
    db.q("UPDATE runs SET status=%s, finished_at=now(), summary=%s, error=%s WHERE id=%s",
         ("error" if error else "done", Jsonb(summary or {}), error, rid))


# ================================================================ collect
def insert_job(source_id, r):
    row = db.q1("""INSERT INTO jobs (source_id, ext_id, fingerprint, title, company, location, country, remote, url,
                                     description, posted_at, level, category, language, prefilter, salary)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (fingerprint) DO NOTHING RETURNING id""",
                (source_id, r["ext_id"], r["fingerprint"], r["title"], r["company"], r["location"], r["country"],
                 r["remote"], r["url"], r["description"], r["posted_at"], r.get("level"), r.get("category"),
                 r.get("language"), r.get("prefilter", 0), r.get("salary", "")))
    return row["id"] if row else None


def make_ctx(cfg, test=False):
    return sources.Ctx(cfg, test=test, extract=llm.extract if llm.configured() else None)


def run_source(s, cfg, blocked, test=False):
    """Fetch one source. Returns (rows to insert, report)."""
    rep = {"source": s["name"], "kind": s["kind"], "status": "ok", "fetched": 0, "kept": 0, "new": 0,
           "rejected": {}, "error": None}
    keep = []
    try:
        items = sources.fetch(s["kind"], s["config"], s["name"], make_ctx(cfg, test))
        seen = set()
        for it in items:
            rep["fetched"] += 1
            row, why = sources.normalize(it, cfg)
            if row and row["fingerprint"] in blocked:
                row, why = None, "you deleted and blocked it"
            if row and row["fingerprint"] in seen:
                row, why = None, "duplicate in this source"
            if not row:
                rep["rejected"][why] = rep["rejected"].get(why, 0) + 1
                continue
            seen.add(row["fingerprint"])
            keep.append(row)
        rep["kept"] = len(keep)
    except sources.Skip as e:
        rep["status"], rep["error"] = "skipped", str(e)
    except Exception as e:
        rep["status"], rep["error"] = "error", f"{type(e).__name__}: {e}"[:500]
    return keep, rep


def collect(trigger="manual", source_ids=None):
    cfg = settings.all()
    blocked = {r["fingerprint"] for r in db.q("SELECT fingerprint FROM blocked")}
    q = "SELECT * FROM sources WHERE enabled ORDER BY id" if not source_ids else \
        "SELECT * FROM sources WHERE id = ANY(%s) ORDER BY id"
    srcs = db.q(q, (source_ids,) if source_ids else ())
    report, total = [], 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda s: (s, *run_source(s, cfg, blocked)), srcs))
    for s, rows, rep in results:
        for row in rows:
            if insert_job(s["id"], row):
                rep["new"] += 1
        db.q("""UPDATE sources SET last_run_at=now(), last_status=%s, last_count=%s, last_new=%s, last_error=%s,
                last_rejected=%s WHERE id=%s""",
             (rep["status"], rep["fetched"], rep["new"], rep["error"], Jsonb(rep["rejected"]), s["id"]))
        total += rep["new"]
        report.append(rep)
    return {"new": total, "sources": report}


def test_source(kind, config, name="Test"):
    """Dry run: fetch, show what would be kept and why the rest is dropped. Writes nothing."""
    cfg = settings.all()
    blocked = {r["fingerprint"] for r in db.q("SELECT fingerprint FROM blocked")}
    rows, rep = run_source({"name": name, "kind": kind, "config": config or {}}, cfg, blocked, test=True)
    have = {r["fingerprint"] for r in db.q("SELECT fingerprint FROM jobs WHERE fingerprint = ANY(%s)",
                                            ([r["fingerprint"] for r in rows],))}
    rep["sample"] = [{"title": r["title"], "company": r["company"], "location": r["location"], "country": r["country"],
                      "level": r["level"], "category": r["category"], "posted_at": r["posted_at"], "url": r["url"],
                      "chars": len(r["description"]), "already_in_list": r["fingerprint"] in have} for r in rows[:25]]
    return rep


# ================================================================ screen
def _claim(frm, to, limit, order):
    return db.q(f"""UPDATE jobs SET status = %s, claimed_at = now(), error = NULL
                    WHERE id IN (SELECT id FROM jobs WHERE status = ANY(%s) {"AND user_status = 'open'" if frm == ['new'] else ''}
                                 ORDER BY {order} LIMIT %s FOR UPDATE SKIP LOCKED)
                    RETURNING *""", (to, frm, limit))


def _fail(job_id, e):
    db.q("UPDATE jobs SET status='error', error=%s, claimed_at=NULL WHERE id=%s", (f"{type(e).__name__}: {e}"[:500], job_id))


def screen_job(job, prof, cfg):
    if len(job["description"] or "") < SHORT:
        db.q("UPDATE jobs SET status='needs_description', claimed_at=NULL WHERE id=%s", (job["id"],))
        return "needs_description", None
    lang = job.get("language") or classify.language(job["description"])
    allowed = cfg.get("posting_languages") or []
    if lang and allowed and lang not in allowed and not classify.english_ok(job["description"]):
        name = classify.LANG_NAMES.get(lang, lang)
        fit = {"fit": 10, "verdict": f"Written in {name} with no sign that English is the working language.",
               "matches": [], "gaps": [{"requirement": name, "blocking": True, "note": "Not sent to the AI model."}],
               "language": name, "skipped_llm": True}
        db.q("UPDATE jobs SET status='screened', fit_score=10, fit=%s, screened_at=now(), claimed_at=NULL WHERE id=%s",
             (Jsonb(fit), job["id"]))
        return "screened", 10
    fit = llm.score(prof, job)
    s = max(0, min(100, int(fit.get("fit") or 0)))
    cats = list((cfg.get("categories") or {}).keys()) + ["Other"]
    lvl = fit.get("level") if fit.get("level") in classify.LEVELS and fit.get("level") != "unknown" else job.get("level")
    cat = fit.get("category") if fit.get("category") in cats else job.get("category")
    db.q("""UPDATE jobs SET status='screened', fit_score=%s, fit=%s, screened_at=now(), claimed_at=NULL,
            level=%s, category=%s, work_mode=%s, salary=CASE WHEN salary='' THEN %s ELSE salary END WHERE id=%s""",
         (s, Jsonb(fit), lvl, cat, fit.get("work_mode") or "", (fit.get("salary") or "")[:120], job["id"]))
    skip_below = int(cfg.get("auto_skip_below") or 0)
    if skip_below and s < skip_below:
        db.q("UPDATE jobs SET user_status='skipped', user_status_at=now() WHERE id=%s AND user_status='open'", (job["id"],))
    return "screened", s


def screened_today():
    return int(db.val("SELECT count(*) FROM jobs WHERE screened_at::date = current_date") or 0)


def screen(limit=None, trigger="schedule"):
    """Automatic screening: capped per run and per day."""
    cfg = settings.all()
    prof = profile()
    per_run = int(cfg.get("screen_per_run") or 0)
    left_today = max(0, int(cfg.get("screen_per_day") or 0) - screened_today())
    n = min(limit if limit is not None else per_run, left_today)
    res = {"screened": 0, "good": 0, "needs_description": 0, "errors": 0, "limit": n, "left_today": left_today,
           "items": []}
    if n <= 0:
        return res
    order = "posted_at DESC NULLS LAST, id DESC" if cfg.get("screen_order") == "newest" else \
        "prefilter DESC, posted_at DESC NULLS LAST, id DESC"
    for job in _claim(["new"], "screening", n, order):
        try:
            st, s = screen_job(job, prof, cfg)
            if st == "needs_description":
                res["needs_description"] += 1
                continue
            res["screened"] += 1
            if s is not None and s >= int(cfg.get("min_fit") or 65):
                res["good"] += 1
                res["items"].append({"id": job["id"], "title": job["title"], "company": job["company"],
                                     "location": job["location"], "fit": s})
        except llm.CapReached as e:
            db.q("UPDATE jobs SET status='new', claimed_at=NULL WHERE id=%s", (job["id"],))
            res["stopped"] = str(e)
            break
        except Exception as e:
            _fail(job["id"], e)
            res["errors"] += 1
    if cfg.get("auto_generate"):
        res["auto_queued"] = queue_auto_generate(cfg)
    return res


def queue_auto_generate(cfg):
    done_today = int(db.val("SELECT count(*) FROM documents WHERE created_at::date = current_date") or 0)
    room = max(0, int(cfg.get("generate_per_day") or 0) - done_today)
    if not room:
        return 0
    rows = db.q("""UPDATE jobs SET status='gen_queued', requested_at=now()
                   WHERE id IN (SELECT j.id FROM jobs j LEFT JOIN documents d ON d.job_id = j.id
                                WHERE j.status='screened' AND j.user_status IN ('open','shortlisted') AND d.job_id IS NULL
                                  AND j.fit_score >= %s ORDER BY j.fit_score DESC LIMIT %s) RETURNING id""",
                (int(cfg.get("auto_generate_min_fit") or 80), room))
    return len(rows)


# ================================================================ write CV + letter + QC
def generate_job(job, prof):
    out, report, feedback, attempt = None, None, None, 0
    while attempt < MAX_ATTEMPTS:
        attempt += 1
        out = llm.generate(prof, job, feedback)
        report = qc.run(prof, job, out)
        if report["passed"]:
            break
        feedback = report["feedback"] or ["QC score too low; tighten relevance and specificity."]
    cv = out.get("cv") or {}
    db.q("""INSERT INTO documents (job_id, cv, cv_html, cover_letter, changes, qc, qc_passed, attempts)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (job_id) DO UPDATE SET cv=EXCLUDED.cv, cv_html=EXCLUDED.cv_html,
              cover_letter=EXCLUDED.cover_letter, changes=EXCLUDED.changes, qc=EXCLUDED.qc,
              qc_passed=EXCLUDED.qc_passed, attempts=EXCLUDED.attempts, created_at=now()""",
         (job["id"], Jsonb(cv), render.cv_html(cv), out.get("cover_letter") or "", Jsonb(out.get("changes") or []),
          Jsonb(report), report["passed"], attempt))
    status = "ready" if report["passed"] else "qc_failed"
    db.q("UPDATE jobs SET status=%s, claimed_at=NULL WHERE id=%s", (status, job["id"]))
    if status == "ready" and settings.get("apollo_auto") and os.environ.get("APOLLO_API_KEY"):
        try:
            if not db.q1("SELECT 1 AS x FROM contacts WHERE job_id=%s LIMIT 1", (job["id"],)):
                contacts.find(job, prof)
        except Exception as e:
            print("contact search failed:", e)
    return status


# ================================================================ queue: things you asked for in the panel
def request(ids, what):
    """what = 'screen' | 'generate'. Returns how many jobs were queued."""
    if not ids:
        return 0
    if what == "screen":
        rows = db.q("""UPDATE jobs SET status='screen_queued', requested_at=now(), error=NULL
                       WHERE id = ANY(%s) AND status NOT IN ('screening','generating') RETURNING id""", (ids,))
    else:
        rows = db.q("""UPDATE jobs SET status='gen_queued', requested_at=now(), error=NULL
                       WHERE id = ANY(%s) AND status NOT IN ('screening','generating') AND length(description) >= %s
                       RETURNING id""", (ids, SHORT))
    return len(rows)


def process_queue(max_jobs=3):
    """Screen and write for jobs you asked for. No per-run or per-day screening cap; the daily AI call cap applies."""
    cfg = settings.all()
    done = 0
    for job in _claim(["screen_queued"], "screening", max_jobs, "requested_at, id"):
        try:
            prof = profile()
            screen_job(job, prof, cfg)
        except Exception as e:
            _fail(job["id"], e)
        done += 1
    for job in _claim(["gen_queued"], "generating", max(0, max_jobs - done), "requested_at, id"):
        try:
            prof = profile()
            if job["fit_score"] is None:
                st, _ = screen_job(job, prof, cfg)
                if st == "needs_description":
                    continue
                job = db.q1("UPDATE jobs SET status='generating', claimed_at=now() WHERE id=%s RETURNING *", (job["id"],))
            generate_job(job, prof)
        except Exception as e:
            traceback.print_exc()
            _fail(job["id"], e)
        done += 1
    return done


def queue_size():
    return int(db.val("SELECT count(*) FROM jobs WHERE status IN ('screen_queued','gen_queued','screening','generating')") or 0)


# ================================================================ a full cycle
def cycle(trigger="schedule", rid=None):
    rid = rid or start_run("cycle", trigger)
    summary = {}
    try:
        summary["collect"] = collect(trigger)
        cfg = settings.all()
        if cfg.get("auto_screen"):
            try:
                summary["screen"] = screen(trigger=trigger)
            except RuntimeError as e:
                summary["screen"] = {"error": str(e)}
        summary["llm_calls_today"] = llm.calls_today()
        try:
            notify.cycle(summary)
        except Exception as e:
            summary["notify_error"] = str(e)[:200]
        finish_run(rid, summary)
    except Exception as e:
        traceback.print_exc()
        finish_run(rid, summary, f"{type(e).__name__}: {e}"[:500])
    settings.set_internal("last_cycle", dt.datetime.now(dt.timezone.utc).isoformat())
    return {"run": rid, **summary}
