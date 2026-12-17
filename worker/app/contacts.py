"""People at the hiring company: found via Apollo (optional) or added by hand, each with an English opener."""
import os, re, urllib.parse
import httpx
from . import db, llm, qc, settings

API = "https://api.apollo.io/api/v1"
DEFAULT_TITLES = ("CTO,Head of Engineering,VP Engineering,Engineering Manager,Head of Automation,Head of AI,"
                  "Founder,Co-Founder,Head of Operations,Talent Acquisition,Recruiter,Head of People")
STATUSES = ("to_contact", "request_sent", "connected", "replied", "no_reply")


def titles():
    return settings.get("contact_titles") or [t.strip() for t in DEFAULT_TITLES.split(",")]


def linkedin_search_url(company):
    kw = f'{company} (CTO OR "Head of Engineering" OR "Engineering Manager" OR Founder OR Recruiter OR "Talent Acquisition")'
    return "https://www.linkedin.com/search/results/people/?keywords=" + urllib.parse.quote(kw)


def _post(path, body):
    key = os.environ.get("APOLLO_API_KEY")
    if not key:
        raise RuntimeError("APOLLO_API_KEY is not set. Use the LinkedIn search link and add people by hand, or set the key.")
    r = httpx.post(API + path, json=body, timeout=30,
                   headers={"X-Api-Key": key, "Content-Type": "application/json", "Cache-Control": "no-cache"})
    if r.status_code >= 400:
        raise RuntimeError(f"Apollo HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


def write_opener(prof, job, c):
    """Returns (note, message, warning). One retry if the deterministic check fails."""
    feedback, out, problems = None, {}, []
    for _ in range(2):
        out = llm.opener(prof, job, c, feedback)
        note, msg = (out.get("note") or "").strip(), (out.get("message") or "").strip()
        problems = []
        if len(note) > 300:
            problems.append(f"connection note is {len(note)} characters; LinkedIn allows 300")
        master = prof["cv_text"] + "\n" + (prof["extra_facts"] or "")
        extra = qc._nums(note + " " + msg) - qc._nums(master) - qc._nums(job["title"] + " " + job["description"])
        problems += [f"number '{n}' is not in the master CV" for n in sorted(extra)]
        low = (note + " " + msg).lower()
        problems += [f"banned phrase: '{p}'" for p in qc.BANNED_PHRASES if p in low]
        if not problems:
            return note, msg, None
        feedback = problems
    return (out.get("note") or "")[:300], out.get("message") or "", "; ".join(problems)


def add(job, prof, name, title="", linkedin_url="", email="", apollo_id=None, source="manual", org=""):
    c = dict(name=name.strip(), title=(title or "").strip())
    note, msg, warn = write_opener(prof, job, c)
    return db.q1("""INSERT INTO contacts (job_id, org, name, title, linkedin_url, email, apollo_id, source, note, message, warning)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                 (job["id"], org or job["company"], c["name"], c["title"], (linkedin_url or "").strip(),
                  (email or "").strip(), apollo_id, source, note, msg, warn))["id"]


def rewrite(cid, prof):
    c = db.q1("SELECT * FROM contacts WHERE id=%s", (cid,))
    job = db.q1("SELECT * FROM jobs WHERE id=%s", (c["job_id"],)) if c else None
    if not job:
        raise RuntimeError("contact not found")
    note, msg, warn = write_opener(prof, job, c)
    db.q("UPDATE contacts SET note=%s, message=%s, warning=%s WHERE id=%s", (note, msg, warn, cid))


def find(job, prof, limit=None):
    """Apollo: company -> people with relevant titles. Enrichment (name / LinkedIn / email) may spend credits."""
    limit = limit or int(settings.get("contacts_per_job") or 3)
    if not (job["company"] or "").strip():
        raise RuntimeError("This posting has no company name.")
    res = _post("/mixed_companies/search", {"q_organization_name": job["company"], "per_page": 3})
    orgs = (res.get("organizations") or []) + (res.get("accounts") or [])
    if not orgs:
        raise RuntimeError(f"Apollo has no company called '{job['company']}'.")
    org = orgs[0]
    org_id = org.get("organization_id") or org.get("id")
    org_label = " / ".join(x for x in [org.get("name"), org.get("primary_domain") or org.get("domain")] if x)
    people = _post("/mixed_people/api_search", {"organization_ids": [org_id], "person_titles": titles(),
                                                "per_page": 10}).get("people") or []
    have = {r["apollo_id"] for r in db.q("SELECT apollo_id FROM contacts WHERE job_id=%s", (job["id"],))}
    added = 0
    for p in people:
        if added >= limit:
            break
        if not p.get("id") or p["id"] in have:
            continue
        if not (p.get("last_name") and p.get("linkedin_url")):
            try:
                p = {**p, **(_post("/people/match", {"id": p["id"]}).get("person") or {})}
            except RuntimeError:
                pass
        name = p.get("name") or " ".join(x for x in [p.get("first_name"), p.get("last_name")] if x)
        if not name:
            continue
        email = p.get("email") or ""
        if "email_not_unlocked" in email:
            email = ""
        add(job, prof, name, p.get("title") or "", p.get("linkedin_url") or "", email, p["id"], "apollo", org_label)
        added += 1
    return {"added": added, "company_matched": org_label}
