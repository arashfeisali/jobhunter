"""Reading arbitrary web pages: schema.org JobPosting data, link discovery, and recognising which careers system a
URL runs on so it can use the matching engine."""
import re, json, html, socket, ipaddress, urllib.parse
import httpx

UA = {"User-Agent": "Mozilla/5.0 (compatible; jobhunter/2.0; personal job search)",
      "Accept-Language": "en;q=0.9,*;q=0.5"}

# Their terms forbid automated access, and they block servers quickly. Use their email alerts (the "Email alerts"
# source) or paste the posting by hand.
FORBIDDEN = re.compile(r"(?i)(^|\.)(linkedin\.com|indeed\.[a-z.]+|stepstone\.[a-z.]+|xing\.com|glassdoor\.[a-z.]+|"
                       r"monster\.[a-z.]+|totaljobs\.com|jobteaser\.com)$")


def host(url):
    return (urllib.parse.urlparse(url).hostname or "").lower()


def forbidden(url):
    return bool(FORBIDDEN.search(host(url)))


def strip_html(s):
    if not s:
        return ""
    s = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header)[^>]*>.*?</\1>", " ", str(s))
    s = re.sub(r"(?i)<(br|/p|/li|/h\d|/div|/tr|/section|/article)[^>]*>", "\n", s)
    s = re.sub(r"(?i)<li[^>]*>", "- ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\xa0\u200b]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def check_public(url):
    """Refuse addresses inside your server or network (other containers, localhost, the database)."""
    h = host(url)
    if not h:
        raise PermissionError("not a valid web address")
    try:
        infos = socket.getaddrinfo(h, None)
    except socket.gaierror:
        return  # unknown host: the request itself will fail with a clear error
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise PermissionError(f"{h} points inside your own network; only public pages can be read")


def fetch(url, timeout=30):
    if forbidden(url):
        raise PermissionError(f"{host(url)} does not allow automated access. Use its email alerts or paste postings.")
    check_public(url)
    r = httpx.get(url, headers=UA, timeout=timeout, follow_redirects=False)
    hops = 0
    while r.is_redirect and hops < 5:
        nxt = urllib.parse.urljoin(str(r.url), r.headers.get("location", ""))
        if forbidden(nxt):
            raise PermissionError(f"{host(nxt)} does not allow automated access.")
        check_public(nxt)
        r = httpx.get(nxt, headers=UA, timeout=timeout, follow_redirects=False)
        hops += 1
    r.raise_for_status()
    return r


def _walk(x):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from _walk(v)
    elif isinstance(x, list):
        for v in x:
            yield from _walk(v)


def jobpostings(page_html):
    """schema.org JobPosting objects embedded as JSON-LD."""
    out = []
    for m in re.finditer(r'(?is)<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page_html or ""):
        raw = html.unescape(m.group(1).strip())
        try:
            data = json.loads(raw)
        except Exception:
            try:
                data = json.loads(re.sub(r",\s*([}\]])", r"\1", raw))
            except Exception:
                continue
        for node in _walk(data):
            t = node.get("@type")
            if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                out.append(node)
    return out


def _name(x):
    if isinstance(x, dict):
        return x.get("name") or ""
    if isinstance(x, list) and x:
        return _name(x[0])
    return x if isinstance(x, str) else ""


def from_jobposting(jp, url=""):
    """Map a JobPosting to the fields the pipeline uses."""
    locs = jp.get("jobLocation") or []
    locs = locs if isinstance(locs, list) else [locs]
    parts, cc = [], None
    for l in locs:
        a = (l or {}).get("address") or {}
        if isinstance(a, str):
            parts.append(a)
            continue
        country = a.get("addressCountry")
        country = _name(country) if isinstance(country, (dict, list)) else country
        bits = [a.get("addressLocality"), a.get("addressRegion"), country]
        parts.append(", ".join(str(b) for b in bits if b))
        if isinstance(country, str) and len(country) == 2:
            cc = cc or country.upper()
    remote = "TELECOMMUTE" in json.dumps(jp.get("jobLocationType") or "").upper()
    req = jp.get("applicantLocationRequirements")
    if remote and req:
        parts.append("Remote: " + ", ".join(_name(r) for r in (req if isinstance(req, list) else [req]) if _name(r)))
    sal = jp.get("baseSalary") or {}
    salary = ""
    if isinstance(sal, dict):
        v = sal.get("value") or {}
        if isinstance(v, dict) and (v.get("minValue") or v.get("value")):
            salary = f"{v.get('minValue') or v.get('value')}{'-' + str(v['maxValue']) if v.get('maxValue') else ''} " \
                     f"{sal.get('currency') or ''} {v.get('unitText') or ''}".strip()
    return dict(ext_id=str(jp.get("identifier", {}).get("value") if isinstance(jp.get("identifier"), dict)
                       else jp.get("identifier") or jp.get("url") or url),
                title=html.unescape(jp.get("title") or ""), company=_name(jp.get("hiringOrganization")),
                location="; ".join(p for p in parts if p) or ("Remote" if remote else ""),
                url=jp.get("url") or url, description=strip_html(html.unescape(jp.get("description") or "")),
                posted_at=jp.get("datePosted"), remote=remote, salary=salary, country_hint=cc,
                employment=_name(jp.get("employmentType")) if not isinstance(jp.get("employmentType"), str)
                else jp.get("employmentType"))


def links(page_html, base):
    out, seen = [], set()
    for m in re.finditer(r'(?is)<a\b[^>]*href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', page_html or ""):
        href = urllib.parse.urljoin(base, html.unescape(m.group(1).strip()))
        text = re.sub(r"\s+", " ", strip_html(m.group(2))).strip()
        if not href.startswith("http") or href in seen:
            continue
        seen.add(href)
        out.append((text[:160], href))
    return out


_JOBLINK = re.compile(r"(?i)/(jobs?|careers?|positions?|openings?|vacanc\w*|stellen\w*|offerte|offres?|vacatures?|"
                      r"lavora|annunci|role|opportunit\w*)(/|-|\?|$)|greenhouse\.io|lever\.co|ashbyhq\.com|"
                      r"workable\.com|personio\.|recruitee\.com|smartrecruiters\.com|myworkdayjobs\.com|teamtailor\.com|"
                      r"bamboohr\.com|breezy\.hr|join\.com")


def job_links(page_html, base, pattern=""):
    """Links that look like individual postings."""
    out = []
    base_host = host(base)
    for text, href in links(page_html, base):
        if pattern:
            if pattern.lower() not in href.lower() and not re.search(pattern, href, re.I):
                continue
        elif not _JOBLINK.search(href):
            continue
        if not (4 <= len(text) <= 140):
            continue
        if href.rstrip("/") == base.rstrip("/") or forbidden(href):
            continue
        if host(href) != base_host and not _JOBLINK.search(host(href)):
            continue
        out.append((text, href))
    return out


def page_title(page_html):
    m = re.search(r"(?is)<h1[^>]*>(.*?)</h1>", page_html or "") or re.search(r"(?is)<title>(.*?)</title>", page_html or "")
    return re.sub(r"\s+", " ", strip_html(m.group(1))).strip()[:200] if m else ""


def main_text(page_html):
    m = re.search(r"(?is)<(main|article)[^>]*>(.*?)</\1>", page_html or "")
    return strip_html(m.group(2) if m else page_html)


# ---------------------------------------------------------------- which engine fits a URL
ATS_PATTERNS = [
    ("greenhouse", r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)"),
    ("greenhouse", r"boards-api\.greenhouse\.io/v1/boards/([\w-]+)"),
    ("lever", r"jobs\.(?:eu\.)?lever\.co/([\w.-]+)"),
    ("ashby", r"jobs\.ashbyhq\.com/([\w.%-]+)"),
    ("workable", r"apply\.workable\.com/([\w-]+)"),
    ("smartrecruiters", r"(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)"),
    ("recruitee", r"([\w-]+)\.recruitee\.com"),
    ("personio", r"([\w-]+)\.jobs\.personio\.(?:de|com)"),
    ("bamboohr", r"([\w-]+)\.bamboohr\.com"),
    ("breezy", r"([\w-]+)\.breezy\.hr"),
    ("teamtailor", r"([\w-]+)\.teamtailor\.com"),
]


def detect(url, page_html=None):
    """Suggest a source kind and its config for a pasted URL."""
    u = (url or "").strip()
    if not u:
        return None
    if not re.match(r"(?i)https?://", u):
        u = "https://" + u
    if forbidden(u):
        return {"kind": None, "config": {}, "note": f"{host(u)} forbids automated access. Turn on its email alerts and "
                                                    f"use the 'Email alerts' source, or paste postings by hand."}
    if "myworkdayjobs.com" in u.lower():
        return {"kind": "workday", "config": {"url": u.split("?")[0]}, "note": "Workday careers site."}
    for kind, rx in ATS_PATTERNS:
        m = re.search(rx, u, re.I)
        if m and m.group(1).lower() not in ("www", "api", "jobs", "careers", "app"):
            return {"kind": kind, "config": {"token": urllib.parse.unquote(m.group(1))}, "note": f"{kind} board."}
    if re.search(r"(?i)(\.rss|\.xml|/feed/?|/rss/?|format=rss|atom)(\?|$)", u):
        return {"kind": "rss", "config": {"url": u}, "note": "RSS or Atom feed."}
    if page_html:
        for kind, rx in ATS_PATTERNS:
            m = re.search(rx, page_html, re.I)
            if m and m.group(1).lower() not in ("www", "api", "jobs", "careers", "app"):
                return {"kind": kind, "config": {"token": urllib.parse.unquote(m.group(1))},
                        "note": f"This page embeds a {kind} job board; reading the board directly is faster and complete."}
        if "myworkdayjobs.com" in page_html:
            m = re.search(r"https://[\w.-]+\.myworkdayjobs\.com/[\w/-]+", page_html)
            if m:
                return {"kind": "workday", "config": {"url": m.group(0)}, "note": "This page links a Workday site."}
        feed = re.search(r'(?i)<link[^>]+type=["\']application/(?:rss|atom)\+xml["\'][^>]+href=["\']([^"\']+)', page_html)
        n = len(jobpostings(page_html))
        if n:
            return {"kind": "webpage", "config": {"url": u}, "note": f"Page has {n} structured job posting(s)."}
        if feed:
            return {"kind": "rss", "config": {"url": urllib.parse.urljoin(u, feed.group(1))}, "note": "Page has a feed."}
    return {"kind": "webpage", "config": {"url": u}, "note": "Generic page: postings are found from its links."}
