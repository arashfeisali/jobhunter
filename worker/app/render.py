from html import escape as e

CSS = """*{box-sizing:border-box}body{font:10.5pt/1.42 'Helvetica Neue',Arial,sans-serif;color:#111;max-width:780px;
margin:28px auto;padding:0 28px}h1{font-size:21pt;margin:0;letter-spacing:.02em}.hl{font-size:11pt;margin:3px 0 2px}
.ct{color:#444;font-size:9.5pt}h2{font-size:9.5pt;letter-spacing:.09em;text-transform:uppercase;border-bottom:1px solid #111;
padding-bottom:2px;margin:15px 0 6px}p{margin:0 0 5px}ul{margin:3px 0 7px;padding-left:16px}li{margin-bottom:2px}
.row{display:flex;justify-content:space-between;gap:12px;font-weight:600}.row span:last-child{font-weight:400;color:#444;
white-space:nowrap}@media print{body{margin:0;padding:0}@page{margin:14mm}}"""


def _ul(items):
    return "<ul>" + "".join(f"<li>{e(str(b))}</li>" for b in items or []) + "</ul>"


def cv_html(cv):
    h = [f"<!doctype html><meta charset=utf-8><title>{e(cv.get('name',''))} - CV</title><style>{CSS}</style>",
         f"<h1>{e(cv.get('name',''))}</h1><p class=hl>{e(cv.get('headline',''))}</p><p class=ct>{e(cv.get('contact',''))}</p>"]
    if cv.get("summary"):
        h.append(f"<h2>Summary</h2><p>{e(cv['summary'])}</p>")
    if cv.get("skills"):
        h.append("<h2>Core skills</h2><ul>" + "".join(
            f"<li><b>{e(g.get('group',''))}:</b> {e(', '.join(map(str, g.get('items') or [])))}</li>" for g in cv["skills"]) + "</ul>")
    if cv.get("projects"):
        h.append("<h2>Selected project</h2>")
        for p in cv["projects"]:
            h.append(f"<div class=row><span>{e(p.get('title',''))}</span><span>{e(p.get('stack',''))}</span></div>{_ul(p.get('bullets'))}")
    if cv.get("experience"):
        h.append("<h2>Experience</h2>")
        for x in cv["experience"]:
            left = " — ".join(v for v in [x.get("company"), x.get("title")] if v)
            right = " · ".join(v for v in [x.get("dates"), x.get("location")] if v)
            h.append(f"<div class=row><span>{e(left)}</span><span>{e(right)}</span></div>{_ul(x.get('bullets'))}")
    if cv.get("education"):
        ed = cv["education"] if isinstance(cv["education"], list) else [cv["education"]]
        h.append("<h2>Education</h2>" + "".join(f"<p>{e(str(x))}</p>" for x in ed))
    if cv.get("languages"):
        h.append(f"<h2>Languages</h2><p>{e(str(cv['languages']))}</p>")
    return "".join(h)


# ---------------------------------------------------------------- Word files (ATS-friendly: one column, real text)
def _doc():
    import docx
    from docx.shared import Pt, Cm
    d = docx.Document()
    for s in d.sections:
        s.top_margin = s.bottom_margin = Cm(1.6)
        s.left_margin = s.right_margin = Cm(1.8)
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(10.5)
    st.paragraph_format.space_after = Pt(2)
    return d


def _bytes(d):
    import io
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def cv_docx(cv):
    from docx.shared import Pt
    from docx.enum.text import WD_TAB_ALIGNMENT
    d = _doc()
    p = d.add_paragraph()
    r = p.add_run(cv.get("name", ""))
    r.bold, r.font.size = True, Pt(18)
    if cv.get("headline"):
        d.add_paragraph(cv["headline"]).runs[0].font.size = Pt(11)
    if cv.get("contact"):
        d.add_paragraph(cv["contact"])

    def head(t):
        h = d.add_paragraph()
        h.paragraph_format.space_before = Pt(9)
        rr = h.add_run(t.upper())
        rr.bold, rr.font.size = True, Pt(10)

    def row(left, right):
        p = d.add_paragraph()
        p.paragraph_format.tab_stops.add_tab_stop(d.sections[0].page_width - d.sections[0].left_margin
                                                  - d.sections[0].right_margin, WD_TAB_ALIGNMENT.RIGHT)
        p.add_run(left).bold = True
        if right:
            p.add_run("\t" + right)

    def bullets(items):
        for b in items or []:
            d.add_paragraph(str(b), style="List Bullet")

    if cv.get("summary"):
        head("Summary")
        d.add_paragraph(cv["summary"])
    if cv.get("skills"):
        head("Core skills")
        for g in cv["skills"]:
            p = d.add_paragraph(style="List Bullet")
            p.add_run(f"{g.get('group', '')}: ").bold = True
            p.add_run(", ".join(map(str, g.get("items") or [])))
    if cv.get("projects"):
        head("Selected project")
        for x in cv["projects"]:
            row(x.get("title", ""), x.get("stack", ""))
            bullets(x.get("bullets"))
    if cv.get("experience"):
        head("Experience")
        for x in cv["experience"]:
            row(", ".join(v for v in [x.get("company"), x.get("title")] if v),
                ", ".join(v for v in [x.get("dates"), x.get("location")] if v))
            bullets(x.get("bullets"))
    if cv.get("education"):
        head("Education")
        for x in cv["education"] if isinstance(cv["education"], list) else [cv["education"]]:
            d.add_paragraph(str(x))
    if cv.get("languages"):
        head("Languages")
        d.add_paragraph(str(cv["languages"]))
    return _bytes(d)


def letter_docx(text, cv=None):
    d = _doc()
    cv = cv or {}
    if cv.get("name"):
        d.add_paragraph(cv["name"]).runs[0].bold = True
    if cv.get("contact"):
        d.add_paragraph(cv["contact"])
    if cv:
        d.add_paragraph("")
    for para in (text or "").split("\n\n"):
        d.add_paragraph(para.strip())
    return _bytes(d)
