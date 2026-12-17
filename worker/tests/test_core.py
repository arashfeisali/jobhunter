import datetime as dt
from app import countries as C, sources, pipeline, db, settings, llm

NOW = dt.datetime.now(dt.timezone.utc)
LONG = ("We build n8n workflows and LLM pipelines for our customers. You will work with the team on our platform "
        "and you have experience with APIs and automation. ") * 6


def item(title, location="Berlin, Germany", desc=LONG, days=1, remote=False, company="Acme", **kw):
    return dict(ext_id=title, title=title, company=company, location=location, url="https://example.com/" + title,
                description=desc, posted_at=NOW - dt.timedelta(days=days), remote=remote, **kw)


# ---------------------------------------------------------------- countries
def test_resolve_countries_and_remote():
    sel = ["DE", "NL"]
    assert C.resolve("Berlin", False, None, sel, "europe")[:2] == ("DE", True)
    assert C.resolve("Amsterdam, NL", False, None, sel, "europe")[:2] == ("NL", True)
    assert C.resolve("Paris, France", False, None, sel, "europe")[1] is False
    assert C.resolve("Remote - Europe", True, None, sel, "europe")[:2] == ("REMOTE", True)
    assert C.resolve("Remote (US only)", True, None, sel, "europe")[1] is False
    assert C.resolve("Remote (US only)", True, None, sel, "worldwide")[1] is True
    assert C.resolve("Remote - Europe", True, None, sel, "off")[1] is False
    assert C.resolve("Remote, Spain", True, None, sel, "europe")[1] is False      # tied to another country, no region
    assert C.resolve("Remote, Spain (EMEA)", True, None, sel, "europe")[:2] == ("REMOTE", True)
    assert C.resolve("Milano", False, None, ["IT"], "off")[:2] == ("IT", True)
    assert C.resolve("", False, "DE", sel, "off")[:2] == ("DE", True)


def test_normalize_reasons():
    cfg = settings.all()
    assert sources.normalize(item("Workflow Automation Engineer"), cfg)[0]["country"] == "DE"
    assert sources.normalize(item("Workflow Automation Engineer", days=60), cfg)[1].startswith("older")
    assert sources.normalize(item("Sales Manager"), cfg)[1] == "title matches an exclude word"
    plain = "We are a friendly team and you will help us every day with many tasks in the office. " * 6
    assert sources.normalize(item("Office Assistant", desc=plain), cfg)[1] == "title has none of your include words"
    assert sources.normalize(item("Office Assistant"), cfg)[0] is not None      # n8n in the text always counts
    assert sources.normalize(item("Automation Engineer", desc=plain), cfg)[1] == "description has none of your keywords"
    assert sources.normalize(item("Werkstudent Automation"), cfg)[0] is None
    assert sources.normalize(item("Automation Engineer", location="Lyon"), cfg)[1] == "country not selected"
    row, _ = sources.normalize(item("Senior n8n Engineer"), cfg)
    assert row["level"] == "senior" and row["category"] == "Automation & workflow" and row["prefilter"] > 0


# ---------------------------------------------------------------- collect, block, screen, write
def fake_engine(monkeypatch, items):
    monkeypatch.setitem(sources.ENGINES["remotive"], "fn", lambda cfg, ctx, name: list(items))


def only_remotive():
    db.q("UPDATE sources SET enabled = (kind = 'remotive')")


def test_collect_dedupe_block(monkeypatch):
    only_remotive()
    fake_engine(monkeypatch, [item("n8n Automation Engineer"), item("n8n Automation Engineer"),
                              item("Sales Lead"), item("LLM Engineer", location="Amsterdam")])
    r = pipeline.collect()
    src = r["sources"][0]
    assert r["new"] == 2 and src["rejected"]["duplicate in this source"] == 1
    assert pipeline.collect()["new"] == 0                                  # already in the list
    jid = db.val("SELECT id FROM jobs WHERE title='LLM Engineer'")
    from app.main import _delete
    _delete([jid], True)
    r = pipeline.collect()
    assert r["new"] == 0 and r["sources"][0]["rejected"]["you deleted and blocked it"] == 1


def test_screen_caps_and_language(monkeypatch):
    only_remotive()
    de = ("Wir suchen eine Person für unser Team und du bist mit deiner Erfahrung bei uns. Deine Aufgaben sind "
          "die Automatisierung der Prozesse mit n8n und wir bieten dir eine Stelle mit Kenntnissen für unsere Kunden. ") * 5
    fake_engine(monkeypatch, [item(f"n8n Engineer {i}") for i in range(6)] + [item("Automatisierung Engineer", desc=de)])
    pipeline.collect()
    settings.save({"screen_per_run": 3, "screen_per_day": 5})
    r = pipeline.screen()
    assert r["screened"] == 3
    r = pipeline.screen()
    assert r["screened"] == 2                                              # daily cap: 5
    assert pipeline.screen()["limit"] == 0
    settings.save({"screen_per_day": 50})
    pipeline.screen()
    j = db.q1("SELECT * FROM jobs WHERE title='Automatisierung Engineer'")
    assert j["fit_score"] == 10 and j["fit"]["skipped_llm"]                # no AI call for a German-only posting
    assert llm.calls_today_for("screen") == 6


def test_queue_generate_and_qc(monkeypatch):
    only_remotive()
    fake_engine(monkeypatch, [item("n8n Engineer"), item("Automation Engineer")])
    pipeline.collect()
    ids = [r["id"] for r in db.q("SELECT id FROM jobs ORDER BY id")]
    assert pipeline.request(ids[:1], "generate") == 1
    pipeline.process_queue(5)
    j = db.q1("SELECT * FROM jobs WHERE id=%s", (ids[0],))
    assert j["status"] == "ready" and j["fit_score"] == 88                 # screened first, then written
    monkeypatch.setenv("LLM_MOCK", "bad")
    pipeline.request(ids[1:], "generate")
    pipeline.process_queue(5)
    d = db.q1("SELECT * FROM documents WHERE job_id=%s", (ids[1],))
    assert d["qc_passed"] is False and d["attempts"] == 2
    assert any("Kubernetes" in x for x in d["qc"]["hard_failures"])


def test_auto_generate_respects_threshold(monkeypatch):
    only_remotive()
    fake_engine(monkeypatch, [item("n8n Engineer"), item("Automation Engineer")])
    pipeline.collect()
    settings.save({"auto_generate": True, "auto_generate_min_fit": 80})
    r = pipeline.screen()
    assert r["auto_queued"] == 1                                           # only the 88, not the 74


def test_cycle_and_cap(monkeypatch):
    only_remotive()
    fake_engine(monkeypatch, [item(f"n8n Engineer {i}") for i in range(4)])
    settings.save({"llm_daily_call_cap": 2})
    out = pipeline.cycle("test")
    assert out["screen"]["screened"] == 2 and "limit reached" in out["screen"]["stopped"]
    assert db.q1("SELECT status FROM runs ORDER BY id DESC LIMIT 1")["status"] == "done"
