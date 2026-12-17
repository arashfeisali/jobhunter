"""Engines parsed against recorded-shape payloads (no network)."""
import json
import datetime as dt
from app import sources, settings, web


class R:
    def __init__(self, data=None, text=None, content=None):
        self._d, self.text = data, text or ""
        self.content = content if content is not None else (self.text.encode())

    def json(self):
        return self._d


def ctx(**kw):
    cfg = settings.all()
    cfg.update(kw)
    return sources.Ctx(cfg, test=False)


def test_workday(monkeypatch):
    calls = []

    def fake_post(url, body=None, headers=None, timeout=30):
        calls.append(url)
        return R({"total": 1, "jobPostings": [{"title": "AI Automation Engineer", "externalPath": "/job/Berlin/AI_R1",
                                               "locationsText": "Berlin", "postedOn": "Posted 3 Days Ago"}]})

    def fake_get(url, params=None, headers=None, timeout=30):
        return R({"jobPostingInfo": {"jobDescription": "<p>Build n8n flows</p>", "location": "Berlin, Germany"}})

    monkeypatch.setattr(sources, "post", fake_post)
    monkeypatch.setattr(sources, "get", fake_get)
    out = sources.f_workday({"url": "https://acme.wd3.myworkdayjobs.com/en-US/External"}, ctx(queries=["n8n"]), "Acme")
    assert calls[0] == "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/External/jobs"
    assert out[0]["url"] == "https://acme.wd3.myworkdayjobs.com/External/job/Berlin/AI_R1"
    assert out[0]["description"] == "Build n8n flows" and out[0]["location"] == "Berlin, Germany"
    assert (dt.datetime.now(dt.timezone.utc) - out[0]["posted_at"]).days == 3


def test_hn(monkeypatch):
    def fake_get(url, params=None, headers=None, timeout=30):
        if "search_by_date" in url:
            return R({"hits": [{"title": "Ask HN: Who is hiring? (December 2026)", "objectID": "42"}]})
        return R({"children": [{"id": 7, "created_at": "2026-12-01T10:00:00Z",
                                "text": "Acme | Senior Backend | AI Automation Engineer | Berlin or REMOTE (EU)<p>We use n8n."}]})
    monkeypatch.setattr(sources, "get", fake_get)
    out = sources.f_hn_hiring({}, ctx(), "HN")
    assert out[0]["company"] == "Acme" and out[0]["title"] == "AI Automation Engineer" and out[0]["remote"]


def test_rss_and_atom(monkeypatch):
    rss = """<rss xmlns:tt="https://teamtailor.com"><channel><item><title>LLM Engineer</title><link>https://a/1</link>
             <tt:location>Utrecht</tt:location><description>&lt;p&gt;Hi&lt;/p&gt;</description>
             <pubDate>Mon, 14 Dec 2026 10:00:00 +0000</pubDate></item></channel></rss>"""
    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>n8n Engineer</title><link href="https://b/2"/>
              <id>x2</id><updated>2026-12-14T10:00:00Z</updated><summary>Text</summary></entry></feed>"""
    monkeypatch.setattr(sources, "get", lambda url, *a, **k: R(content=(rss if "rss" in url else atom).encode()))
    a = sources.f_rss({"url": "https://x/jobs.rss"}, ctx(), "X")[0]
    b = sources.f_rss({"url": "https://x/feed.atom"}, ctx(), "X")[0]
    assert a["location"] == "Utrecht" and a["description"] == "Hi" and a["posted_at"].day == 14
    assert b["url"] == "https://b/2" and b["title"] == "n8n Engineer"


def test_json_api(monkeypatch):
    seen = []
    monkeypatch.setattr(sources, "get", lambda url, *a, **k: (seen.append(url), R({"data": {"jobs": [
        {"name": "n8n Engineer", "org": {"n": "Acme"}, "where": "Berlin", "link": "https://j/1", "body": "x"}]}}))[1])
    cfg = {"url": "https://api.x/jobs?q={query}", "items_path": "data.jobs",
           "fields": {"title": "name", "company": "org.n", "location": "where", "url": "link", "description": "body"}}
    out = sources.f_json_api(cfg, ctx(queries=["n8n", "llm"]), "X")
    assert seen == ["https://api.x/jobs?q=n8n", "https://api.x/jobs?q=llm"] and out[0]["company"] == "Acme"


def test_webpage_jsonld_and_links(monkeypatch):
    listing = """<html><a href="/jobs/automation-engineer">Automation Engineer</a><a href="/about">About</a>
      <a href="https://www.linkedin.com/jobs/view/1">LinkedIn</a></html>"""
    detail = """<html><script type="application/ld+json">{"@context":"https://schema.org","@type":"JobPosting",
      "title":"Automation Engineer","datePosted":"2026-12-10","description":"&lt;p&gt;n8n and APIs&lt;/p&gt;",
      "hiringOrganization":{"@type":"Organization","name":"Acme"},
      "jobLocation":{"@type":"Place","address":{"addressLocality":"Berlin","addressCountry":"DE"}}}</script></html>"""
    monkeypatch.setattr(web, "fetch", lambda url, timeout=30: R(text=detail if "/jobs/" in url else listing))
    out = sources.f_webpage({"url": "https://acme.com/careers", "use_ai": False}, ctx(), "Acme")
    assert len(out) == 1 and out[0]["company"] == "Acme" and out[0]["country"] == "DE"
    assert out[0]["description"] == "n8n and APIs"


def test_detect_urls():
    assert web.detect("https://boards.greenhouse.io/acme")["config"] == {"token": "acme"}
    assert web.detect("https://jobs.ashbyhq.com/n8n/123")["kind"] == "ashby"
    assert web.detect("acme.jobs.personio.de")["config"]["token"] == "acme"
    assert web.detect("https://acme.wd5.myworkdayjobs.com/en-US/Careers")["kind"] == "workday"
    assert web.detect("https://www.linkedin.com/jobs/search")["kind"] is None
    assert web.detect("https://x.com/careers", '<iframe src="https://boards.greenhouse.io/embed/job_board?for=xco">')["config"] \
        == {"token": "xco"}


def test_skip_when_country_not_covered():
    try:
        sources.fetch("reed", {}, "Reed", ctx(countries=["DE"]))
        assert False
    except sources.Skip as e:
        assert "covered" in str(e) or "REED" in str(e)


def test_private_addresses_refused():
    for u in ("http://localhost:5432/", "http://127.0.0.1/", "http://10.0.0.5/jobs"):
        try:
            web.fetch(u)
            assert False, u
        except PermissionError:
            pass
    try:
        sources.f_rss({"url": "http://127.0.0.1/feed.rss"}, ctx(), "X")
        assert False
    except sources.Skip:
        pass
