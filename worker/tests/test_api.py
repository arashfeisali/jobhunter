import datetime as dt
from app import db, pipeline, settings, sources
from tests.test_core import item, fake_engine, only_remotive


def seed(monkeypatch):
    only_remotive()
    fake_engine(monkeypatch, [item("n8n Engineer", days=1), item("Senior Automation Engineer", days=10),
                              item("LLM Engineer", location="Amsterdam", days=40 - 15),
                              item("Integration Engineer", location="Remote - Europe", remote=True, days=2)])
    pipeline.collect()


def test_auth(client):
    from fastapi.testclient import TestClient
    from app.main import app
    assert TestClient(app).get("/api/facets").status_code == 401
    assert TestClient(app).get("/api/facets", auth=("u", "p")).status_code == 200
    assert TestClient(app).get("/healthz").status_code == 200


def test_filters_and_facets(client, monkeypatch):
    seed(monkeypatch)
    g = lambda **p: client.get("/api/jobs", params=p).json()
    assert g()["total"] == 4
    assert g(country="NL")["total"] == 1
    assert g(country="REMOTE")["total"] == 1
    assert g(level="senior")["total"] == 1
    assert g(posted="7d")["total"] == 2
    assert g(q="llm")["total"] == 1
    assert g(company="acme", title="engineer")["total"] == 4
    assert g(screened="no")["total"] == 4
    f = client.get("/api/facets").json()
    assert f["country"]["DE"] == 2 and f["views"]["inbox"] == 4


def test_bulk_and_protection(client, monkeypatch):
    seed(monkeypatch)
    ids = [r["id"] for r in db.q("SELECT id FROM jobs ORDER BY id")]
    assert client.post("/api/jobs/bulk", json={"ids": ids[:2], "action": "decision:shortlisted"}).json()["affected"] == 2
    client.post(f"/api/jobs/{ids[0]}", json={"user_status": "applied"})
    r = client.post("/api/jobs/bulk", json={"filter": {"view": "all"}, "action": "delete_block"}).json()
    assert r["affected"] == 3 and r["kept_applications"] == 1
    assert db.val("SELECT count(*) FROM blocked") == 3
    assert client.post("/api/jobs/bulk", json={"filter": {"view": "inbox"}, "action": "screen"}).json()["affected"] == 0


def test_screen_generate_docs_export(client, monkeypatch):
    seed(monkeypatch)
    jid = db.val("SELECT id FROM jobs WHERE title='n8n Engineer'")
    assert client.post(f"/api/jobs/{jid}/generate").json()["queued"] == 1
    pipeline.process_queue(5)
    j = client.get(f"/api/jobs/{jid}").json()
    assert j["status"] == "ready" and j["document"]["qc_passed"] and j["seen"] is False   # seen flips after this read
    assert client.get(f"/api/jobs/{jid}").json()["seen"] is True
    assert client.get(f"/api/jobs/{jid}/cv.docx").content[:2] == b"PK"
    assert client.get(f"/api/jobs/{jid}/letter.docx").status_code == 200
    csv = client.get("/api/export.csv", params={"docs": "1"}).text
    assert "n8n Engineer" in csv and csv.count("\n") == 2


def test_manual_and_description(client):
    long = "We need n8n and LLM work for our team and you will build things with us. " * 10
    r = client.post("/api/jobs/manual", json={"title": "n8n Engineer", "company": "Acme", "location": "Berlin",
                                              "description": long, "write": True}).json()
    pipeline.process_queue(5)
    assert db.q1("SELECT status FROM jobs WHERE id=%s", (r["id"],))["status"] == "ready"
    assert client.post("/api/jobs/manual", json={"title": "x", "description": "short"}).status_code == 400


def test_settings_validation(client):
    assert client.post("/api/settings", json={"countries": ["de", "it"]}).json()["values"]["countries"] == ["DE", "IT"]
    assert client.post("/api/settings", json={"schedule_minutes": 1}).status_code == 400
    assert client.post("/api/settings", json={"nope": 1}).status_code == 400
    s = client.get("/api/settings").json()
    assert s["values"]["countries"] == ["DE", "IT"] and any(c["code"] == "IT" for c in s["countries"])


def test_sources_api(client, monkeypatch):
    fake_engine(monkeypatch, [item("n8n Engineer"), item("Cook", desc="Kitchen work for a restaurant team. " * 20)])
    t = client.post("/api/sources/test", json={"kind": "remotive", "config": {}}).json()
    assert t["kept"] == 1 and t["sample"][0]["title"] == "n8n Engineer"
    assert db.val("SELECT count(*) FROM jobs") == 0                          # a test writes nothing
    d = client.post("/api/sources/detect", json={"url": "jobs.lever.co/acme"}).json()
    assert d["kind"] == "lever" and d["config"]["token"] == "acme"
    assert client.post("/api/sources", json={"name": "L", "kind": "rss", "config": {"url": "https://www.indeed.com/rss"}}).status_code == 400
    sid = client.post("/api/sources", json={"name": "Acme", "kind": "greenhouse", "config": {"token": "acme"}}).json()["id"]
    assert client.post(f"/api/sources/{sid}", json={"enabled": False}).json()["ok"]
    meta = client.get("/api/sources").json()
    assert any(e["kind"] == "workday" for e in meta["engines"])


def test_run_queue_and_dashboard(client):
    r = client.post("/api/run").json()
    assert r["status"] == "queued" and client.post("/api/run").json()["already"]
    d = client.get("/api/dashboard").json()
    assert "funnel" in d and len(d["per_day"]) == 14 and d["profile_ok"]


def test_cleanup(client, monkeypatch):
    seed(monkeypatch)
    r = client.post("/api/cleanup", json={"days": 9, "block": True}).json()
    assert r["deleted"] == 2
