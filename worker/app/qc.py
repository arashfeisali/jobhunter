"""QC = deterministic anti-fabrication checks + an LLM reviewer. Both must pass."""
import os, re
from . import llm, settings

BANNED_PHRASES = ["passionate about", "i am writing to apply", "great fit", "thrilled", "excited to", "i believe i would"]
STOP = {"and", "the", "for", "with", "of", "in", "to", "a", "an", "based", "driven", "amp", "or", "on", "via", "using"}


def _norm(s):
    s = re.sub(r"\s*[-–—−]\s*", "-", (s or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def _words(s):
    return set(re.findall(r"[a-zà-ÿ0-9+#]+", (s or "").lower()))


def _nums(s):
    return set(re.findall(r"\d+(?:[.,]\d+)?", s or ""))


def _flat(x):
    if isinstance(x, str):
        return [x]
    if isinstance(x, dict):
        return [s for v in x.values() for s in _flat(v)]
    if isinstance(x, list):
        return [s for v in x for s in _flat(v)]
    return []


def deterministic(prof, job, out):
    hard = []
    master = prof["cv_text"] + "\n" + (prof["extra_facts"] or "")
    m_norm, m_words, m_nums = _norm(master), _words(master), _nums(master)
    cv = out.get("cv") or {}
    letter = out.get("cover_letter") or ""
    cv_text = "\n".join(_flat(cv))
    if not cv.get("experience") or not letter.strip():
        return ["output is missing the CV experience section or the cover letter"]

    for n in sorted(_nums(cv_text) - m_nums):
        hard.append(f"CV contains the number '{n}' which is not in the master CV")
    for n in sorted(_nums(letter) - m_nums - _nums(job["title"] + " " + job["description"])):
        hard.append(f"cover letter contains the number '{n}' which is not in the master CV")

    for g in cv.get("skills") or []:
        for item in g.get("items") or []:
            ws = [w for w in _words(item) if w not in STOP and len(w) > 1]
            miss = [w for w in ws if not (w in m_words or w.rstrip("s") in m_words or w + "s" in m_words)]
            if miss and _norm(item) not in m_norm:
                hard.append(f"skill '{item}' is not in the master CV or extra facts")

    for e in cv.get("experience") or []:
        for field in ("company", "title", "dates"):
            v = e.get(field) or ""
            if v and _norm(v) not in m_norm:
                hard.append(f"experience {field} '{v}' does not match the master CV verbatim")

    low = (cv_text + "\n" + letter).lower()
    for p in BANNED_PHRASES:
        if p in low:
            hard.append(f"banned phrase used: '{p}'")
    for t in [x.strip().lower() for x in settings.get("banned_terms") or [] if x.strip()]:
        if t in low:
            hard.append(f"banned term used: '{t}'")
    wc = len(letter.split())
    limit = int(settings.get("letter_max_words") or 230)
    if wc > limit + 30:
        hard.append(f"cover letter is {wc} words; the limit is {limit}")
    core = re.sub(r"(?i)\b(gmbh|ag|se|ug|kg|b\.?v\.?|n\.?v\.?|inc\.?|ltd\.?|llc|co\.?|group|holding)\b|[&,.()]", " ", job["company"] or "").split()
    if core and len(core[0]) > 2 and core[0].lower() not in letter.lower():
        hard.append(f"cover letter never names the company '{job['company']}'")
    return hard


def run(prof, job, out):
    hard = deterministic(prof, job, out)
    rev = {}
    if not hard:                      # do not spend a reviewer call on a draft that already failed
        rev = llm.review(prof, job, out)
    score = int(rev.get("score") or 0)
    passed = (not hard and bool(rev.get("pass")) and not rev.get("fabricated")
              and score >= int(settings.get("qc_min") or 85))
    feedback = hard + [f"fabricated: {x}" for x in rev.get("fabricated") or []] + list(rev.get("issues") or []) + \
        [f"add keyword if true: {k}" for k in rev.get("missing_keywords") or []]
    return {"passed": passed, "score": score, "hard_failures": hard, "reviewer": rev, "feedback": feedback}
