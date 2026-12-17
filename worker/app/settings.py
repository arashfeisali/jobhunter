"""Settings edited in the panel. Defaults come from here and from .env; the panel stores only what you change.
API keys never live here: they stay in .env and the panel only shows whether each one is set."""
import os, time, copy
from psycopg.types.json import Jsonb
from . import db


def _env_list(name, default):
    v = os.environ.get(name)
    return [s.strip() for s in (v if v is not None else default).split(",") if s.strip()]


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


DEFAULT_CATEGORIES = {
    "AI & LLM": ["llm", "genai", "gen ai", "generative", "ai engineer", "machine learning", "ml engineer", "prompt",
                 "ai agent", "agentic", "nlp", "rag", "applied ai", "ai developer", "ki"],
    "Automation & workflow": ["automation", "automatisierung", "workflow", "n8n", "zapier", "make.com", "rpa",
                              "low-code", "low code", "no-code", "no code", "process engineer", "hyperautomation"],
    "Integration & APIs": ["integration", "api", "middleware", "ipaas", "etl", "connector"],
    "Solutions & forward deployed": ["solutions engineer", "solution engineer", "forward deployed", "solutions architect",
                                     "sales engineer", "customer engineer", "implementation", "deployment engineer",
                                     "technical consultant", "solutions consultant"],
    "Data": ["data engineer", "data analyst", "analytics", "bi developer", "business intelligence", "data scientist"],
    "Software engineering": ["software engineer", "developer", "backend", "full stack", "fullstack", "python", "frontend"],
    "DevOps & platform": ["devops", "platform engineer", "sre", "site reliability", "cloud engineer", "infrastructure"],
    "Product & operations": ["product manager", "product owner", "operations", "revops", "ops manager", "project manager"],
}

DEFAULTS = {
    # ---------------------------------------------------------------- search
    "countries": _env_list("COUNTRIES", "DE,NL"),
    "remote_scope": os.environ.get("REMOTE_SCOPE", "europe" if os.environ.get("INCLUDE_REMOTE", "1") == "1" else "off"),
    "queries": _env_list("SEARCH_QUERIES", "n8n,workflow automation,AI automation engineer,LLM engineer,"
                                           "integration engineer,low-code developer,automation engineer,"
                                           "forward deployed engineer,solutions engineer"),
    # keyword rules: whole words, case-insensitive, plural "s" allowed. "*" at either end lets the word continue,
    # e.g. "agent*" matches agentic, "*automatisierung" matches Prozessautomatisierung.
    "title_include": ["automation", "*automatisierung", "n8n", "workflow*", "llm", "ai", "ki", "genai", "gen ai",
                      "integration*", "low-code", "low code", "no-code", "no code", "rpa", "agent*", "solutions engineer",
                      "solution engineer", "forward deployed", "zapier", "process engineer", "*prozess*"],
    "title_exclude": ["sps", "plc", "automatisierungstechni*", "elektro*", "mechatron*", "robot*", "test automation",
                      "qa automation", "automation technician", "werkstudent*", "working student", "intern", "internship",
                      "praktik*", "ausbildung", "trainee", "account executive", "sales", "recruiter",
                      "marketing automation manager", "building automation", "gebäude*"],
    "always_include": ["n8n"],
    "description_keywords": ["n8n", "zapier", "make.com", "workflow automation", "llm", "llms", "openai",
                             "prompt engineering", "low-code", "low code", "no-code", "no code", "ai agent",
                             "ai agents", "large language", "generative ai", "api integration", "anthropic", "claude"],
    "levels": ["junior", "mid", "senior", "lead", "manager", "unknown"],
    "posting_languages": ["en"],
    "max_age_days": _env_int("MAX_AGE_DAYS", 30),
    "categories": DEFAULT_CATEGORIES,

    # ---------------------------------------------------------------- screening and writing
    "auto_screen": True,
    "screen_per_run": _env_int("MAX_SCORE_PER_RUN", 15),
    "screen_per_day": _env_int("MAX_SCORE_PER_DAY", 80),
    "screen_order": "keyword",            # keyword | newest
    "min_fit": _env_int("MIN_FIT", 65),   # shortlist threshold, and the bar for "good match"
    "auto_skip_below": 0,                 # 0 = off; otherwise fit below this is marked skipped
    "auto_generate": False,               # write CV + letter automatically for strong matches
    "auto_generate_min_fit": 80,
    "generate_per_day": _env_int("MAX_GENERATE_PER_DAY", 10),
    "qc_min": _env_int("QC_MIN", 85),
    "banned_terms": _env_list("BANNED_TERMS", ""),
    "letter_min_words": 180,
    "letter_max_words": 230,

    # ---------------------------------------------------------------- what the screener knows about you
    "candidate_location": os.environ.get("CANDIDATE_LOCATION", "Based in Berlin, Germany."),
    "candidate_mobility": os.environ.get("CANDIDATE_MOBILITY", "Open to relocating to Germany or the Netherlands, or to fully remote roles."),
    "candidate_languages": os.environ.get("CANDIDATE_LANGUAGES", "English (professional working). No German, no Dutch."),
    "hard_rules": [
        "Kubernetes, or a degree, clearance or licence the candidate lacks, as a HARD requirement: blocking, fit <= 40.",
        "Industrial automation (PLC/SPS, robotics, test automation/QA) is a different job: fit <= 20.",
        "Senior roles needing 5+ years in a stack the candidate has not used: fit <= 45.",
    ],

    # ---------------------------------------------------------------- AI model
    "llm_provider": os.environ.get("LLM_PROVIDER", "openai"),          # openai | anthropic | compatible
    "llm_model": os.environ.get("OPENAI_MODEL", "gpt-4o"),
    "screen_model": os.environ.get("SCREEN_MODEL", ""),                # empty = llm_model
    "writer_model": os.environ.get("WRITER_MODEL", ""),
    "qc_model": os.environ.get("QC_MODEL", ""),
    "llm_base_url": os.environ.get("LLM_BASE_URL", ""),                # for "compatible": OpenRouter, Groq, Ollama, Gemini
    "llm_daily_call_cap": _env_int("LLM_DAILY_CALL_CAP", 400),

    # ---------------------------------------------------------------- schedule and alerts
    "schedule_enabled": os.environ.get("SCHEDULE_ENABLED", "1") == "1",
    "schedule_minutes": _env_int("SCHEDULE_MINUTES", 30),
    "telegram_chat_id": os.environ.get("TELEGRAM_CHAT_ID", ""),
    "notify_min_fit": 75,
    "panel_url": os.environ.get("PANEL_URL", ""),

    # ---------------------------------------------------------------- people
    "contact_titles": _env_list("CONTACT_TITLES", "CTO,Head of Engineering,VP Engineering,Engineering Manager,"
                                                  "Head of Automation,Head of AI,Founder,Co-Founder,Head of Operations,"
                                                  "Talent Acquisition,Recruiter,Head of People"),
    "contacts_per_job": _env_int("CONTACTS_PER_JOB", 3),
    "apollo_auto": os.environ.get("APOLLO_AUTO", "0") == "1",
}

KEYS = {
    "OPENAI_API_KEY": "OpenAI", "ANTHROPIC_API_KEY": "Anthropic", "LLM_API_KEY": "Compatible endpoint",
    "ADZUNA_APP_ID": "Adzuna", "JOOBLE_API_KEY": "Jooble", "CAREERJET_AFFID": "Careerjet", "REED_API_KEY": "Reed",
    "APOLLO_API_KEY": "Apollo", "TELEGRAM_BOT_TOKEN": "Telegram", "IMAP_HOST": "Email alerts (IMAP)",
}

_cache = {"t": 0.0, "v": None}


def all():
    if _cache["v"] is not None and time.time() - _cache["t"] < 5:
        return _cache["v"]
    merged = copy.deepcopy(DEFAULTS)
    try:
        for r in db.q("SELECT key, value FROM settings"):
            if r["key"] in DEFAULTS:
                merged[r["key"]] = r["value"]
    except Exception:
        pass
    _cache.update(t=time.time(), v=merged)
    return merged


def get(key):
    return all().get(key, DEFAULTS.get(key))


def _coerce(key, value):
    d = DEFAULTS[key]
    if isinstance(d, bool):
        return bool(value)
    if isinstance(d, int):
        return int(value)
    if isinstance(d, list):
        if isinstance(value, str):
            value = [s.strip() for s in value.replace("\n", ",").split(",")]
        return [str(s).strip() for s in value if str(s).strip()]
    if isinstance(d, dict):
        if not isinstance(value, dict):
            raise ValueError(f"{key} must be an object")
        return {str(k).strip(): [str(x).strip().lower() for x in (v or []) if str(x).strip()]
                for k, v in value.items() if str(k).strip()}
    return "" if value is None else str(value).strip()


def save(changes):
    bad = [k for k in changes if k not in DEFAULTS]
    if bad:
        raise ValueError("unknown setting: " + ", ".join(bad))
    for k, v in changes.items():
        try:
            v = _coerce(k, v)
        except (TypeError, ValueError) as e:
            raise ValueError(f"{k}: {e}")
        if k == "countries":
            v = [c.upper() for c in v]
        if k in ("screen_per_run", "screen_per_day", "schedule_minutes", "llm_daily_call_cap") and v < 0:
            raise ValueError(f"{k} cannot be negative")
        if k == "schedule_minutes" and v < 5:
            raise ValueError("schedule_minutes must be at least 5")
        db.q("""INSERT INTO settings (key, value, updated_at) VALUES (%s, %s, now())
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()""", (k, Jsonb(v)))
    _cache["v"] = None
    return all()


def reset(key):
    db.q("DELETE FROM settings WHERE key = %s", (key,))
    _cache["v"] = None


def keys_status():
    return {label: bool(os.environ.get(k)) for k, label in KEYS.items()}


def internal(key, default=None):
    """Bookkeeping values (not shown as settings)."""
    r = db.q1("SELECT value FROM settings WHERE key = %s", ("_" + key,))
    return r["value"] if r else default


def set_internal(key, value):
    db.q("""INSERT INTO settings (key, value, updated_at) VALUES (%s, %s, now())
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()""", ("_" + key, Jsonb(value)))
