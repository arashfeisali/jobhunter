"""Job sources ("engines"). Each fetcher returns raw dicts; normalize() decides what is kept and tags it.
Only public APIs, feeds, company career systems, pages you add, and your own email. LinkedIn, Indeed, StepStone,
XING and Glassdoor are never fetched: their terms forbid it."""
import os, re, html, hashlib, base64, json, datetime as dt, email, imaplib
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
import httpx
from . import countries as C, classify, web

UA = {"User-Agent": "jobhunter/2.0 (personal job search)"}
strip_html = web.strip_html


class Skip(Exception):
    """Source cannot run (missing key, no matching country, bad config)."""


class Ctx:
    def __init__(self, cfg, test=False, extract=None):
        self.cfg = cfg
        self.test = test
        self.countries = [c.upper() for c in cfg.get("countries") or []]
        self.max_age = int(cfg.get("max_age_days") or 30)
        self.extract = extract          # callable(task_text) -> list[dict]; LLM link/email extraction, optional

    def queries(self, limit=None):
        qs = list(self.cfg.get("queries") or [])
        if self.test:
            qs = qs[:2]
        return qs[:limit] if limit else qs

    def pages(self, n):
        return 1 if self.test else int(n)

    def relevant_title(self, title):
        return classify.relevant(title, "", self.cfg)[0]


def get(url, params=None, headers=None, timeout=30):
    r = httpx.get(url, params=params, headers={**UA, **(headers or {})}, timeout=timeout, follow_redirects=True)
    r.raise_for_status()
    return r


def post(url, body=None, headers=None, timeout=30):
    r = httpx.post(url, json=body, headers={**UA, **(headers or {})}, timeout=timeout, follow_redirects=True)
    r.raise_for_status()
    return r


def ts(v):
    if v in (None, ""):
        return None
    try:
        if isinstance(v, dt.datetime):
            return v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)
        if isinstance(v, (int, float)) or str(v).isdigit():
            n = float(v)
            return dt.datetime.fromtimestamp(n / 1000 if n > 1e11 else n, dt.timezone.utc)
        s = str(v).strip()
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)          # dd/mm/yyyy (Reed)
        if m:
            return dt.datetime(int(m[3]), int(m[2]), int(m[1]), tzinfo=dt.timezone.utc)
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            d = parsedate_to_datetime(s)
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except Exception:
        return None


def ts_relative(s):
    """'Posted Today', 'Posted 3 Days Ago', '30+ days ago', '2 weeks ago'."""
    s = (s or "").lower()
    now = dt.datetime.now(dt.timezone.utc)
    if "today" in s or "just" in s or "hour" in s:
        return now
    if "yesterday" in s:
        return now - dt.timedelta(days=1)
    m = re.search(r"(\d+)\+?\s*(day|week|month)", s)
    if m:
        n = int(m[1]) * {"day": 1, "week": 7, "month": 30}[m[2]]
        return now - dt.timedelta(days=n)
    return ts(s)


def _token(cfg):
    t = (cfg.get("token") or "").strip().strip("/")
    if not t:
        raise Skip("the company token is missing")
    return t


def _company(cfg, name):
    return (cfg.get("company") or "").strip() or name


def _xml(content):
    """Parse XML and drop namespaces so feeds from any system read the same way."""
    root = ET.fromstring(content)
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


# ================================================================ national boards and aggregators
def f_arbeitsagentur(cfg, ctx, name):
    base = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4"
    h = {"X-API-Key": "jobboerse-jobsuche"}
    out, seen = [], set()
    for q in ctx.queries():
        d = get(f"{base}/jobs", {"was": q, "page": 1, "size": 50, "angebotsart": 1,
                                 "veroeffentlichtseit": min(ctx.max_age, int(cfg.get("days", 7)))}, h).json()
        for j in d.get("stellenangebote") or []:
            ref = j.get("refnr")
            if not ref or ref in seen:
                continue
            seen.add(ref)
            title = j.get("titel") or j.get("beruf") or ""
            desc = ""
            if ctx.relevant_title(title):
                try:
                    enc = base64.b64encode(ref.encode()).decode()
                    desc = get(f"{base}/jobdetails/{enc}", headers=h).json().get("stellenbeschreibung") or ""
                except Exception:
                    desc = ""
            out.append(dict(ext_id=ref, title=title, company=j.get("arbeitgeber"),
                            location=(j.get("arbeitsort") or {}).get("ort") or "Deutschland",
                            url=f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{ref}",
                            description=strip_html(desc), posted_at=ts(j.get("aktuelleVeroeffentlichungsdatum")),
                            remote=False, country="DE"))
    return out


def f_arbeitnow(cfg, ctx, name):
    out = []
    for page in range(1, ctx.pages(cfg.get("pages", 3)) + 1):
        for j in get("https://www.arbeitnow.com/api/job-board-api", {"page": page}).json().get("data", []):
            out.append(dict(ext_id=j.get("slug"), title=j.get("title"), company=j.get("company_name"),
                            location=j.get("location") or "", url=j.get("url"),
                            description=strip_html(j.get("description")), posted_at=ts(j.get("created_at")),
                            remote=bool(j.get("remote")), default_country="DE"))
    return out


def f_adzuna(cfg, ctx, name):
    aid, key = os.environ.get("ADZUNA_APP_ID"), os.environ.get("ADZUNA_APP_KEY")
    if not (aid and key):
        raise Skip("ADZUNA_APP_ID / ADZUNA_APP_KEY not set in .env")
    wanted = [cfg["country"].upper()] if cfg.get("country") else ctx.countries
    ccs = [c for c in wanted if c in C.ADZUNA]
    if not ccs:
        raise Skip("none of your countries is covered by Adzuna")
    out = []
    for cc in ccs:
        for q in ctx.queries():
            d = get(f"https://api.adzuna.com/v1/api/jobs/{cc.lower()}/search/1",
                    {"app_id": aid, "app_key": key, "what": q, "results_per_page": 50,
                     "max_days_old": min(ctx.max_age, int(cfg.get("days", 14))), "sort_by": "date"},
                    {"Accept": "application/json"}).json()
            for j in d.get("results", []):
                sal = ""
                if j.get("salary_min"):
                    sal = f"{int(j['salary_min'])}-{int(j.get('salary_max') or j['salary_min'])} (estimate)" \
                        if j.get("salary_is_predicted") == "1" else f"{int(j['salary_min'])}-{int(j.get('salary_max') or j['salary_min'])}"
                out.append(dict(ext_id=str(j.get("id")), title=strip_html(j.get("title")),
                                company=(j.get("company") or {}).get("display_name"),
                                location=(j.get("location") or {}).get("display_name") or C.NAMES.get(cc, cc),
                                url=j.get("redirect_url"), description=strip_html(j.get("description")),
                                posted_at=ts(j.get("created")), remote=False, country=cc, salary=sal))
    return out


def f_jooble(cfg, ctx, name):
    key = os.environ.get("JOOBLE_API_KEY")
    if not key:
        raise Skip("JOOBLE_API_KEY not set in .env (free key: jooble.org/api/about)")
    out = []
    for cc in ctx.countries:
        for q in ctx.queries(int(cfg.get("max_queries", 6))):
            d = post(f"https://jooble.org/api/{key}", {"keywords": q, "location": C.NAMES.get(cc, cc), "page": "1"}).json()
            for j in d.get("jobs") or []:
                out.append(dict(ext_id=str(j.get("id")), title=strip_html(j.get("title")), company=j.get("company"),
                                location=j.get("location") or C.NAMES.get(cc, cc), url=j.get("link"),
                                description=strip_html(j.get("snippet")), posted_at=ts(j.get("updated")),
                                default_country=cc, salary=j.get("salary") or ""))
    return out


def f_careerjet(cfg, ctx, name):
    aff = os.environ.get("CAREERJET_AFFID")
    if not aff:
        raise Skip("CAREERJET_AFFID not set in .env (free partner id: careerjet.com/partners)")
    ccs = [c for c in ctx.countries if c in C.CAREERJET_LOCALE]
    if not ccs:
        raise Skip("none of your countries is covered by Careerjet")
    out = []
    for cc in ccs:
        for q in ctx.queries(int(cfg.get("max_queries", 6))):
            d = get("http://public.api.careerjet.net/search",
                    {"locale_code": C.CAREERJET_LOCALE[cc], "keywords": q, "affid": aff, "pagesize": 50, "sort": "date",
                     "user_ip": cfg.get("user_ip") or "127.0.0.1", "user_agent": UA["User-Agent"],
                     "url": "https://localhost/jobhunter"}).json()
            for j in d.get("jobs") or []:
                out.append(dict(ext_id=j.get("url"), title=strip_html(j.get("title")), company=j.get("company"),
                                location=j.get("locations") or C.NAMES.get(cc, cc), url=j.get("url"),
                                description=strip_html(j.get("description")), posted_at=ts(j.get("date")),
                                default_country=cc, salary=j.get("salary") or ""))
    return out


def f_reed(cfg, ctx, name):
    key = os.environ.get("REED_API_KEY")
    if not key:
        raise Skip("REED_API_KEY not set in .env (free key: reed.co.uk/developers)")
    if "GB" not in ctx.countries:
        raise Skip("Reed covers the United Kingdom only; select it to use this source")
    out = []
    for q in ctx.queries():
        r = httpx.get("https://www.reed.co.uk/api/1.0/search", params={"keywords": q, "resultsToTake": 100},
                      auth=(key, ""), headers=UA, timeout=30)
        r.raise_for_status()
        for j in r.json().get("results") or []:
            desc = j.get("jobDescription") or ""
            if ctx.relevant_title(j.get("jobTitle")):
                try:
                    dr = httpx.get(f"https://www.reed.co.uk/api/1.0/jobs/{j['jobId']}", auth=(key, ""), headers=UA, timeout=30)
                    desc = dr.json().get("jobDescription") or desc
                except Exception:
                    pass
            sal = f"{j['minimumSalary']:.0f}-{j.get('maximumSalary') or j['minimumSalary']:.0f} {j.get('currency') or 'GBP'}" \
                if j.get("minimumSalary") else ""
            out.append(dict(ext_id=str(j.get("jobId")), title=j.get("jobTitle"), company=j.get("employerName"),
                            location=(j.get("locationName") or "") + ", United Kingdom", url=j.get("jobUrl"),
                            description=strip_html(desc), posted_at=ts(j.get("date")), country="GB", salary=sal))
    return out


def f_themuse(cfg, ctx, name):
    cats = cfg.get("categories") or ["Software Engineering", "Data and Analytics", "IT", "Project Management"]
    locs = list(cfg.get("locations") or [])
    if not locs:
        locs = ["Flexible / Remote"]
        for cc in ctx.countries:
            cities = [c.strip() for c in C.C.get(cc, ("", 0, "", ""))[3].split(",") if c.strip()][:2]
            locs += [f"{c.title()}, {C.NAMES[cc]}" for c in cities]
    out = []
    for page in range(ctx.pages(cfg.get("pages", 3))):
        params = [("page", page)] + [("category", c) for c in cats] + [("location", l) for l in locs]
        d = get("https://www.themuse.com/api/public/jobs", params).json()
        for j in d.get("results") or []:
            loc = "; ".join(l.get("name", "") for l in j.get("locations") or [])
            out.append(dict(ext_id=str(j.get("id")), title=j.get("name"), company=(j.get("company") or {}).get("name"),
                            location=loc, url=(j.get("refs") or {}).get("landing_page"),
                            description=strip_html(j.get("contents")), posted_at=ts(j.get("publication_date")),
                            remote="remote" in loc.lower()))
        if page + 1 >= int(d.get("page_count") or 0):
            break
    return out


# ================================================================ remote boards
def f_remotive(cfg, ctx, name):
    out = []
    for q in ctx.queries():
        for j in get("https://remotive.com/api/remote-jobs", {"search": q}).json().get("jobs", []):
            out.append(dict(ext_id=str(j.get("id")), title=j.get("title"), company=j.get("company_name"),
                            location=j.get("candidate_required_location") or "Remote", url=j.get("url"),
                            description=strip_html(j.get("description")), posted_at=ts(j.get("publication_date")),
                            remote=True, salary=j.get("salary") or ""))
    return out


def f_remoteok(cfg, ctx, name):
    out = []
    for j in get("https://remoteok.com/api").json():
        if not isinstance(j, dict) or not j.get("position"):
            continue
        sal = f"{j['salary_min']}-{j.get('salary_max')} USD" if j.get("salary_min") else ""
        out.append(dict(ext_id=str(j.get("id")), title=j.get("position"), company=j.get("company"),
                        location=j.get("location") or "Remote", url=j.get("url") or j.get("apply_url"),
                        description=strip_html(j.get("description")), posted_at=ts(j.get("date")), remote=True, salary=sal))
    return out


def f_jobicy(cfg, ctx, name):
    out = []
    for q in ctx.queries():
        try:
            jobs = get("https://jobicy.com/api/v2/remote-jobs", {"count": 50, "tag": q}).json().get("jobs", [])
        except httpx.HTTPStatusError:
            continue
        for j in jobs or []:
            out.append(dict(ext_id=str(j.get("id")), title=html.unescape(j.get("jobTitle") or ""),
                            company=html.unescape(j.get("companyName") or ""), location=j.get("jobGeo") or "Remote",
                            url=j.get("url"), description=strip_html(j.get("jobDescription")),
                            posted_at=ts(j.get("pubDate")), remote=True))
    return out


def f_himalayas(cfg, ctx, name):
    out = []
    for p in range(ctx.pages(cfg.get("pages", 5))):
        for j in get("https://himalayas.app/jobs/api", {"limit": 20, "offset": p * 20}).json().get("jobs", []):
            loc = j.get("locationRestrictions") or []
            out.append(dict(ext_id=j.get("guid"), title=j.get("title"), company=j.get("companyName"),
                            location=", ".join(loc) if loc else "Worldwide",
                            url=j.get("applicationLink") or j.get("guid"),
                            description=strip_html(j.get("description")), posted_at=ts(j.get("pubDate")), remote=True))
    return out


def f_workingnomads(cfg, ctx, name):
    out = []
    for j in get("https://www.workingnomads.com/api/exposed_jobs/").json() or []:
        out.append(dict(ext_id=j.get("url"), title=j.get("title"), company=j.get("company_name"),
                        location=j.get("location") or "Remote", url=j.get("url"),
                        description=strip_html(j.get("description")), posted_at=ts(j.get("pub_date")), remote=True))
    return out


WWR_FEEDS = ["remote-programming-jobs", "remote-back-end-programming-jobs", "remote-full-stack-programming-jobs",
             "remote-devops-sysadmin-jobs", "remote-product-jobs"]


def f_weworkremotely(cfg, ctx, name):
    out = []
    for slug in (cfg.get("feeds") or WWR_FEEDS)[: 1 if ctx.test else None]:
        root = _xml(get(f"https://weworkremotely.com/categories/{slug}.rss").content)
        for it in root.iter("item"):
            g = lambda k: (it.findtext(k) or "").strip()
            comp, _, role = g("title").partition(": ")
            out.append(dict(ext_id=g("guid") or g("link"), title=role or comp, company=comp if role else "",
                            location="Remote, " + (g("region") or "Anywhere"), url=g("link"),
                            description=strip_html(g("description")), posted_at=ts(g("pubDate")), remote=True))
    return out


def f_hn_hiring(cfg, ctx, name):
    """Latest 'Ask HN: Who is hiring?' thread: one comment per company."""
    hits = get("https://hn.algolia.com/api/v1/search_by_date",
               {"tags": "story,author_whoishiring", "hitsPerPage": 10}).json().get("hits") or []
    story = next((h for h in hits if (h.get("title") or "").lower().startswith("ask hn: who is hiring")), None)
    if not story:
        raise Skip("no current 'Who is hiring?' thread found")
    item = get(f"https://hn.algolia.com/api/v1/items/{story['objectID']}", timeout=60).json()
    out = []
    for c in item.get("children") or []:
        text = c.get("text") or ""
        if not text:
            continue
        body = strip_html(text)
        first = body.split("\n", 1)[0]
        parts = [p.strip() for p in first.split("|") if p.strip()]
        if len(parts) < 2:
            continue
        title = next((p for p in parts[1:] if ctx.relevant_title(p)), parts[1])
        remote = bool(re.search(r"(?i)\bremote\b", first))
        loc = " | ".join(p for p in parts[1:] if p != title)
        out.append(dict(ext_id=str(c.get("id")), title=title[:200], company=parts[0][:120], location=loc[:300],
                        url=f"https://news.ycombinator.com/item?id={c.get('id')}", description=body,
                        posted_at=ts(c.get("created_at")), remote=remote))
    return out


# ================================================================ company career systems
def f_greenhouse(cfg, ctx, name):
    t = _token(cfg)
    out = []
    for j in get(f"https://boards-api.greenhouse.io/v1/boards/{t}/jobs", {"content": "true"}).json().get("jobs", []):
        out.append(dict(ext_id=str(j.get("id")), title=j.get("title"), company=_company(cfg, name),
                        location=(j.get("location") or {}).get("name") or "", url=j.get("absolute_url"),
                        description=strip_html(html.unescape(j.get("content") or "")),
                        posted_at=ts(j.get("first_published") or j.get("updated_at")), country=cfg.get("country")))
    return out


def f_lever(cfg, ctx, name):
    t = _token(cfg)
    base = "https://api.eu.lever.co" if cfg.get("eu") else "https://api.lever.co"
    out = []
    for j in get(f"{base}/v0/postings/{t}", {"mode": "json"}).json():
        cat = j.get("categories") or {}
        lists = "\n".join(f"{l.get('text','')}\n{strip_html(l.get('content'))}" for l in j.get("lists") or [])
        out.append(dict(ext_id=j.get("id"), title=j.get("text"), company=_company(cfg, name),
                        location=cat.get("location") or "", url=j.get("hostedUrl"),
                        description=((j.get("descriptionPlain") or "") + "\n" + lists).strip(),
                        posted_at=ts(j.get("createdAt")), remote=(j.get("workplaceType") == "remote"),
                        country=cfg.get("country")))
    return out


def f_ashby(cfg, ctx, name):
    t = _token(cfg)
    out = []
    for j in get(f"https://api.ashbyhq.com/posting-api/job-board/{t}", {"includeCompensation": "true"}).json().get("jobs", []):
        locs = [j.get("location") or ""] + [x.get("location", "") for x in j.get("secondaryLocations") or []]
        comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
        out.append(dict(ext_id=j.get("id"), title=j.get("title"), company=_company(cfg, name),
                        location="; ".join(l for l in locs if l), url=j.get("jobUrl"),
                        description=j.get("descriptionPlain") or strip_html(j.get("descriptionHtml")),
                        posted_at=ts(j.get("publishedAt")), remote=bool(j.get("isRemote")), salary=comp,
                        country=cfg.get("country")))
    return out


def f_recruitee(cfg, ctx, name):
    t = _token(cfg)
    out = []
    for j in get(f"https://{t}.recruitee.com/api/offers/").json().get("offers", []):
        out.append(dict(ext_id=str(j.get("id")), title=j.get("title"), company=_company(cfg, name),
                        location=", ".join(x for x in [j.get("location"), j.get("country")] if x), url=j.get("careers_url"),
                        description=strip_html((j.get("description") or "") + "\n" + (j.get("requirements") or "")),
                        posted_at=ts(j.get("published_at")), remote=bool(j.get("remote")), country=cfg.get("country")))
    return out


def f_smartrecruiters(cfg, ctx, name):
    t = _token(cfg)
    out = []
    for j in get(f"https://api.smartrecruiters.com/v1/companies/{t}/postings", {"limit": 100}).json().get("content", []):
        loc = j.get("location") or {}
        desc = ""
        if ctx.relevant_title(j.get("name") or ""):
            try:
                sec = get(f"https://api.smartrecruiters.com/v1/companies/{t}/postings/{j['id']}").json() \
                    .get("jobAd", {}).get("sections", {})
                desc = "\n".join(strip_html(v.get("text")) for v in sec.values() if isinstance(v, dict))
            except Exception:
                pass
        out.append(dict(ext_id=str(j.get("id")), title=j.get("name"), company=_company(cfg, name),
                        location=", ".join(x for x in [loc.get("city"), loc.get("country")] if x),
                        url=f"https://jobs.smartrecruiters.com/{t}/{j.get('id')}", description=desc,
                        posted_at=ts(j.get("releasedDate")), remote=bool(loc.get("remote")),
                        country=(loc.get("country") or "").upper() or cfg.get("country")))
    return out


def f_personio(cfg, ctx, name):
    t = _token(cfg)
    out = []
    for dom in ("de", "com"):
        try:
            root = _xml(get(f"https://{t}.jobs.personio.{dom}/xml", {"language": "en"}).content)
            break
        except Exception:
            root = None
    if root is None:
        raise Skip(f"no Personio feed found for '{t}'")
    for p in root.iter("position"):
        g = lambda k: (p.findtext(k) or "").strip()
        desc = "\n".join(f"{(d.findtext('name') or '')}\n{strip_html(d.findtext('value'))}" for d in p.iter("jobDescription"))
        out.append(dict(ext_id=g("id"), title=g("name"), company=_company(cfg, name), location=g("office"),
                        url=f"https://{t}.jobs.personio.{dom}/job/{g('id')}", description=desc,
                        posted_at=ts(g("createdAt")), country=cfg.get("country") or None, default_country="DE"))
    return out


def f_workable(cfg, ctx, name):
    t = _token(cfg)
    d = get(f"https://apply.workable.com/api/v1/widget/accounts/{t}", {"details": "true"}).json()
    out = []
    for j in d.get("jobs") or []:
        locs = j.get("locations") or [{"city": j.get("city"), "country": j.get("country")}]
        loc = "; ".join(", ".join(x for x in [l.get("city"), l.get("region"), l.get("country")] if x) for l in locs if l)
        out.append(dict(ext_id=j.get("shortcode"), title=j.get("title"), company=_company(cfg, d.get("name") or name),
                        location=loc, url=j.get("url") or j.get("shortlink"),
                        description=strip_html(j.get("description")),
                        posted_at=ts(j.get("published_on") or j.get("created_at")),
                        remote=bool(j.get("telecommuting")), country=cfg.get("country")))
    return out


def f_bamboohr(cfg, ctx, name):
    t = _token(cfg)
    out = []
    for j in get(f"https://{t}.bamboohr.com/careers/list").json().get("result") or []:
        a = j.get("atsLocation") or j.get("location") or {}
        loc = ", ".join(x for x in [a.get("city"), a.get("state"), a.get("country")] if x)
        desc, posted = "", None
        if ctx.relevant_title(j.get("jobOpeningName")):
            try:
                o = get(f"https://{t}.bamboohr.com/careers/{j['id']}/detail").json().get("result", {}).get("jobOpening", {})
                desc, posted = strip_html(o.get("description")), ts(o.get("datePosted"))
            except Exception:
                pass
        out.append(dict(ext_id=str(j.get("id")), title=j.get("jobOpeningName"), company=_company(cfg, name),
                        location=loc, url=f"https://{t}.bamboohr.com/careers/{j.get('id')}", description=desc,
                        posted_at=posted, remote=bool(j.get("isRemote")), country=cfg.get("country")))
    return out


def f_breezy(cfg, ctx, name):
    t = _token(cfg)
    out = []
    for j in get(f"https://{t}.breezy.hr/json").json() or []:
        loc = j.get("location") or {}
        country = (loc.get("country") or {}).get("name") if isinstance(loc.get("country"), dict) else loc.get("country")
        desc = strip_html(j.get("description") or "")
        if not desc and ctx.relevant_title(j.get("name")) and j.get("url"):
            try:
                page = web.fetch(j["url"]).text
                jp = web.jobpostings(page)
                desc = web.from_jobposting(jp[0])["description"] if jp else web.main_text(page)
            except Exception:
                pass
        out.append(dict(ext_id=j.get("id"), title=j.get("name"), company=_company(cfg, name),
                        location=", ".join(x for x in [loc.get("city"), country] if x) or loc.get("name") or "",
                        url=j.get("url"), description=desc, posted_at=ts(j.get("published_date")),
                        remote=bool(loc.get("is_remote")), country=cfg.get("country")))
    return out


def f_teamtailor(cfg, ctx, name):
    url = (cfg.get("url") or "").strip() or f"https://{_token(cfg)}.teamtailor.com/jobs.rss"
    return f_rss({**cfg, "url": url}, ctx, name)


def _workday_parts(url):
    m = re.match(r"https?://([\w.-]+\.myworkdayjobs\.com)/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)", url or "")
    if not m:
        raise Skip("the Workday URL should look like https://company.wd3.myworkdayjobs.com/en-US/SiteName")
    hostname, site = m[1], m[2]
    return hostname, hostname.split(".")[0], site


def f_workday(cfg, ctx, name):
    hostname, tenant, site = _workday_parts(cfg.get("url"))
    api = f"https://{hostname}/wday/cxs/{tenant}/{site}"
    out, seen = [], set()
    for q in ctx.queries() or [""]:
        for offset in range(0, 20 * ctx.pages(cfg.get("pages", 2)), 20):
            d = post(f"{api}/jobs", {"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": q}).json()
            posts = d.get("jobPostings") or []
            for j in posts:
                path = j.get("externalPath") or ""
                if not path or path in seen:
                    continue
                seen.add(path)
                desc, loc, remote = "", j.get("locationsText") or "", False
                if ctx.relevant_title(j.get("title")):
                    try:
                        info = get(f"{api}{path}").json().get("jobPostingInfo") or {}
                        desc = strip_html(info.get("jobDescription"))
                        loc = info.get("location") or loc
                        if info.get("additionalLocations"):
                            loc += "; " + "; ".join(info["additionalLocations"])
                        remote = "remote" in json.dumps(info).lower()[:4000] and "remote" in (loc + desc[:500]).lower()
                    except Exception:
                        pass
                out.append(dict(ext_id=path, title=j.get("title"), company=_company(cfg, name), location=loc,
                                url=f"https://{hostname}/{site}{path}", description=desc,
                                posted_at=ts_relative(j.get("postedOn")), remote=remote, country=cfg.get("country")))
            if len(posts) < 20:
                break
    return out


# ================================================================ anything else
def f_rss(cfg, ctx, name):
    url = (cfg.get("url") or "").strip()
    if not url:
        raise Skip("the feed URL is missing")
    if web.forbidden(url):
        raise Skip(f"{web.host(url)} does not allow automated access")
    try:
        web.check_public(url)
    except PermissionError as e:
        raise Skip(str(e))
    root = _xml(get(url).content)
    out = []
    items = list(root.iter("item")) or list(root.iter("entry"))
    for it in items:
        g = lambda *ks: next(((it.findtext(k) or "").strip() for k in ks if (it.findtext(k) or "").strip()), "")
        link = g("link")
        if not link:
            le = it.find("link")
            link = le.get("href", "") if le is not None else ""
        loc = g("location", "region", "city", "locations") or cfg.get("location") or ""
        out.append(dict(ext_id=g("guid", "id") or link, title=g("title"), company=g("company", "author") or _company(cfg, name),
                        location=loc, url=link, description=strip_html(g("description", "content", "summary", "encoded")),
                        posted_at=ts(g("pubDate", "published", "updated", "date")),
                        remote=bool(cfg.get("remote")) or "remote" in (loc + g("title")).lower(),
                        country=cfg.get("country") or None))
    return out


def _path(obj, path):
    cur = obj
    for p in [x for x in re.split(r"\.", path or "") if x]:
        if isinstance(cur, list):
            try:
                cur = cur[int(p)]
            except (ValueError, IndexError):
                return None
        elif isinstance(cur, dict):
            cur = cur.get(p)
        else:
            return None
    return cur


def f_json_api(cfg, ctx, name):
    url = (cfg.get("url") or "").strip()
    if not url:
        raise Skip("the API URL is missing")
    if web.forbidden(url):
        raise Skip(f"{web.host(url)} does not allow automated access")
    try:
        web.check_public(url.replace("{query}", "x").replace("{country}", "x").replace("{cc}", "x"))
    except PermissionError as e:
        raise Skip(str(e))
    fields = {"title": "title", "company": "company", "location": "location", "url": "url", "description": "description",
              "posted_at": "date", "id": "id", "remote": "remote", **(cfg.get("fields") or {})}
    headers = cfg.get("headers") or {}
    body_tpl = cfg.get("body") or ""
    loops = [("", "")]
    if "{query}" in url + json.dumps(body_tpl):
        loops = [(q, "") for q in ctx.queries()]
    if "{country}" in url + json.dumps(body_tpl):
        loops = [(q, cc) for q, _ in loops for cc in ctx.countries]
    out = []
    for q, cc in loops:
        fill = lambda s: s.replace("{query}", q).replace("{country}", C.NAMES.get(cc, cc)).replace("{cc}", cc.lower())
        u = fill(url)
        if (cfg.get("method") or "GET").upper() == "POST":
            body = json.loads(fill(body_tpl if isinstance(body_tpl, str) else json.dumps(body_tpl)) or "{}")
            data = post(u, body, headers).json()
        else:
            data = get(u, headers=headers).json()
        items = _path(data, cfg.get("items_path") or "") if cfg.get("items_path") else data
        if not isinstance(items, list):
            raise Skip("items_path does not point to a list in the response")
        for j in items:
            g = lambda k: _path(j, fields[k]) if fields.get(k) else None
            title = g("title")
            if not title:
                continue
            desc = g("description") or ""
            out.append(dict(ext_id=str(g("id") or g("url") or title), title=strip_html(str(title)),
                            company=str(g("company") or _company(cfg, name)), location=str(g("location") or ""),
                            url=str(g("url") or ""), description=strip_html(str(desc)), posted_at=ts(g("posted_at")),
                            remote=bool(g("remote")), country=cfg.get("country") or (cc or None)))
    return out


def f_webpage(cfg, ctx, name):
    """Any careers or listing page: structured job data first, then its links, optionally helped by the AI model."""
    url = (cfg.get("url") or "").strip()
    if not url:
        raise Skip("the page URL is missing")
    try:
        page = web.fetch(url).text
    except PermissionError as e:
        raise Skip(str(e))
    out, seen = [], set()
    for jp in web.jobpostings(page):
        it = web.from_jobposting(jp, url)
        it["company"] = it["company"] or _company(cfg, name)
        it["country"] = cfg.get("country") or it.pop("country_hint", None)
        seen.add(it["url"])
        out.append(it)
    cands = web.job_links(page, url, cfg.get("link_pattern") or "")
    if (not cands or cfg.get("use_ai")) and ctx.extract and cfg.get("use_ai", True):
        listing = "\n".join(f"{t} | {h}" for t, h in web.links(page, url)[:400])
        found = ctx.extract("links", f"PAGE: {url}\nLINKS (text | url):\n{listing}") or []
        cands = [(f.get("title") or "", f.get("url") or "") for f in found if f.get("url")] or cands
    limit = 5 if ctx.test else int(cfg.get("max_pages", 40))
    fetched = 0
    for text, href in cands:
        if fetched >= limit:
            break
        if href in seen or web.forbidden(href):
            continue
        seen.add(href)
        if text and not ctx.relevant_title(text):
            continue
        fetched += 1
        try:
            detail = web.fetch(href).text
        except Exception:
            continue
        jps = web.jobpostings(detail)
        if jps:
            it = web.from_jobposting(jps[0], href)
            it["country"] = cfg.get("country") or it.pop("country_hint", None)
        else:
            it = dict(ext_id=href, title=web.page_title(detail) or text, location=cfg.get("location") or "",
                      url=href, description=web.main_text(detail)[:15000], country=cfg.get("country"))
        it["company"] = it.get("company") or _company(cfg, name)
        it["title"] = it.get("title") or text
        out.append(it)
    return out


ALERT_SENDERS = ["jobalerts-noreply@linkedin.com", "jobs-listings@linkedin.com", "alert@indeed.com",
                 "donotreply@jobalert.indeed.com", "noreply@stepstone.de", "jobagent@stepstone.de",
                 "noreply@xing.com", "noreply@glassdoor.com"]


def f_imap(cfg, ctx, name):
    """Job alert emails in your own inbox (LinkedIn, Indeed, StepStone, XING...). Postings land without full text:
    open the link, paste the text, and the rest of the pipeline runs."""
    hostn, user, pw = os.environ.get("IMAP_HOST"), os.environ.get("IMAP_USER"), os.environ.get("IMAP_PASSWORD")
    if not (hostn and user and pw):
        raise Skip("IMAP_HOST / IMAP_USER / IMAP_PASSWORD not set in .env")
    if not ctx.extract:
        raise Skip("needs the AI model to read alert emails; set an API key")
    since = (dt.date.today() - dt.timedelta(days=int(cfg.get("days", 3)))).strftime("%d-%b-%Y")
    senders = cfg.get("senders") or ALERT_SENDERS
    out = []
    M = imaplib.IMAP4_SSL(hostn, int(os.environ.get("IMAP_PORT", "993")))
    try:
        M.login(user, pw)
        M.select(cfg.get("folder") or os.environ.get("IMAP_FOLDER", "INBOX"), readonly=True)
        for s in senders:
            typ, data = M.search(None, "SINCE", since, "FROM", f'"{s}"')
            for num in (data[0].split() if typ == "OK" and data and data[0] else [])[-(3 if ctx.test else 30):]:
                typ, msg = M.fetch(num, "(BODY.PEEK[])")
                if typ != "OK":
                    continue
                m = email.message_from_bytes(msg[0][1])
                body = ""
                for part in m.walk():
                    if part.get_content_type() in ("text/html", "text/plain"):
                        raw = part.get_payload(decode=True) or b""
                        txt = raw.decode(part.get_content_charset() or "utf-8", "replace")
                        if part.get_content_type() == "text/html":
                            txt = re.sub(r'(?is)<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', r" \2 (\1) ", txt)
                            txt = strip_html(txt)
                        body = txt if len(txt) > len(body) else body
                sent = ts(m.get("Date"))
                for f in ctx.extract("email", f"FROM: {s}\nSUBJECT: {m.get('Subject')}\n\n{body[:14000]}") or []:
                    link = (f.get("url") or "").strip()
                    lm = re.search(r"linkedin\.com/(?:comm/)?jobs/view/(\d+)", link)
                    if lm:
                        link = f"https://www.linkedin.com/jobs/view/{lm[1]}/"
                    out.append(dict(ext_id=link or f.get("title"), title=f.get("title"), company=f.get("company"),
                                    location=f.get("location") or "", url=link.split("?")[0] if "linkedin" in link else link,
                                    description="", posted_at=sent, remote="remote" in (f.get("location") or "").lower()))
    finally:
        try:
            M.logout()
        except Exception:
            pass
    return out


# ================================================================ registry (also drives the Sources page)
F = lambda key, label, ph="", help="": {"key": key, "label": label, "placeholder": ph, "help": help}
TOKEN = F("token", "Company token", "acme", "The company part of the careers URL.")
COMPANY = F("company", "Company name (optional)", "Acme GmbH")
CTRY = F("country", "Country code if the board does not say (optional)", "DE")

ENGINES = {
    "arbeitsagentur": dict(fn=f_arbeitsagentur, label="Bundesagentur für Arbeit", group="Job boards",
                           countries={"DE"}, help="Official German job board, all cities. Full text for relevant titles."),
    "arbeitnow": dict(fn=f_arbeitnow, label="Arbeitnow", group="Job boards",
                      help="English-friendly postings, mostly Germany."),
    "adzuna": dict(fn=f_adzuna, label="Adzuna", group="Job boards", keys=["ADZUNA_APP_ID", "ADZUNA_APP_KEY"],
                   countries=C.ADZUNA, help="Aggregator covering 19 countries; follows your selected countries. Excerpts only."),
    "jooble": dict(fn=f_jooble, label="Jooble", group="Job boards", keys=["JOOBLE_API_KEY"],
                   help="Aggregator in 60+ countries; follows your selected countries. Excerpts only."),
    "careerjet": dict(fn=f_careerjet, label="Careerjet", group="Job boards", keys=["CAREERJET_AFFID"],
                      countries=set(C.CAREERJET_LOCALE), help="Aggregator; follows your selected countries. Excerpts only."),
    "reed": dict(fn=f_reed, label="Reed", group="Job boards", keys=["REED_API_KEY"], countries={"GB"},
                 help="Largest UK board. Full text for relevant titles."),
    "themuse": dict(fn=f_themuse, label="The Muse", group="Job boards",
                    help="Tech companies, remote and city roles, with levels."),
    "remotive": dict(fn=f_remotive, label="Remotive", group="Remote boards", remote=True),
    "remoteok": dict(fn=f_remoteok, label="RemoteOK", group="Remote boards", remote=True),
    "jobicy": dict(fn=f_jobicy, label="Jobicy", group="Remote boards", remote=True),
    "himalayas": dict(fn=f_himalayas, label="Himalayas", group="Remote boards", remote=True),
    "workingnomads": dict(fn=f_workingnomads, label="Working Nomads", group="Remote boards", remote=True),
    "weworkremotely": dict(fn=f_weworkremotely, label="We Work Remotely", group="Remote boards", remote=True),
    "hn_hiring": dict(fn=f_hn_hiring, label="Hacker News: Who is hiring", group="Remote boards",
                      help="The monthly thread; strong for AI startups."),
    "greenhouse": dict(fn=f_greenhouse, label="Greenhouse", group="Company career pages", fields=[TOKEN, COMPANY, CTRY],
                       example="boards.greenhouse.io/acme"),
    "lever": dict(fn=f_lever, label="Lever", group="Company career pages", fields=[TOKEN, COMPANY, CTRY],
                  example="jobs.lever.co/acme"),
    "ashby": dict(fn=f_ashby, label="Ashby", group="Company career pages", fields=[TOKEN, COMPANY, CTRY],
                  example="jobs.ashbyhq.com/acme"),
    "workable": dict(fn=f_workable, label="Workable", group="Company career pages", fields=[TOKEN, COMPANY, CTRY],
                     example="apply.workable.com/acme"),
    "personio": dict(fn=f_personio, label="Personio", group="Company career pages", fields=[TOKEN, COMPANY, CTRY],
                     example="acme.jobs.personio.de"),
    "recruitee": dict(fn=f_recruitee, label="Recruitee", group="Company career pages", fields=[TOKEN, COMPANY, CTRY],
                      example="acme.recruitee.com"),
    "smartrecruiters": dict(fn=f_smartrecruiters, label="SmartRecruiters", group="Company career pages",
                            fields=[TOKEN, COMPANY], example="jobs.smartrecruiters.com/Acme"),
    "bamboohr": dict(fn=f_bamboohr, label="BambooHR", group="Company career pages", fields=[TOKEN, COMPANY, CTRY],
                     example="acme.bamboohr.com/careers"),
    "breezy": dict(fn=f_breezy, label="Breezy HR", group="Company career pages", fields=[TOKEN, COMPANY, CTRY],
                   example="acme.breezy.hr"),
    "teamtailor": dict(fn=f_teamtailor, label="Teamtailor", group="Company career pages", fields=[TOKEN, COMPANY, CTRY],
                       example="acme.teamtailor.com"),
    "workday": dict(fn=f_workday, label="Workday", group="Company career pages",
                    fields=[F("url", "Careers site URL", "https://acme.wd3.myworkdayjobs.com/en-US/External"), COMPANY, CTRY],
                    help="Large companies. Searches with your queries.", example="acme.wd3.myworkdayjobs.com/External"),
    "rss": dict(fn=f_rss, label="RSS or Atom feed", group="Any source",
                fields=[F("url", "Feed URL", "https://example.com/jobs.rss"), COMPANY, CTRY,
                        F("location", "Location if the feed has none (optional)", "Berlin")]),
    "json_api": dict(fn=f_json_api, label="JSON API", group="Any source", advanced=True,
                     fields=[F("url", "API URL ({query}, {country} and {cc} are filled in)", "https://api.example.com/jobs?q={query}"),
                             F("items_path", "Path to the list of jobs", "data.jobs"), COMPANY, CTRY],
                     help="Map fields in Settings (JSON): fields, method, body, headers."),
    "webpage": dict(fn=f_webpage, label="Any web page", group="Any source",
                    fields=[F("url", "Careers or listing page URL", "https://example.com/careers"), COMPANY, CTRY,
                            F("link_pattern", "Only follow links containing (optional)", "/jobs/")],
                    help="Reads structured job data on the page, follows posting links, and can ask the AI model to "
                         "find postings on unusual pages."),
    "imap": dict(fn=f_imap, label="Email alerts", group="Any source", keys=["IMAP_HOST", "IMAP_USER", "IMAP_PASSWORD"],
                 help="Reads job alert emails in your own inbox (LinkedIn, Indeed, StepStone, XING). "
                      "Postings arrive without full text; paste it to screen them."),
}

FETCHERS = {k: v["fn"] for k, v in ENGINES.items()}


def engines_meta(selected):
    out = []
    for k, e in ENGINES.items():
        missing = [x for x in e.get("keys", []) if not os.environ.get(x)]
        cov = e.get("countries")
        out.append({"kind": k, "label": e["label"], "group": e["group"], "help": e.get("help", ""),
                    "fields": e.get("fields", []), "example": e.get("example", ""), "advanced": e.get("advanced", False),
                    "missing_keys": missing, "covers": sorted(cov) if cov else None,
                    "applies": (not cov) or bool(set(selected) & set(cov))})
    return out


SEED = [  # (name, kind, config, enabled)
    ("Bundesagentur für Arbeit", "arbeitsagentur", {"days": 7}, True),
    ("Arbeitnow (DE)", "arbeitnow", {"pages": 3}, True),
    ("Adzuna", "adzuna", {}, True),
    ("Remotive", "remotive", {}, True),
    ("RemoteOK", "remoteok", {}, True),
    ("Jobicy", "jobicy", {}, True),
    ("Himalayas", "himalayas", {"pages": 5}, True),
    ("n8n careers", "ashby", {"token": "n8n"}, True),
    ("Working Nomads", "workingnomads", {}, True),
    ("We Work Remotely", "weworkremotely", {}, True),
    ("Hacker News: Who is hiring", "hn_hiring", {}, True),
    ("The Muse", "themuse", {}, True),
    ("Jooble", "jooble", {}, False),
    ("Careerjet", "careerjet", {}, False),
    ("Reed (UK)", "reed", {}, False),
    ("Email alerts", "imap", {"days": 3}, False),
]


def fetch(kind, cfg, name, ctx):
    if kind not in ENGINES:
        raise Skip(f"unknown source kind '{kind}'")
    cov = ENGINES[kind].get("countries")
    if cov and not (cfg or {}).get("country") and not set(ctx.countries) & set(cov):
        raise Skip("none of your selected countries is covered by this source")
    return ENGINES[kind]["fn"](cfg or {}, ctx, name) or []


# ================================================================ keep or drop, and tag
def fingerprint(company, title, location):
    n = lambda s: re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()
    city = re.split(r"[,/(|;]", location or "")[0]
    return hashlib.sha1(f"{n(company)}|{n(title)}|{n(city)}".encode()).hexdigest()


def normalize(it, cfg):
    """Returns (row, None) to keep, or (None, reason) to drop."""
    title = re.sub(r"\s+", " ", html.unescape(str(it.get("title") or ""))).strip()
    if not title:
        return None, "no title"
    posted = ts(it.get("posted_at"))
    max_age = int(cfg.get("max_age_days") or 30)
    if posted and posted < dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=max_age):
        return None, f"older than {max_age} days"
    if posted and posted > dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=2):
        posted = None
    desc = (it.get("description") or "").strip()[:15000]
    company = re.sub(r"\s+", " ", str(it.get("company") or "")).strip()[:200]
    location = re.sub(r"\s+", " ", str(it.get("location") or "")).strip()[:300]
    remote = bool(it.get("remote")) or bool(C.REMOTE_WORDS.search(location)) or \
        bool(re.search(r"(?i)\b(remote|fully remote|100% remote)\b", title))
    hint = it.get("country") or None
    if not hint and it.get("default_country") and not C.detect(location):
        hint = it["default_country"]
    country, keep, why = C.resolve(location, remote, hint, cfg.get("countries"), cfg.get("remote_scope") or "europe")
    if not keep:
        return None, why
    ok, why = classify.relevant(title, desc, cfg)
    if not ok:
        return None, why
    lvl = classify.level(title, desc)
    allowed = cfg.get("levels") or []
    if allowed and lvl not in allowed:
        return None, f"level '{lvl}' not wanted"
    return dict(ext_id=str(it.get("ext_id") or "")[:500], fingerprint=fingerprint(company, title, location), title=title[:300],
                company=company, location=location, country=country, remote=remote,
                url=str(it.get("url") or "").strip()[:1000], description=desc, posted_at=posted, level=lvl,
                category=classify.category(title, desc, cfg.get("categories")),
                language=classify.language(desc), prefilter=classify.prefilter_score(title, desc, cfg),
                salary=str(it.get("salary") or "")[:120]), None
