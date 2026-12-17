"""AI model calls. Providers: OpenAI, Anthropic, or any OpenAI-compatible endpoint (OpenRouter, Groq, Gemini,
Ollama...). Every call is counted per day and task; a daily cap stops runaway cost."""
import os, re, json, datetime as dt
import httpx
from . import db, settings


class CapReached(RuntimeError):
    pass


def _today():
    return db.val("SELECT current_date")  # the database clock decides what "today" is, everywhere


def calls_today():
    return int(db.val("SELECT coalesce(sum(calls),0) FROM llm_usage WHERE day = %s", (_today(),)) or 0)


def calls_today_for(task):
    return int(db.val("SELECT coalesce(sum(calls),0) FROM llm_usage WHERE day = %s AND task = %s", (_today(), task)) or 0)


def _record(task, tin, tout):
    db.q("""INSERT INTO llm_usage (day, task, calls, input_tokens, output_tokens) VALUES (%s,%s,1,%s,%s)
            ON CONFLICT (day, task) DO UPDATE SET calls = llm_usage.calls + 1,
              input_tokens = llm_usage.input_tokens + EXCLUDED.input_tokens,
              output_tokens = llm_usage.output_tokens + EXCLUDED.output_tokens""", (_today(), task, int(tin or 0), int(tout or 0)))


def provider():
    return (settings.get("llm_provider") or "openai").lower()


def configured():
    if os.environ.get("LLM_MOCK"):
        return True
    p = provider()
    return bool(os.environ.get({"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}.get(p, "LLM_API_KEY")))


def model_for(task):
    s = settings.all()
    m = {"screen": s.get("screen_model"), "extract": s.get("screen_model"), "generate": s.get("writer_model"),
         "opener": s.get("writer_model"), "qc": s.get("qc_model")}.get(task)
    return (m or s.get("llm_model") or "").strip()


def parse_json(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except Exception:
        a, b = t.find("{"), t.rfind("}")
        if a >= 0 and b > a:
            return json.loads(t[a:b + 1])
        raise RuntimeError("The AI model did not return JSON: " + t[:200])


def chat_json(task, system, user, max_tokens=4000):
    cap = int(settings.get("llm_daily_call_cap") or 0)
    if cap and calls_today() >= cap:
        raise CapReached(f"Daily AI call limit reached ({cap}). Raise it in Settings or wait until tomorrow.")
    if os.environ.get("LLM_MOCK"):
        _record(task, 0, 0)
        return _mock(task, user)
    p, model = provider(), model_for(task)
    if not model:
        raise RuntimeError("No AI model set. Choose one in Settings.")
    if p == "anthropic":
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set in .env")
        r = httpx.post("https://api.anthropic.com/v1/messages", timeout=300,
                       headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                       json={"model": model, "max_tokens": max_tokens,
                             "system": system + "\nReply with one JSON object and nothing else.",
                             "messages": [{"role": "user", "content": user}]})
        if r.status_code >= 400:
            raise RuntimeError(f"Anthropic HTTP {r.status_code}: {r.text[:300]}")
        d = r.json()
        u = d.get("usage") or {}
        _record(task, u.get("input_tokens"), u.get("output_tokens"))
        return parse_json("".join(b.get("text", "") for b in d.get("content") or [] if b.get("type") == "text"))

    if p == "openai":
        key = os.environ.get("OPENAI_API_KEY")
        base = (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        if not key:
            raise RuntimeError("OPENAI_API_KEY is not set in .env")
    else:
        key = os.environ.get("LLM_API_KEY") or "none"
        base = (settings.get("llm_base_url") or os.environ.get("LLM_BASE_URL") or "").rstrip("/")
        if not base:
            raise RuntimeError("Set the endpoint URL for the compatible provider in Settings.")
    body = {"model": model, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    r = httpx.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=300, json=body)
    if r.status_code == 400 and "response_format" in r.text:
        body.pop("response_format")
        body["messages"][0]["content"] += "\nReply with one JSON object and nothing else."
        r = httpx.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=300, json=body)
    if r.status_code >= 400:
        raise RuntimeError(f"AI model HTTP {r.status_code}: {r.text[:300]}")
    d = r.json()
    u = d.get("usage") or {}
    _record(task, u.get("prompt_tokens"), u.get("completion_tokens"))
    return parse_json(d["choices"][0]["message"]["content"])


# ================================================================ prompts
def _ctx(prof, job):
    return (f"MASTER_CV:\n{prof['cv_text']}\n\nEXTRA_FACTS (true, confirmed by the candidate):\n"
            f"{prof['extra_facts'] or '(none)'}\n\nJOB\nTITLE: {job['title']}\nCOMPANY: {job['company']}\n"
            f"LOCATION: {job['location']} (remote: {job['remote']})\nPOSTING:\n{job['description'][:8000]}")


def screen_system():
    s = settings.all()
    cats = list((s.get("categories") or {}).keys()) + ["Other"]
    rules = "\n".join(f"- {r}" for r in s.get("hard_rules") or [])
    return f"""You screen one job posting against one candidate, as a strict technical recruiter. Output JSON only:
{{"fit": 0-100, "verdict": "one line: the main reason for the score",
 "summary": "two short sentences: what the role actually is and who it is for",
 "matches": [{{"requirement": "", "evidence": ""}}],
 "gaps": [{{"requirement": "", "blocking": true|false, "note": ""}}],
 "language": "languages the posting requires, and at what level",
 "category": one of {json.dumps(cats)},
 "level": one of ["intern", "junior", "mid", "senior", "lead", "manager", "unknown"],
 "work_mode": "remote" | "hybrid" | "onsite" | "unknown",
 "salary": "salary as stated in the posting, or empty",
 "visa": "yes" | "no" | "unknown"  (does the posting say it sponsors visas or relocation),
 "red_flags": ["anything that makes the posting doubtful: vague role, commission-only, agency spam"]}}
Rules:
- Evidence must come from MASTER_CV or EXTRA_FACTS only. 3-5 matches at most. Do not flatter.
- CANDIDATE LOCATION: {s.get('candidate_location')}
- WHERE THE CANDIDATE CAN WORK: {s.get('candidate_mobility')} An onsite role somewhere else: fit <= 30.
- CANDIDATE LANGUAGES: {s.get('candidate_languages')} A language the role requires (at any level) that the candidate
  does not have at that level is blocking, fit <= 30. A posting written in another language with no clear sign that
  English is the working language counts as requiring that language. "Nice to have" is a non-blocking gap.
{rules}"""


def gen_system():
    s = settings.all()
    lo, hi = int(s.get("letter_min_words") or 180), int(s.get("letter_max_words") or 230)
    return f"""You tailor a CV and write a cover letter for one job posting. Output JSON only:
{{"cv": {{"name": "", "contact": "", "headline": "", "summary": "",
        "skills": [{{"group": "", "items": [""]}}],
        "projects": [{{"title": "", "stack": "", "bullets": [""]}}],
        "experience": [{{"company": "", "title": "", "dates": "", "location": "", "bullets": [""]}}],
        "education": [""], "languages": ""}},
 "cover_letter": "", "changes": ["what changed vs the master CV and why"]}}
HARD RULES - a QC step rejects any violation:
- Use ONLY facts in MASTER_CV and EXTRA_FACTS. Never invent or alter employers, job titles, dates, tools, metrics or numbers.
- Copy name, contact line, company names, job titles and date ranges verbatim from MASTER_CV.
- Every skill item must be a tool or skill that appears in MASTER_CV or EXTRA_FACTS. Missing skills stay missing.
- You may reorder, cut, merge and rephrase bullets, re-group skills and rewrite headline/summary. Mirror the posting's
  wording only where the candidate verifiably has that experience. Put the most relevant material first; cut what does not serve this role.
- No client or brand names beyond those in MASTER_CV. No API keys, URLs of private systems or hostnames.
- English only, even if the posting is in another language.
- Clean, professional, understated. No filler adjectives.
COVER LETTER: {lo}-{hi} words, plain text, paragraphs separated by blank lines, starts with "Dear <team or name>,".
First sentence is specific to this company or role, taken from the posting - never "I am writing to apply".
Exactly one concrete proof from the candidate's real work, with its real number. Close with a soft, low-pressure line.
Never use: "passionate about", "great fit", "excited", "thrilled", "I believe". Numbers only from MASTER_CV.
If the posting lists a requirement the candidate lacks, do not claim it and do not draw attention to it."""


OPENER_SYS = """You write a first LinkedIn contact for a job seeker to ONE person at a hiring company. Output JSON only:
{"note": "connection request note, max 280 characters", "message": "first message after they accept, 50-90 words"}
Rules:
- English only. Address the person by first name. Plain, understated, peer-to-peer. No flattery, no "I admire",
  no "hope you are well", no "passionate", "excited", "great fit", "I believe". No emojis.
- Fit the person's role: to a recruiter / talent person, say you are applying for the role and offer the one most
  relevant fact; to an engineering or company leader, connect one specific thing from the posting (their stack or
  problem) to one specific thing the candidate has built. To a founder, keep it shortest.
- Exactly one concrete fact from MASTER_CV, with its real number if it has one. Nothing invented. No numbers that
  are not in MASTER_CV. Do not claim to know the person, their work, or anything about them beyond name and title.
- The note names the role. It asks for nothing. The message ends with one light, optional question - not a request
  for a referral, a call, or a favour."""

QC_SYS = """You are a strict QC reviewer of a tailored CV and cover letter. Output JSON only:
{"score": 0-100, "pass": true|false, "fabricated": ["claim not traceable to MASTER_CV/EXTRA_FACTS"],
 "issues": ["concrete problem"], "missing_keywords": ["posting keyword the candidate really has but the CV omits"]}
Check, in order:
1. Traceability: every employer, title, date, tool, metric and claim in CV and letter exists in MASTER_CV or EXTRA_FACTS.
   Exaggeration counts (e.g. "led" where the source says "built", "expert" where the source says nothing).
2. Relevance: the CV is ordered and worded for THIS posting; real matching keywords from the posting are present.
3. Cover letter: opening is specific to this company (would not fit another company unchanged), one concrete proof,
   soft closing, no cliches, understated tone, correct company name and role.
4. Language quality: clean professional English, no typos.
pass=false if anything is fabricated or exaggerated, or if the letter is generic. Be specific in issues - they are fed
back to the writer."""

EXTRACT_SYS = {
    "links": """From the links found on a careers or job listing page, return only links that open ONE individual job
posting (not categories, filters, login, blog, social or the company homepage). Output JSON only:
{"jobs": [{"title": "job title from the link text", "url": "exact url from the list", "location": "if shown, else empty"}]}""",
    "email": """Extract every job listed in this job alert email. Output JSON only:
{"jobs": [{"title": "", "company": "", "location": "", "url": "the job's own link, copied exactly from the email"}]}
Skip ads, 'see all jobs' links, settings and unsubscribe links. Never invent a URL.""",
}


def score(prof, job):
    return chat_json("screen", screen_system(), _ctx(prof, job), 2500)


def generate(prof, job, feedback=None):
    user = _ctx(prof, job)
    if feedback:
        user += "\n\nYOUR PREVIOUS DRAFT WAS REJECTED BY QC. Fix every point:\n- " + "\n- ".join(feedback)
    return chat_json("generate", gen_system(), user, 6000)


def review(prof, job, out):
    user = _ctx(prof, job) + "\n\nTAILORED_CV_JSON:\n" + json.dumps(out.get("cv"), ensure_ascii=False) + \
        "\n\nCOVER_LETTER:\n" + (out.get("cover_letter") or "")
    return chat_json("qc", QC_SYS, user, 2500)


def opener(prof, job, contact, feedback=None):
    user = _ctx(prof, job) + f"\n\nPERSON\nNAME: {contact['name']}\nTITLE: {contact.get('title') or 'unknown'}"
    if feedback:
        user += "\n\nYOUR PREVIOUS DRAFT WAS REJECTED. Fix:\n- " + "\n- ".join(feedback)
    return chat_json("opener", OPENER_SYS, user, 1500)


def extract(kind, text):
    """Used by the 'Any web page' and 'Email alerts' sources. Returns a list of dicts."""
    if not configured():
        return []
    return chat_json("extract", EXTRACT_SYS[kind], text[:30000], 4000).get("jobs") or []


# ================================================================ test double (LLM_MOCK=1)
def _mock(task, user=""):
    if task == "opener":
        return {"note": "Hi Jana, I am applying for the automation role at Acme.",
                "message": "Hi Jana, I rebuilt a system as 27 n8n workflows. Is n8n self-hosted at Acme?"}
    if task == "screen":
        m = re.search(r"TITLE: (.*)", user)
        title = (m.group(1) if m else "").lower()
        fit = 88 if "n8n" in title else 74 if "automation" in title else 45 if "ai" in title else 30
        return {"fit": fit, "verdict": "mock verdict", "summary": "Builds automations. For a mid-level engineer.",
                "matches": [{"requirement": "n8n", "evidence": "27 workflows"}],
                "gaps": [{"requirement": "German B2", "blocking": False, "note": "nice to have"}], "language": "English",
                "category": "Automation & workflow", "level": "mid", "work_mode": "remote", "salary": "", "visa": "unknown",
                "red_flags": []}
    if task == "qc":
        return {"score": 92, "pass": True, "fabricated": [], "issues": [], "missing_keywords": []}
    if task == "extract":
        urls = re.findall(r"\| (https?://\S+/jobs?/[\w-]+)", user)
        return {"jobs": [{"title": "Workflow Automation Engineer", "url": u, "location": "Berlin"} for u in urls[:3]]}
    bad = os.environ.get("LLM_MOCK") == "bad"
    return {"cv": {"name": "JANE DOE", "contact": "Berlin, Germany · jane.doe@example.com",
                   "headline": "AI Automation Engineer", "summary": "Builds production workflow systems with n8n.",
                   "skills": [{"group": "Automation", "items": ["n8n", "webhooks", "Kubernetes" if bad else "Zapier"]}],
                   "projects": [{"title": "Multi-Brand AI News Automation", "stack": "n8n · Supabase",
                                 "bullets": ["Rebuilt the system as 27 workflows across three isolated brands."]}],
                   "experience": [{"company": "Northwind Media", "title": "Automation & Process Systems Developer",
                                   "dates": "Nov 2023 – Jul 2026", "location": "Remote",
                                   "bullets": ["Cut manual content operations by " + ("95%" if bad else "60%") + "."]}],
                   "education": ["B.Sc. Computer Software Engineering — Example University"],
                   "languages": "English (professional working)"},
            "cover_letter": "Dear Acme team,\n\nYour posting mentions n8n. I cut manual content operations by 60%.\n\nRegards,\nJane",
            "changes": ["mock"]}
