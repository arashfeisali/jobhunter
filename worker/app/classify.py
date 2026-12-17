"""Cheap, rule-based tagging done at collection time: keyword rules, seniority level, category, posting language,
and a keyword score that decides which postings get screened first. No LLM calls here."""
import re
from functools import lru_cache

LEVELS = ["intern", "junior", "mid", "senior", "lead", "manager", "unknown"]
LEVEL_LABELS = {"intern": "Intern / student", "junior": "Junior / entry", "mid": "Mid-level", "senior": "Senior",
                "lead": "Lead / staff / principal", "manager": "Head / manager / director", "unknown": "Not stated"}


@lru_cache(maxsize=512)
def _kw_rx(kw):
    kw = kw.strip().lower()
    left = not kw.startswith("*")
    right = not kw.endswith("*")
    # words joined by spaces may also be written with - _ or /; a hyphen may also be a space or nothing
    words = [w for w in kw.strip("*").split() if w]
    core = r"[\s\-_/]+".join(r"[\s\-]?".join(re.escape(part) for part in w.split("-")) for w in words)
    return re.compile((r"(?<![\w])" if left else "") + core + (r"s?(?![\w])" if right else ""), re.I)


def matches(text, keywords):
    """Keywords from the list that occur in text."""
    t = text or ""
    return [k for k in keywords or [] if k.strip("* ") and _kw_rx(k).search(t)]


def any_match(text, keywords):
    t = text or ""
    return any(k.strip("* ") and _kw_rx(k).search(t) for k in keywords or [])


# ---------------------------------------------------------------- level
_LV = [
    ("intern", r"\b(intern|internship|praktikum|praktikant\w*|werkstudent\w*|working student|stage|stagiaire|tirocinio|"
               r"student assistant|apprentice\w*|ausbildung|thesis)\b"),
    ("manager", r"\b(head of|director|vp|vice president|chief|cto|cio|cpo|leiter\w*|abteilungsleit\w*|manager)\b"),
    ("lead", r"\b(lead|principal|staff|architect|teamlead\w*|tech lead)\b"),
    ("senior", r"\b(senior|sr\.?|snr|experienced|expert|erfahren\w*)\b"),
    ("junior", r"\b(junior|jr\.?|entry[- ]level|graduate|grad|associate|trainee|einsteiger\w*|berufseinsteiger\w*|"
               r"absolvent\w*)\b"),
    ("mid", r"\b(mid[- ]?level|medior|intermediate)\b"),
]
_LV = [(n, re.compile(rx, re.I)) for n, rx in _LV]
_ROMAN = [("senior", re.compile(r"\b(III|IV)\b")), ("mid", re.compile(r"\bII\b")), ("junior", re.compile(r"\bI\b(?![\w/])"))]
_YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?(?:years|yrs|jahre)", re.I)


def level(title, description=""):
    t = title or ""
    for name, rx in _LV:
        if rx.search(t):
            return name
    for name, rx in _ROMAN:
        if rx.search(t):
            return name
    yrs = [int(y) for y in _YEARS.findall((description or "")[:6000]) if int(y) < 25]
    if yrs:
        y = min(yrs)
        return "junior" if y <= 1 else "mid" if y <= 4 else "senior"
    return "unknown"


# ---------------------------------------------------------------- category
def category(title, description, categories):
    """First category whose keywords hit the title; else the one with most hits in the description."""
    t = title or ""
    for name, kws in (categories or {}).items():
        if any_match(t, kws):
            return name
    d = (description or "")[:5000]
    best, n = "Other", 0
    for name, kws in (categories or {}).items():
        c = len(matches(d, kws))
        if c > n:
            best, n = name, c
    return best if n >= 2 else "Other"


# ---------------------------------------------------------------- posting language
_STOP = {
    "en": "the and with for you our are will your have this that from team work we experience role about",
    "de": "und der die das mit für wir oder bei auch deine unser unsere eine einen sowie ihr bist suchen kenntnisse "
          "erfahrung aufgaben dein sind wird",
    "nl": "het een van en de voor met je wij ons onze bent jouw zijn naar ervaring werk functie wat",
    "fr": "le la les des et pour avec vous nous notre votre une est dans sur expérience poste vos",
    "it": "il la le gli e per con di che una sono nostro nostra esperienza lavoro ruolo della delle nel",
    "es": "el la los las y para con una que del nuestro nuestra experiencia trabajo puesto por somos",
    "pt": "o a os as e para com uma que do da nosso nossa experiência trabalho vaga são",
    "pl": "i w na z do dla jest się oraz nasz nasza doświadczenie pracy zespół",
}
_STOPSETS = {k: set(v.split()) for k, v in _STOP.items()}
LANG_NAMES = {"en": "English", "de": "German", "nl": "Dutch", "fr": "French", "it": "Italian", "es": "Spanish",
              "pt": "Portuguese", "pl": "Polish"}


def language(text):
    words = re.findall(r"[a-zà-ÿąćęłńóśźż]+", (text or "")[:4000].lower())
    if len(words) < 25:
        return ""
    scores = {k: sum(1 for w in words if w in s) for k, s in _STOPSETS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] >= 3 else ""


def english_ok(text):
    """The posting says English is the working language (even if written in another language)."""
    return bool(re.search(r"(?i)\b(english[- ]speaking|working language is english|english is our|in english|"
                          r"fluent english|english \(c1|english c1|englisch|anglais|inglese|inglés)\b", text or ""))


# ---------------------------------------------------------------- relevance
def relevant(title, description, cfg):
    """(keep, reason). Mirrors the screener's first cut so it never spends LLM calls on obvious misses."""
    t, d = title or "", description or ""
    if any_match(t, cfg.get("title_exclude")):
        return False, "title matches an exclude word"
    if any_match(t + " " + d[:6000], cfg.get("always_include")):
        return True, ""
    inc = cfg.get("title_include") or []
    if inc and not any_match(t, inc):
        return False, "title has none of your include words"
    dk = cfg.get("description_keywords") or []
    if dk and len(d) >= 400 and not any_match(t + " " + d, dk):
        return False, "description has none of your keywords"
    return True, ""


def prefilter_score(title, description, cfg):
    """0-100 keyword score used to order the screening queue."""
    t, d = title or "", (description or "")[:8000]
    s = 0
    s += 25 * min(2, len(matches(t, cfg.get("title_include"))))
    s += 20 * min(1, len(matches(t + " " + d, cfg.get("always_include"))))
    s += 6 * min(5, len(matches(d, cfg.get("description_keywords"))))
    s += 4 * min(3, len(matches(t + " " + d, cfg.get("queries"))))
    return min(100, s)
