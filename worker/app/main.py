import os, io, csv, secrets, hashlib, pathlib, contextlib, datetime as dt
from fastapi import FastAPI, Depends, HTTPException, Request, Body, UploadFile, File
from fastapi.responses import HTMLResponse, FileResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from psycopg.types.json import Jsonb
from . import db, pipeline, sources, contacts, settings, countries, classify, llm, scheduler, render, web, notify

HERE = pathlib.Path(__file__).parent
basic = HTTPBasic(auto_error=False)


def auth(request: Request, cred: HTTPBasicCredentials | None = Depends(basic)):
    if request.url.path == "/healthz":
        return
    tok, want = request.headers.get("x-token"), os.environ.get("WORKER_TOKEN", "")
    if tok and want and secrets.compare_digest(tok, want):
        return
    u, p = os.environ.get("PANEL_USER", ""), os.environ.get("PANEL_PASS", "")
    if cred and u and p and secrets.compare_digest(cred.username, u) and secrets.compare_digest(cred.password, p):
        return
    raise HTTPException(401, "auth required", headers={"WWW-Authenticate": "Basic"})


@contextlib.asynccontextmanager
async def lifespan(_app):
    pipeline.startup()
    if os.environ.get("SCHEDULER", "1") == "1":
        scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(title="jobhunter", version="2.0", dependencies=[Depends(auth)], lifespan=lifespan)


def guard(fn, *a, **k):
    try:
        return fn(*a, **k)
    except (RuntimeError, ValueError, sources.Skip) as e:
        raise HTTPException(400, str(e))


# ================================================================ panel files
@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(HERE / "static" / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/app.js")
def app_js():
    return FileResponse(HERE / "static" / "app.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/app.css")
def app_css():
    return FileResponse(HERE / "static" / "app.css", media_type="text/css", headers={"Cache-Control": "no-cache"})


@app.get("/healthz")
def healthz():
    db.val("SELECT 1")
    return {"ok": True}


@app.get("/fonts/{name}")
def font(name: str):
    f = HERE / "static" / "fonts" / name
    if "/" in name or not name.endswith(".woff2") or not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="font/woff2", headers={"Cache-Control": "public, max-age=31536000"})


# ================================================================ runs (n8n can still call these)
@app.post("/api/run")
def run_now():
    """Queue a full search (collect + automatic screening). The built-in scheduler starts it within seconds."""
    r = db.q1("SELECT id, status FROM runs WHERE kind='cycle' AND status IN ('queued','running') ORDER BY id DESC LIMIT 1")
    if r:
        return {"run": r["id"], "status": r["status"], "already": True}
    rid = db.val("INSERT INTO runs (kind, trigger, status) VALUES ('cycle','manual','queued') RETURNING id")
    return {"run": rid, "status": "queued"}


@app.get("/api/run/status")
def run_status():
    r = db.q1("SELECT * FROM runs ORDER BY id DESC LIMIT 1")
    active = db.q1("SELECT id, status, started_at FROM runs WHERE status IN ('queued','running') ORDER BY id DESC LIMIT 1")
    nd = scheduler.next_due()
    return {"active": active, "last": r, "queue": pipeline.queue_size(), "next_run": nd,
            "schedule_enabled": settings.get("schedule_enabled")}


@app.post("/api/run/cycle")
def run_cycle():
    with db.lock(scheduler.CYCLE_LOCK) as got:
        if not got:
            return {"busy": True, "note": "A search is already running."}
        return pipeline.cycle("api")


@app.post("/api/run/collect")
def run_collect():
    return pipeline.collect("api")


@app.post("/api/run/score")
def run_score():
    return guard(pipeline.screen, None, "api")


@app.post("/api/run/generate")
def run_generate():
    return {"processed": guard(pipeline.process_queue, 5)}


@app.get("/api/runs")
def runs(limit: int = 40):
    return db.q("SELECT * FROM runs ORDER BY id DESC LIMIT %s", (min(limit, 200),))


# ================================================================ jobs: filtering
SORTS = {"fit": "j.fit_score {d} NULLS LAST, j.prefilter DESC, j.id DESC",
         "posted": "j.posted_at {d} NULLS LAST, j.id DESC", "fetched": "j.fetched_at {d}, j.id DESC",
         "company": "lower(j.company) {d}, j.id", "title": "lower(j.title) {d}, j.id",
         "keyword": "j.prefilter {d}, j.posted_at DESC NULLS LAST"}
VIEWS = {
    "inbox": "j.user_status = 'open'",
    "good": "j.user_status = 'open' AND j.fit_score >= {min_fit}",
    "shortlist": "j.user_status = 'shortlisted'",
    "ready": "j.status = 'ready' AND j.user_status IN ('open','shortlisted')",
    "applications": "j.user_status IN ('applied','screening','interview','offer','rejected')",
    "skipped": "j.user_status = 'skipped'",
    "all": "true",
}
STAGE_GROUPS = {"queued": ["screen_queued", "gen_queued", "screening", "generating"]}
DECISIONS = ("open", "shortlisted", "applied", "screening", "interview", "offer", "rejected", "skipped")


def _list(v):
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x) for x in v if str(x) != ""]
    return [x for x in str(v).split(",") if x != ""]


def where(f):
    """Build a WHERE clause from filter params (query string or JSON body)."""
    w, p = [VIEWS.get(f.get("view") or "all", "true").format(min_fit=int(settings.get("min_fit") or 65))], []
    if f.get("q"):
        w.append("(j.title ILIKE %s OR j.company ILIKE %s OR j.location ILIKE %s)")
        p += [f"%{f['q']}%"] * 3
    for k in ("title", "company", "location"):
        if f.get(k):
            w.append(f"j.{k} ILIKE %s")
            p.append(f"%{f[k]}%")
    for k, col in (("country", "j.country"), ("category", "coalesce(j.category,'Other')"), ("level", "coalesce(j.level,'unknown')"),
                   ("language", "coalesce(nullif(j.language,''),'?')"), ("decision", "j.user_status"),
                   ("work_mode", "coalesce(nullif(j.work_mode,''),'unknown')")):
        vals = _list(f.get(k))
        if vals:
            w.append(f"{col} = ANY(%s)")
            p.append(vals)
    st = _list(f.get("stage"))
    if st:
        st = [x for s in st for x in STAGE_GROUPS.get(s, [s])]
        w.append("j.status = ANY(%s)")
        p.append(st)
    src = _list(f.get("source"))
    if src:
        ids = [int(x) for x in src if x.isdigit()]
        w.append("(j.source_id = ANY(%s)" + (" OR j.source_id IS NULL)" if "manual" in src else ")"))
        p.append(ids)
    if f.get("remote") in ("1", 1, True, "true"):
        w.append("j.remote")
    if f.get("starred") in ("1", 1, True, "true"):
        w.append("j.starred")
    if f.get("unseen") in ("1", 1, True, "true"):
        w.append("NOT j.seen")
    if f.get("docs") in ("1", 1, True, "true"):
        w.append("EXISTS (SELECT 1 FROM documents d2 WHERE d2.job_id = j.id)")
    posted = f.get("posted")
    if posted == "unknown":
        w.append("j.posted_at IS NULL")
    elif posted and posted.startswith("older"):
        w.append("j.posted_at < now() - make_interval(days => %s)")
        p.append(int(posted[5:] or 30))
    elif posted and posted.rstrip("d").isdigit():
        w.append("j.posted_at >= now() - make_interval(days => %s)")
        p.append(int(posted.rstrip("d")))
    fetched = f.get("fetched")
    if fetched and str(fetched).rstrip("d").isdigit():
        w.append("j.fetched_at >= now() - make_interval(days => %s)")
        p.append(int(str(fetched).rstrip("d")))
    if f.get("fit_min") not in (None, ""):
        w.append("j.fit_score >= %s")
        p.append(int(f["fit_min"]))
    if f.get("fit_max") not in (None, ""):
        w.append("j.fit_score <= %s")
        p.append(int(f["fit_max"]))
    if f.get("screened") == "yes":
        w.append("j.fit_score IS NOT NULL")
    elif f.get("screened") == "no":
        w.append("j.fit_score IS NULL")
    return " AND ".join(w), p


LIST_COLS = """j.id, j.title, j.company, j.location, j.country, j.remote, j.url, j.posted_at, j.fetched_at, j.status,
  j.user_status, j.fit_score, j.fit->>'verdict' AS verdict, j.level, j.category, j.language, j.salary, j.work_mode,
  j.starred, j.seen, j.prefilter, j.error, length(j.description) AS chars, j.source_id, s.name AS source, s.kind AS source_kind,
  d.qc_passed, (d.job_id IS NOT NULL) AS has_doc, (SELECT count(*) FROM contacts c WHERE c.job_id = j.id) AS people"""
FROM = "FROM jobs j LEFT JOIN sources s ON s.id = j.source_id LEFT JOIN documents d ON d.job_id = j.id"


@app.get("/api/jobs")
def jobs(request: Request):
    f = dict(request.query_params)
    w, p = where(f)
    sort = SORTS.get(f.get("sort") or "fit", SORTS["fit"]).format(d="ASC" if f.get("dir") == "asc" else "DESC")
    size = max(1, min(int(f.get("size") or 60), 500))
    page = max(0, int(f.get("page") or 0))
    total = db.val(f"SELECT count(*) {FROM} WHERE {w}", p)
    items = db.q(f"SELECT {LIST_COLS} {FROM} WHERE {w} ORDER BY {sort} LIMIT %s OFFSET %s", p + [size, page * size])
    return {"total": total, "page": page, "size": size, "items": items}


@app.get("/api/facets")
def facets():
    g = lambda col: {r["k"]: r["n"] for r in db.q(f"SELECT {col} AS k, count(*) AS n FROM jobs j GROUP BY 1 ORDER BY 2 DESC")}
    min_fit = int(settings.get("min_fit") or 65)
    views = {k: db.val(f"SELECT count(*) FROM jobs j WHERE {v.format(min_fit=min_fit)}") for k, v in VIEWS.items()}
    unseen = db.val("SELECT count(*) FROM jobs WHERE user_status='open' AND NOT seen")
    return {"views": views, "unseen_inbox": unseen,
            "country": g("j.country"), "category": g("coalesce(j.category,'Other')"),
            "level": g("coalesce(j.level,'unknown')"), "language": g("coalesce(nullif(j.language,''),'?')"),
            "stage": g("j.status"), "decision": g("j.user_status"),
            "work_mode": g("coalesce(nullif(j.work_mode,''),'unknown')"),
            "source": {str(r["k"] if r["k"] is not None else "manual"): r["n"]
                       for r in db.q("SELECT j.source_id AS k, count(*) AS n FROM jobs j GROUP BY 1")}}


# ================================================================ jobs: many
@app.post("/api/jobs/bulk")
def bulk(body: dict = Body(...)):
    action = body.get("action") or ""
    if body.get("ids"):
        ids = [int(x) for x in body["ids"]]
    elif isinstance(body.get("filter"), dict):
        w, p = where(body["filter"])
        ids = [r["id"] for r in db.q(f"SELECT j.id FROM jobs j WHERE {w}", p)]
    else:
        raise HTTPException(400, "Select jobs first.")
    if not ids:
        return {"affected": 0}
    if action in ("delete", "delete_block"):
        protected = db.q("SELECT id FROM jobs WHERE id = ANY(%s) AND user_status IN ('applied','screening','interview','offer')",
                         (ids,))
        if protected and not body.get("include_applications"):
            keep = {r["id"] for r in protected}
            ids = [i for i in ids if i not in keep]
        r = _delete(ids, action == "delete_block")
        return {"affected": r["deleted"], "kept_applications": len(protected)}
    if action.startswith("decision:"):
        st = action.split(":", 1)[1]
        if st not in DECISIONS:
            raise HTTPException(400, "unknown decision")
        n = len(db.q("UPDATE jobs SET user_status=%s, user_status_at=now(), seen=true WHERE id = ANY(%s) RETURNING id",
                     (st, ids)))
        return {"affected": n}
    if action in ("screen", "generate"):
        return {"affected": pipeline.request(ids, action)}
    if action in ("star", "unstar"):
        n = len(db.q("UPDATE jobs SET starred=%s WHERE id = ANY(%s) RETURNING id", (action == "star", ids)))
        return {"affected": n}
    if action in ("seen", "unseen"):
        n = len(db.q("UPDATE jobs SET seen=%s WHERE id = ANY(%s) RETURNING id", (action == "seen", ids)))
        return {"affected": n}
    raise HTTPException(400, "unknown action")


@app.post("/api/cleanup")
def cleanup(body: dict = Body(...)):
    """Delete undecided jobs older than N days (by posting date, or fetch date when unknown)."""
    days = int(body.get("days") or 0)
    if days < 1:
        raise HTTPException(400, "days must be at least 1")
    statuses = ["open", "skipped"] if body.get("include_skipped", True) else ["open"]
    rows = db.q("""SELECT id FROM jobs WHERE user_status = ANY(%s) AND NOT starred
                   AND coalesce(posted_at, fetched_at) < now() - make_interval(days => %s)""", (statuses, days))
    ids = [r["id"] for r in rows]
    return _delete(ids, bool(body.get("block"))) if ids else {"deleted": 0}


@app.get("/api/export.csv")
def export_csv(request: Request):
    w, p = where(dict(request.query_params))
    rows = db.q(f"SELECT {LIST_COLS}, j.fit->>'summary' AS summary {FROM} WHERE {w} ORDER BY j.fit_score DESC NULLS LAST", p)
    cols = ["id", "fit_score", "title", "company", "location", "country", "remote", "level", "category", "work_mode",
            "salary", "posted_at", "fetched_at", "user_status", "status", "source", "url", "verdict", "summary"]
    buf = io.StringIO()
    wr = csv.writer(buf)
    wr.writerow(cols)
    for r in rows:
        wr.writerow([r.get(c) if r.get(c) is not None else "" for c in cols])
    name = f"jobs-{dt.date.today().isoformat()}.csv"
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/jobs/manual")
def manual(body: dict = Body(...)):
    title, desc = (body.get("title") or "").strip(), (body.get("description") or "").strip()
    if not title or len(desc) < pipeline.SHORT:
        raise HTTPException(400, "A title and the full posting text are required.")
    company, location, url = [(body.get(k) or "").strip() for k in ("company", "location", "url")]
    cfg = settings.all()
    fp = hashlib.sha1(("manual|" + sources.fingerprint(company, title, location)).encode()).hexdigest()
    remote = bool(countries.REMOTE_WORDS.search(location))
    jid = pipeline.insert_job(None, dict(ext_id="", fingerprint=fp, title=title, company=company, location=location,
                                         country=countries.detect(location) or ("REMOTE" if remote else ""),
                                         remote=remote, url=url, description=desc[:15000], posted_at=None,
                                         level=classify.level(title, desc),
                                         category=classify.category(title, desc, cfg.get("categories")),
                                         language=classify.language(desc),
                                         prefilter=classify.prefilter_score(title, desc, cfg)))
    if not jid:
        raise HTTPException(409, "This posting is already in the list.")
    db.q("UPDATE jobs SET seen=true WHERE id=%s", (jid,))
    pipeline.request([jid], "generate" if body.get("write") else "screen")
    return {"id": jid, "queued": True}


# ================================================================ jobs: one
def _job(job_id):
    j = db.q1("SELECT * FROM jobs WHERE id=%s", (job_id,))
    if not j:
        raise HTTPException(404, "This job no longer exists.")
    return j


@app.get("/api/jobs/{job_id}")
def job(job_id: int):
    j = db.q1("SELECT j.*, s.name AS source, s.kind AS source_kind FROM jobs j LEFT JOIN sources s ON s.id=j.source_id "
              "WHERE j.id=%s", (job_id,))
    if not j:
        raise HTTPException(404, "This job no longer exists.")
    if not j["seen"]:
        db.q("UPDATE jobs SET seen=true WHERE id=%s", (job_id,))
    j["contacts"] = db.q("SELECT * FROM contacts WHERE job_id=%s ORDER BY id", (job_id,))
    j["linkedin_search"] = contacts.linkedin_search_url(j["company"]) if j["company"] else None
    j["document"] = db.q1("SELECT cover_letter, changes, qc, qc_passed, attempts, created_at FROM documents WHERE job_id=%s",
                          (job_id,))
    return j


@app.post("/api/jobs/{job_id}")
def update_job(job_id: int, body: dict = Body(...)):
    _job(job_id)
    if "user_status" in body:
        if body["user_status"] not in DECISIONS:
            raise HTTPException(400, "unknown decision")
        db.q("UPDATE jobs SET user_status=%s, user_status_at=now() WHERE id=%s", (body["user_status"], job_id))
    for k in ("notes", "title", "company", "location", "url"):
        if k in body:
            db.q(f"UPDATE jobs SET {k}=%s WHERE id=%s", ((body[k] or "").strip(), job_id))
    for k in ("starred", "seen"):
        if k in body:
            db.q(f"UPDATE jobs SET {k}=%s WHERE id=%s", (bool(body[k]), job_id))
    return {"ok": True}


@app.post("/api/jobs/{job_id}/status")          # version 1 path
def set_status(job_id: int, body: dict = Body(...)):
    return update_job(job_id, {"user_status": body.get("user_status")})


@app.post("/api/jobs/{job_id}/letter")
def save_letter(job_id: int, body: dict = Body(...)):
    db.q("UPDATE documents SET cover_letter=%s WHERE job_id=%s", (body.get("cover_letter") or "", job_id))
    return {"ok": True}


@app.post("/api/jobs/{job_id}/description")
def set_description(job_id: int, body: dict = Body(...)):
    _job(job_id)
    desc = (body.get("description") or "").strip()
    if len(desc) < pipeline.SHORT:
        raise HTTPException(400, "Paste the full posting text (at least a few paragraphs).")
    db.q("UPDATE jobs SET description=%s, language=%s, fit_score=NULL WHERE id=%s",
         (desc[:15000], classify.language(desc), job_id))
    pipeline.request([job_id], "generate" if body.get("write") else "screen")
    return {"queued": True}


@app.post("/api/jobs/{job_id}/screen")
def screen_one(job_id: int):
    _job(job_id)
    return {"queued": pipeline.request([job_id], "screen")}


@app.post("/api/jobs/{job_id}/generate")
def generate_one(job_id: int):
    j = _job(job_id)
    if len(j["description"] or "") < pipeline.SHORT:
        raise HTTPException(400, "This posting has no full text yet. Paste it first.")
    return {"queued": pipeline.request([job_id], "generate")}


@app.post("/api/jobs/{job_id}/regenerate")      # version 1 path
def regenerate(job_id: int):
    return generate_one(job_id)


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: int, block: int = 1):
    return _delete([job_id], bool(block))


def _delete(ids, block):
    if block:
        db.q("""INSERT INTO blocked (fingerprint, title, company) SELECT fingerprint, title, company FROM jobs
                WHERE id = ANY(%s) ON CONFLICT DO NOTHING""", (ids,))
    n = len(db.q("DELETE FROM jobs WHERE id = ANY(%s) RETURNING id", (ids,)))
    return {"deleted": n, "blocked": bool(block)}


# ================================================================ documents
def _doc(job_id):
    d = db.q1("SELECT d.*, j.company, j.title FROM documents d JOIN jobs j ON j.id=d.job_id WHERE d.job_id=%s", (job_id,))
    if not d:
        raise HTTPException(404, "No documents for this job yet.")
    return d


def _fname(d, kind, ext):
    slug = lambda s: "".join(ch if ch.isalnum() else " " for ch in (s or "")).split()
    who = " ".join(slug((d["cv"] or {}).get("name", ""))).title() or "CV"
    return f"{who} - {kind} - {' '.join(slug(d['company'])) or 'company'}.{ext}"


@app.get("/api/jobs/{job_id}/cv.html", response_class=HTMLResponse)
def job_cv(job_id: int):
    return _doc(job_id)["cv_html"]


@app.get("/api/jobs/{job_id}/cv.docx")
def job_cv_docx(job_id: int):
    d = _doc(job_id)
    return Response(render.cv_docx(d["cv"] or {}),
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="{_fname(d, "CV", "docx")}"'})


@app.get("/api/jobs/{job_id}/letter.docx")
def job_letter_docx(job_id: int):
    d = _doc(job_id)
    return Response(render.letter_docx(d["cover_letter"], d["cv"] or {}),
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="{_fname(d, "Cover letter", "docx")}"'})


# ================================================================ people at the company
@app.get("/api/contacts")
def all_contacts():
    return db.q("""SELECT c.*, j.title AS job_title, j.company, j.user_status AS job_status
                   FROM contacts c JOIN jobs j ON j.id = c.job_id ORDER BY c.status_at DESC NULLS LAST, c.id DESC""")


@app.post("/api/jobs/{job_id}/contacts/find")
def find_contacts(job_id: int):
    return guard(contacts.find, _job(job_id), guard(pipeline.profile))


@app.post("/api/jobs/{job_id}/contacts")
def add_contact(job_id: int, body: dict = Body(...)):
    if not (body.get("name") or "").strip():
        raise HTTPException(400, "Name is required.")
    cid = guard(contacts.add, _job(job_id), guard(pipeline.profile), body["name"], body.get("title") or "",
                body.get("linkedin_url") or "", body.get("email") or "")
    return {"id": cid}


@app.post("/api/contacts/{cid}")
def update_contact(cid: int, body: dict = Body(...)):
    if "status" in body:
        if body["status"] not in contacts.STATUSES:
            raise HTTPException(400, "unknown status")
        db.q("UPDATE contacts SET status=%s, status_at=now() WHERE id=%s", (body["status"], cid))
    for f in ("note", "message", "linkedin_url", "email"):
        if f in body:
            db.q(f"UPDATE contacts SET {f}=%s WHERE id=%s", (body[f] or "", cid))
    return {"ok": True}


@app.post("/api/contacts/{cid}/rewrite")
def rewrite_contact(cid: int):
    guard(contacts.rewrite, cid, guard(pipeline.profile))
    return {"ok": True}


@app.delete("/api/contacts/{cid}")
def delete_contact(cid: int):
    db.q("DELETE FROM contacts WHERE id=%s", (cid,))
    return {"ok": True}


# ================================================================ sources
@app.get("/api/sources")
def list_sources():
    rows = db.q("""SELECT s.*, (SELECT count(*) FROM jobs j WHERE j.source_id = s.id) AS jobs,
                   (SELECT count(*) FROM jobs j WHERE j.source_id = s.id AND j.fit_score >= %s) AS good
                   FROM sources s ORDER BY s.enabled DESC, s.id""", (int(settings.get("min_fit") or 65),))
    return {"engines": sources.engines_meta(settings.get("countries")), "sources": rows}


def _check_source(kind, cfg):
    if kind not in sources.ENGINES:
        raise HTTPException(400, "Choose a source type.")
    if not isinstance(cfg, dict):
        raise HTTPException(400, "Settings must be a JSON object.")
    for k in ("url",):
        if cfg.get(k) and web.forbidden(cfg[k]):
            raise HTTPException(400, f"{web.host(cfg[k])} does not allow automated access. Use the Email alerts source.")


@app.post("/api/sources")
def add_source(body: dict = Body(...)):
    name, kind, cfg = (body.get("name") or "").strip(), body.get("kind"), body.get("config") or {}
    _check_source(kind, cfg)
    if not name:
        raise HTTPException(400, "Give the source a name.")
    try:
        sid = db.val("INSERT INTO sources (name, kind, config) VALUES (%s,%s,%s) RETURNING id", (name, kind, Jsonb(cfg)))
    except Exception:
        raise HTTPException(409, "A source with this name already exists.")
    return {"id": sid}


@app.post("/api/sources/detect")
def detect_source(body: dict = Body(...)):
    url = (body.get("url") or "").strip()
    if not url:
        raise HTTPException(400, "Paste a URL.")
    if not url.lower().startswith("http"):
        url = "https://" + url
    guess = web.detect(url)
    if guess and guess["kind"] == "webpage":
        try:
            guess = web.detect(url, web.fetch(url).text)
        except Exception as e:
            guess["note"] += f" (could not open the page: {type(e).__name__})"
    host = web.host(url).replace("www.", "")
    guess["name"] = (guess.get("config", {}).get("token") or host.split(".")[0] or "New source").replace("-", " ").title()
    return guess


@app.post("/api/sources/test")
def test_source(body: dict = Body(...)):
    kind, cfg = body.get("kind"), body.get("config") or {}
    _check_source(kind, cfg)
    return pipeline.test_source(kind, cfg, body.get("name") or "Test")


@app.post("/api/sources/{sid}")
def update_source(sid: int, body: dict = Body(...)):
    s = db.q1("SELECT * FROM sources WHERE id=%s", (sid,))
    if not s:
        raise HTTPException(404)
    if "config" in body:
        _check_source(s["kind"], body["config"])
        db.q("UPDATE sources SET config=%s WHERE id=%s", (Jsonb(body["config"]), sid))
    if "name" in body and (body["name"] or "").strip():
        try:
            db.q("UPDATE sources SET name=%s WHERE id=%s", (body["name"].strip(), sid))
        except Exception:
            raise HTTPException(409, "A source with this name already exists.")
    if "enabled" in body:
        db.q("UPDATE sources SET enabled=%s WHERE id=%s", (bool(body["enabled"]), sid))
    return {"ok": True}


@app.post("/api/sources/{sid}/toggle")
def toggle_source(sid: int):
    db.q("UPDATE sources SET enabled = NOT enabled WHERE id=%s", (sid,))
    return {"ok": True}


@app.post("/api/sources/{sid}/run")
def run_source(sid: int):
    return pipeline.collect("manual", [sid])


@app.delete("/api/sources/{sid}")
def delete_source(sid: int, jobs: int = 0):
    if jobs:
        db.q("DELETE FROM jobs WHERE source_id=%s AND user_status IN ('open','skipped')", (sid,))
    db.q("DELETE FROM sources WHERE id=%s", (sid,))
    return {"ok": True}


# ================================================================ blocklist
@app.get("/api/blocked")
def blocked():
    return db.q("SELECT * FROM blocked ORDER BY created_at DESC LIMIT 500")


@app.delete("/api/blocked/{fp}")
def unblock(fp: str):
    db.q("DELETE FROM blocked WHERE fingerprint=%s", (fp,))
    return {"ok": True}


@app.delete("/api/blocked")
def unblock_all():
    return {"removed": len(db.q("DELETE FROM blocked RETURNING fingerprint"))}


# ================================================================ settings
@app.get("/api/settings")
def get_settings():
    return {"values": settings.all(), "defaults": settings.DEFAULTS, "keys": settings.keys_status(),
            "llm_ready": llm.configured(),
            "countries": [{"code": k, "name": v[0], "europe": v[1], "adzuna": k in countries.ADZUNA}
                          for k, v in sorted(countries.C.items(), key=lambda x: x[1][0])],
            "levels": [{"key": k, "label": classify.LEVEL_LABELS[k]} for k in classify.LEVELS],
            "languages": [{"key": k, "label": v} for k, v in classify.LANG_NAMES.items()]}


@app.post("/api/settings")
def save_settings(body: dict = Body(...)):
    return {"values": guard(settings.save, body)}


@app.post("/api/settings/reset")
def reset_setting(body: dict = Body(...)):
    settings.reset(body.get("key") or "")
    return {"values": settings.all()}


@app.post("/api/notify/test")
def notify_test():
    try:
        ok = notify.send("Jobhunter: test alert. Strong new matches will arrive like this.")
    except Exception as e:
        raise HTTPException(400, f"Telegram refused the message: {e}")
    if not ok:
        raise HTTPException(400, "Set TELEGRAM_BOT_TOKEN in .env and your chat id in Settings first.")
    return {"ok": True}


@app.post("/api/retag")
def retag():
    return {"updated": pipeline.retag()}


# ================================================================ overview
@app.get("/api/dashboard")
def dashboard():
    min_fit = int(settings.get("min_fit") or 65)
    v = lambda sql, p=(): db.val(sql, p) or 0
    usage = db.q("SELECT task, calls, input_tokens, output_tokens FROM llm_usage WHERE day = current_date ORDER BY task")
    cfg = settings.all()
    return {
        "counts": {
            "new_today": v("SELECT count(*) FROM jobs WHERE fetched_at::date = current_date"),
            "screened_today": pipeline.screened_today(),
            "waiting": v("SELECT count(*) FROM jobs WHERE status='new' AND user_status='open'"),
            "good_open": v("SELECT count(*) FROM jobs WHERE user_status='open' AND fit_score >= %s", (min_fit,)),
            "shortlisted": v("SELECT count(*) FROM jobs WHERE user_status='shortlisted'"),
            "ready": v("SELECT count(*) FROM jobs WHERE status='ready' AND user_status IN ('open','shortlisted')"),
            "applied_week": v("SELECT count(*) FROM jobs WHERE user_status IN ('applied','screening','interview','offer') "
                              "AND user_status_at >= now() - interval '7 days'"),
            "in_process": v("SELECT count(*) FROM jobs WHERE user_status IN ('applied','screening','interview')"),
            "interviews": v("SELECT count(*) FROM jobs WHERE user_status='interview'"),
            "offers": v("SELECT count(*) FROM jobs WHERE user_status='offer'"),
            "total": v("SELECT count(*) FROM jobs"),
        },
        "funnel": {k: v("SELECT count(*) FROM jobs WHERE " + w, p) for k, w, p in [
            ("collected", "true", ()), ("screened", "fit_score IS NOT NULL", ()),
            ("good", "fit_score >= %s", (min_fit,)), ("written", "status IN ('ready','qc_failed')", ()),
            ("applied", "user_status IN ('applied','screening','interview','offer','rejected')", ()),
            ("interview", "user_status IN ('interview','offer')", ()), ("offer", "user_status='offer'", ())]},
        "per_day": db.q("""SELECT d::date AS day,
                             (SELECT count(*) FROM jobs WHERE fetched_at::date = d::date) AS collected,
                             (SELECT count(*) FROM jobs WHERE screened_at::date = d::date) AS screened,
                             (SELECT count(*) FROM jobs WHERE screened_at::date = d::date AND fit_score >= %s) AS good
                           FROM generate_series(current_date - 13, current_date, interval '1 day') d ORDER BY d""", (min_fit,)),
        "top": db.q(f"SELECT {LIST_COLS} {FROM} WHERE j.user_status='open' AND j.fit_score >= %s "
                    "ORDER BY j.fit_score DESC, j.posted_at DESC NULLS LAST LIMIT 6", (min_fit,)),
        "usage": usage, "calls_today": sum(u["calls"] for u in usage), "call_cap": cfg.get("llm_daily_call_cap"),
        "screen_cap": {"per_run": cfg.get("screen_per_run"), "per_day": cfg.get("screen_per_day")},
        "sources": {"enabled": v("SELECT count(*) FROM sources WHERE enabled"),
                    "failing": db.q("SELECT id, name, last_error FROM sources WHERE enabled AND last_status='error'")},
        "runs": db.q("SELECT * FROM runs ORDER BY id DESC LIMIT 5"),
        "next_run": scheduler.next_due(), "llm_ready": llm.configured(), "countries": cfg.get("countries"),
        "profile_ok": len((db.val("SELECT cv_text FROM profile WHERE id=1") or "").strip()) >= 200,
    }


# ================================================================ profile
@app.get("/api/profile")
def get_profile():
    return db.q1("SELECT cv_text, extra_facts, updated_at FROM profile WHERE id=1")


@app.post("/api/profile")
def save_profile(body: dict = Body(...)):
    db.q("UPDATE profile SET cv_text=%s, extra_facts=%s, updated_at=now() WHERE id=1",
         ((body.get("cv_text") or "").strip(), (body.get("extra_facts") or "").strip()))
    return {"ok": True}


@app.post("/api/profile/extract")
async def extract(file: UploadFile = File(...)):
    data = await file.read()
    name = (file.filename or "").lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader
        text = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    elif name.endswith(".docx"):
        import docx
        text = "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)
    else:
        text = data.decode("utf-8", "replace")
    return {"text": text.strip()}
