"""Deterministic (rule-based, no AI) extraction from public web pages. Unknown fields stay blank."""
import html as htmllib
import json
import re
from datetime import date
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from .config import ATS_DOMAINS, CAREER_WORDS, GENERIC_JOB_TITLES, SOCIAL_HOSTS
from .util import canonical_url, clean_text, fmt_date, host_of, parse_date, registrable_domain, snippet, today

ORG_TYPES = {
    "organization", "corporation", "localbusiness", "ngo", "educationalorganization", "collegeoruniversity",
    "school", "governmentorganization", "medicalorganization", "hospital", "financialservice", "bank",
    "insuranceagency", "airline", "consumerproduct", "store", "professionalservice", "realestateagent",
}


def make_soup(markup: str) -> BeautifulSoup:
    return BeautifulSoup(markup, "html.parser")


# ----------------------------------------------------------------------------- text helpers
def html_to_text(markup) -> str:
    """HTML -> text with one line per block element, list items prefixed with '- '."""
    soup = markup if isinstance(markup, BeautifulSoup) else BeautifulSoup(str(markup), "html.parser")
    for t in soup(["script", "style", "noscript", "template"]):
        t.decompose()
    for li in soup.find_all("li"):
        li.insert(0, "- ")
    lines = [clean_text(x) for x in soup.get_text("\n").split("\n")]
    return "\n".join(x for x in lines if x)


def description_text(raw) -> str:
    """JSON-LD descriptions are often (double-)escaped HTML."""
    if not raw:
        return ""
    txt = html_to_text(str(raw))
    if "<" in txt and ">" in txt:
        txt = html_to_text(htmllib.unescape(txt))
    return txt


# ----------------------------------------------------------------------------- JSON-LD
def jsonld_blocks(soup: BeautifulSoup) -> List[dict]:
    out: List[dict] = []
    for s in soup.find_all("script", type=lambda t: bool(t) and "ld+json" in t.lower()):
        raw = (s.string or s.get_text() or "").strip()
        raw = re.sub(r"^\s*<!--|-->\s*$", "", raw).strip()
        if not raw:
            continue
        try:
            data = json.loads(raw, strict=False)
        except ValueError:
            continue
        _flatten(data, out)
    return out


def _flatten(obj, out: List[dict]):
    if isinstance(obj, list):
        for x in obj:
            _flatten(x, out)
    elif isinstance(obj, dict):
        if isinstance(obj.get("@graph"), list):
            _flatten(obj["@graph"], out)
        out.append(obj)
        if isinstance(obj.get("itemListElement"), list):
            for el in obj["itemListElement"]:
                if isinstance(el, dict) and isinstance(el.get("item"), dict):
                    _flatten(el["item"], out)


def _types(d: dict) -> set:
    t = d.get("@type", [])
    t = [t] if isinstance(t, str) else (t if isinstance(t, list) else [])
    return {str(x).lower().split("/")[-1].split(":")[-1] for x in t}


def find_jobpostings(blocks: List[dict]) -> List[dict]:
    return [b for b in blocks if "jobposting" in _types(b)]


def find_orgs(blocks: List[dict]) -> List[dict]:
    return [b for b in blocks if _types(b) & ORG_TYPES and b.get("name")]


def _s(v) -> str:
    if v is None:
        return ""
    if isinstance(v, dict):
        return clean_text(v.get("name") or v.get("@value") or v.get("value") or "")
    if isinstance(v, list):
        return ", ".join(x for x in (_s(i) for i in v) if x)
    return clean_text(v)


def format_address(addr) -> str:
    if isinstance(addr, list):
        return " | ".join(x for x in (format_address(a) for a in addr) if x)
    if isinstance(addr, str):
        return clean_text(addr)
    if isinstance(addr, dict):
        parts = [_s(addr.get(k)) for k in ("streetAddress", "addressLocality", "addressRegion", "postalCode", "addressCountry")]
        return ", ".join(p for p in parts if p)
    return ""


_EMP_MAP = {"FULL_TIME": "Full time", "PART_TIME": "Part time", "CONTRACTOR": "Contract", "CONTRACT": "Contract",
            "TEMPORARY": "Temporary", "INTERN": "Internship", "VOLUNTEER": "Volunteer", "PER_DIEM": "Per diem",
            "OTHER": "Other"}


def format_employment(v) -> str:
    vals = v if isinstance(v, list) else [v]
    out = []
    for x in vals:
        sx = _s(x)
        if sx:
            out.append(_EMP_MAP.get(sx.upper().replace(" ", "_").replace("-", "_"), sx))
    return ", ".join(out)


def format_salary(bs) -> str:
    if isinstance(bs, list) and bs:
        bs = bs[0]
    if not isinstance(bs, dict):
        return clean_text(bs) if isinstance(bs, (str, int, float)) else ""
    cur = _s(bs.get("currency"))
    v = bs.get("value", bs)
    if isinstance(v, dict):
        lo, hi, val, unit = v.get("minValue"), v.get("maxValue"), v.get("value"), _s(v.get("unitText"))
        cur = cur or _s(v.get("currency"))
    else:
        lo = hi = None
        val, unit = v, ""
    if lo not in (None, "") and hi not in (None, ""):
        amt = f"{lo}-{hi}"
    elif val not in (None, "", {}):
        amt = str(val)
    elif lo not in (None, ""):
        amt = f"{lo}+"
    else:
        return ""
    return clean_text(f"{cur} {amt} {unit}")


def _exp_text(v) -> str:
    if isinstance(v, dict):
        m = v.get("monthsOfExperience")
        if m:
            try:
                return f"{int(float(m))} months of experience"
            except ValueError:
                pass
        return _s(v.get("description") or v)
    return _s(v)


# ----------------------------------------------------------------------------- labelled text
_LABEL_END = re.compile(r":\s*$")


def find_label(lines: List[str], labels, maxlen: int = 250) -> Tuple[str, str]:
    """Find 'Label: value' or a 'Label' line followed by a value line. Returns (value, evidence)."""
    alt = "|".join(re.escape(l) for l in labels)
    inline = re.compile(r"^\W*(?:%s)\s*[:\-\u2013\u2014]\s*(.+)$" % alt, re.I)
    exact = {l.lower() for l in labels}
    for i, line in enumerate(lines):
        m = inline.match(line)
        if m and clean_text(m.group(1)):
            v = clean_text(m.group(1))[:maxlen]
            return v, snippet(line, 200)
        if line.strip(" :-").lower() in exact and i + 1 < len(lines):
            nxt = lines[i + 1]
            if nxt and not _LABEL_END.search(nxt) and len(nxt) <= maxlen:
                return clean_text(nxt), snippet(f"{line} {nxt}", 200)
    return "", ""


HEADS = {
    "qualifications": r"(?:educational\s+)?(?:requirements?|qualifications?|education(?:al)?(?:\s+requirements?)?|"
                      r"additional\s+requirements?|job\s+requirements?|skills?(?:\s*(?:&|and)\s*\w+)?|"
                      r"candidate\s+requirements?|who\s+you\s+are|what\s+we(?:'|\u2019)re\s+looking\s+for|"
                      r"academic\s+requirements?|educational\s+qualifications?)",
    "experience": r"experience(?:\s+requirements?)?",
    "responsibilities": r"(?:key\s+|job\s+)?(?:responsibilit(?:y|ies)|duties(?:\s*(?:&|and)\s*responsibilities)?|"
                        r"what\s+you(?:'|\u2019)ll\s+do|job\s+context|job\s+description|role\s+overview)",
}


def split_sections(text: str) -> Dict[str, str]:
    cur, out = "intro", {"intro": []}
    for line in text.split("\n"):
        head = re.sub(r"^[\-\u2022*\s]+|[:\s]+$", "", line)
        key = None
        if 3 <= len(head) <= 70:
            for k, pat in HEADS.items():
                if re.fullmatch(pat, head, re.I):
                    key = k
                    break
        if key:
            cur = key
            out.setdefault(cur, [])
        else:
            out.setdefault(cur, []).append(line)
    return {k: "\n".join(v).strip() for k, v in out.items() if v}


_EXP_RE = re.compile(r"\b(?:\d{1,2}\s*(?:\+|-|to|\u2013)\s*\d{1,2}|\d{1,2}\+?|one|two|three|four|five)\s*(?:\+)?\s*years?\b", re.I)


def find_experience(text: str, sections: Dict[str, str]) -> Tuple[str, str]:
    sec = sections.get("experience", "")
    if sec:
        first = clean_text(sec.split("\n")[0])
        return first[:200], snippet(first)
    for line in text.split("\n"):
        if "experience" in line.lower() and _EXP_RE.search(line):
            return snippet(line, 200), snippet(line)
    return "", ""


EXPIRED_PHRASES = re.compile(
    r"no longer (?:accepting|available)|this (?:job|position|vacancy|posting) (?:has )?(?:expired|been filled|is closed|closed)|"
    r"applications? (?:are |is )?(?:now )?closed|vacancy (?:is )?closed|deadline (?:has )?passed|position (?:has been )?filled|"
    r"job (?:has )?expired|this (?:job|listing) is no longer", re.I)


def expiry_status(deadline: Optional[date], page_text: str) -> Tuple[str, str]:
    if deadline and deadline < today():
        return "Expired", f"Deadline {deadline.isoformat()} is in the past"
    m = EXPIRED_PHRASES.search(page_text[:6000])
    if m:
        return "Expired", f"Page states: '{m.group(0)}'"
    if deadline:
        return "Active", f"Deadline {deadline.isoformat()} has not passed"
    return "Unknown", "No deadline or closing statement found"


def evidence_str(ev: Dict[str, str]) -> str:
    return " || ".join(f"{k}: {snippet(v, 180)}" for k, v in ev.items() if v)


# ----------------------------------------------------------------------------- jobs
def _org_name(jp: dict) -> str:
    return _s(jp.get("hiringOrganization"))


def job_from_jsonld(jp: dict, page_url: str) -> Optional[dict]:
    title = _s(jp.get("title") or jp.get("name"))
    if not title:
        return None
    desc = description_text(jp.get("description"))
    sections = split_sections(desc)
    loc = format_address([(l.get("address") if isinstance(l, dict) else l) for l in
                          (jp["jobLocation"] if isinstance(jp.get("jobLocation"), list) else [jp.get("jobLocation")]) if l])
    if "telecommute" in _s(jp.get("jobLocationType")).lower():
        loc = (loc + " (Remote)").strip()
    valid = _s(jp.get("validThrough"))
    posted = _s(jp.get("datePosted"))
    deadline_d = parse_date(valid)
    status, status_note = expiry_status(deadline_d, desc)
    qual_parts = [sections.get("qualifications", "")]
    edu = jp.get("educationRequirements")
    if edu:
        qual_parts.append("Education: " + (_s(edu.get("credentialCategory")) if isinstance(edu, dict) else _s(edu)))
    for k in ("qualifications", "skills"):
        if jp.get(k):
            qual_parts.append(_s(jp[k]))
    exp, exp_ev = (_exp_text(jp.get("experienceRequirements")), "")
    if not exp:
        exp, exp_ev = find_experience(desc, sections)
    lines = desc.split("\n")
    dept, _ = find_label(lines, ["department", "division"])
    apply_url = _s(jp.get("url")) or page_url
    if isinstance(jp.get("directApply"), bool) and not _s(jp.get("url")):
        apply_url = page_url
    ev = {"JSON-LD JobPosting title": title}
    if valid:
        ev["validThrough"] = valid
    if posted:
        ev["datePosted"] = posted
    if loc:
        ev["jobLocation"] = loc
    return {
        "company": _org_name(jp), "designation": title, "department": dept or _s(jp.get("department")),
        "location": loc, "description": desc[:3500], "qualifications": "\n".join(p for p in qual_parts if p)[:2500],
        "experience": exp, "employment_type": format_employment(jp.get("employmentType")),
        "salary": format_salary(jp.get("baseSalary")), "posting_date": fmt_date(parse_date(posted)) or posted,
        "deadline": fmt_date(deadline_d) or valid, "application_url": apply_url,
        "evidence": evidence_str(ev), "expiry_status": status, "expiry_note": status_note,
        "structured": True, "org_url": _s((jp.get("hiringOrganization") or {}).get("sameAs") if isinstance(
            jp.get("hiringOrganization"), dict) else ""),
    }


def _pick_main(soup: BeautifulSoup):
    for sel in ("main", "article", "[role=main]", "#content", ".content", ".job-details", ".job-detail"):
        el = soup.select_one(sel)
        if el and len(el.get_text(" ", strip=True)) > 200:
            return el
    return soup.body or soup


def job_from_html(soup: BeautifulSoup, url: str) -> Optional[dict]:
    """Heuristic job-detail extraction for pages without JobPosting JSON-LD. Returns None unless the page
    clearly looks like a single job posting (at least two independent signals)."""
    page_title = clean_text(soup.title.get_text()) if soup.title else ""
    h1 = soup.find("h1")
    title = clean_text(h1.get_text(" ")) if h1 else ""
    if not title:
        og = soup.find("meta", property="og:title")
        title = clean_text(og.get("content")) if og and og.get("content") else re.split(r"\s[|\u2013\u2014-]\s", page_title)[0]
    if not title or len(title) > 140 or len(title) < 3 or GENERIC_JOB_TITLES.match(title):
        return None
    main = _pick_main(BeautifulSoup(str(soup), "html.parser"))
    for t in main.find_all(["nav", "header", "footer", "aside", "form"]):
        t.decompose()
    text = html_to_text(main)
    lines = text.split("\n")
    sections = split_sections(text)
    loc, loc_ev = find_label(lines, ["job location", "work location", "location", "workplace", "place of work", "duty station"])
    emp, emp_ev = find_label(lines, ["employment status", "employment type", "job nature", "job type", "type of employment", "nature of job"])
    dept, dept_ev = find_label(lines, ["department", "division"])
    dl_raw, dl_ev = find_label(lines, ["application deadline", "deadline", "last date of application", "last date", "apply before",
                                       "closing date", "application closing date", "expiry date", "expires on", "expires"])
    post_raw, post_ev = find_label(lines, ["published on", "posted on", "date posted", "posting date", "published", "post date"])
    sal, sal_ev = find_label(lines, ["salary", "salary range", "compensation", "remuneration"])
    deadline_d = parse_date(dl_raw)
    exp, exp_ev = find_experience(text, sections)
    signals = sum([
        bool(re.search(r"\bapply\b", text, re.I)),
        bool("qualifications" in sections or "responsibilities" in sections),
        bool(deadline_d), bool(emp), bool(loc), bool(re.search(r"job (?:description|summary|context)", text, re.I)),
    ])
    if signals < 3:
        return None
    status, note = expiry_status(deadline_d, text)
    if not emp:
        m = re.search(r"\b(full[- ]time|part[- ]time|contractual|contract|internship|temporary|permanent|freelance)\b", text[:2500], re.I)
        if m:
            emp, emp_ev = m.group(1).title(), snippet(text[max(0, m.start() - 40): m.end() + 40], 120)
    body = text.split("\n", 1)[1] if text.startswith(title) and "\n" in text else text
    ev = {"Page heading (h1)": title, "location": loc_ev, "employment": emp_ev, "deadline": dl_ev,
          "salary": sal_ev, "experience": exp_ev}
    return {
        "company": "", "designation": title, "department": dept, "location": loc, "description": body[:3500],
        "qualifications": sections.get("qualifications", "")[:2500], "experience": exp, "employment_type": emp,
        "salary": sal, "posting_date": fmt_date(parse_date(post_raw)) or post_raw, "deadline": fmt_date(deadline_d) or dl_raw,
        "application_url": url, "evidence": evidence_str(ev), "expiry_status": status, "expiry_note": note,
        "structured": False, "org_url": "",
    }


# ----------------------------------------------------------------------------- company page facts
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_JUNK_EMAIL_DOMAINS = {"example.com", "domain.com", "email.com", "yourdomain.com", "company.com", "sentry.io",
                       "wixpress.com", "sentry-next.wixpress.com", "mysite.com", "test.com", "website.com"}
_JUNK_LOCALS = {"name", "yourname", "user", "email", "example", "your", "username", "info@example"}


def _cf_decode(h: str) -> str:
    try:
        key = int(h[:2], 16)
        return "".join(chr(int(h[i:i + 2], 16) ^ key) for i in range(2, len(h), 2))
    except (ValueError, IndexError):
        return ""


def extract_emails(soup: BeautifulSoup, text: str, official_domain: str = "") -> Tuple[List[str], str]:
    found: List[str] = []
    for a in soup.find_all("a", href=True):
        h = a["href"]
        if h.lower().startswith("mailto:"):
            found.append(unquote(h[7:].split("?")[0]).strip())
        if "/cdn-cgi/l/email-protection#" in h:
            found.append(_cf_decode(h.split("#")[-1]))
    for el in soup.find_all(attrs={"data-cfemail": True}):
        found.append(_cf_decode(el["data-cfemail"]))
    found += _EMAIL_RE.findall(text)
    clean: List[str] = []
    for e in found:
        e = e.strip().strip(".,;:<>()[]").lower()
        if not _EMAIL_RE.fullmatch(e):
            continue
        local, _, dom = e.partition("@")
        if dom in _JUNK_EMAIL_DOMAINS or local in _JUNK_LOCALS or e.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp")):
            continue
        if e not in clean:
            clean.append(e)
    if official_domain:
        clean.sort(key=lambda e: 0 if registrable_domain(e.split("@")[1]) == official_domain else 1)
    ev = ""
    if clean:
        i = text.lower().find(clean[0].split("@")[0])
        ev = snippet(text[max(0, i - 30): i + 80] if i >= 0 else f"mailto/page text: {clean[0]}", 120)
    return clean[:3], ev


_PHONE_CTX = re.compile(r"phone|tel\b|telephone|call|hotline|helpline|mobile|cell|contact|\bpabx\b", re.I)
_PHONE_RE = re.compile(r"(?<![\w.])(\+?880[\s\-]?(?:\(0\))?[\s\-]?\d[\d\s\-]{7,12}\d|0\d{1,4}[\s\-]?\d{6,8}|01[3-9][\s\-]?\d{8})(?![\d])")
_SHORT_RE = re.compile(r"(?<!\d)(1\d{4})(?!\d)")


def extract_phones(soup: BeautifulSoup, text: str) -> Tuple[List[str], str]:
    out: List[str] = []
    ev = ""
    for a in soup.find_all("a", href=True):
        if a["href"].lower().startswith("tel:"):
            num = clean_text(unquote(a["href"][4:]))
            if sum(c.isdigit() for c in num) >= 5 and num not in out:
                out.append(num)
                ev = ev or f"tel: link {num}"
    for line in text.split("\n"):
        if not _PHONE_CTX.search(line) or len(line) > 220:
            continue
        for m in _PHONE_RE.finditer(line):
            num = clean_text(m.group(1))
            digits = re.sub(r"\D", "", num)
            if 8 <= len(digits) <= 14 and not re.search(r"\d{4}-\d{2}-\d{2}", num) and num not in out:
                out.append(num)
                ev = ev or snippet(line, 120)
        if re.search(r"hotline|helpline|call", line, re.I):
            for m in _SHORT_RE.finditer(line):
                if m.group(1) not in out:
                    out.append(m.group(1))
                    ev = ev or snippet(line, 120)
    return out[:3], ev


_SHARE = re.compile(r"sharer|share\?|/intent/|/share|dialog/|plugins/|login|signup|/tr\?|/watch\?|/embed", re.I)


def extract_socials(soup: BeautifulSoup, base_url: str) -> Dict[str, str]:
    found: Dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, a["href"].strip())
        p = urlparse(href)
        reg = registrable_domain(p.hostname or "")
        if reg in SOCIAL_HOSTS and p.path.strip("/") and not _SHARE.search(href):
            plat = SOCIAL_HOSTS[reg]
            if plat not in found:
                found[plat] = f"{p.scheme}://{p.netloc}{p.path.rstrip('/')}"
    return found


def extract_address(soup: BeautifulSoup, lines: List[str], orgs: List[dict]) -> Tuple[str, str]:
    for o in orgs:
        a = format_address(o.get("address"))
        if a:
            return a, f"JSON-LD Organization address: {snippet(a, 150)}"
    val, ev = find_label(lines, ["head office", "corporate office", "registered office", "corporate headquarters",
                                 "headquarters", "head quarter", "head quarters", "corporate address", "address"], maxlen=220)
    if val and len(val) >= 10:
        return val, ev
    for i, line in enumerate(lines):
        if re.fullmatch(r"(?:head office|corporate office|registered office|headquarters|address)\s*:?", line, re.I) and i + 1 < len(lines):
            chunk = " ".join(lines[i + 1:i + 3])
            if len(chunk) >= 10:
                return snippet(chunk, 220), snippet(f"{line} {chunk}", 160)
    addr = soup.find("address")
    if addr:
        t = clean_text(addr.get_text(" "))
        if len(t) >= 10:
            return t[:220], snippet(f"<address> {t}", 160)
    return "", ""


def company_name_from_page(soup: BeautifulSoup, orgs: List[dict]) -> Tuple[str, str]:
    for o in orgs:
        n = _s(o.get("name"))
        if n:
            return n, "JSON-LD Organization name"
    og = soup.find("meta", property="og:site_name")
    if og and og.get("content") and clean_text(og["content"]):
        return clean_text(og["content"]), "og:site_name meta tag"
    if soup.title and clean_text(soup.title.get_text()):
        parts = [clean_text(p) for p in re.split(r"\s[|\u2013\u2014\-\u00b7:]\s", clean_text(soup.title.get_text())) if clean_text(p)]
        if parts:
            return min(parts, key=len) if len(parts) > 1 else parts[0], "page <title>"
    return "", ""


def company_description(soup: BeautifulSoup, orgs: List[dict]) -> Tuple[str, str]:
    for o in orgs:
        d = _s(o.get("description"))
        if d:
            return d[:600], "JSON-LD Organization description"
    for attrs, label in (({"name": "description"}, "meta description"), ({"property": "og:description"}, "og:description")):
        m = soup.find("meta", attrs=attrs)
        if m and m.get("content") and len(clean_text(m["content"])) > 20:
            return clean_text(m["content"])[:600], label
    return "", ""


# ----------------------------------------------------------------------------- link discovery
def is_ats(url: str) -> bool:
    h = host_of(url)
    return any(h == d or h.endswith("." + d) for d in ATS_DOMAINS)


def _abs_links(soup: BeautifulSoup, base_url: str):
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "whatsapp:")):
            continue
        yield urljoin(base_url, href).split("#")[0], clean_text(a.get_text(" "))


def find_careers_links(soup: BeautifulSoup, base_url: str, limit: int = 4) -> List[Tuple[str, str]]:
    cands: Dict[str, Tuple[int, str, str]] = {}
    for url, text in _abs_links(soup, base_url):
        if len(text) > 60 or not url.startswith("http"):
            continue
        path = urlparse(url).path.lower()
        if re.search(r"/(blog|news|press|article|story|tag|category)/", path):
            continue
        if not (CAREER_WORDS.search(text) or CAREER_WORDS.search(path)):
            continue
        score = 3 if re.search(r"career", path) or re.search(r"career", text, re.I) else 2 if re.search(r"job|vacanc", path + text, re.I) else 1
        if registrable_domain(url) != registrable_domain(base_url) and not is_ats(url):
            score -= 1
        key = canonical_url(url)
        if key not in cands or cands[key][0] < score:
            cands[key] = (score, url, text)
    ranked = sorted(cands.values(), key=lambda x: -x[0])
    return [(u, t) for s, u, t in ranked if s > 0][:limit]


_JOB_PATH = re.compile(
    r"(/jobs?/[^/?#]+|/jobs?[-_][\w-]+|/careers?/[^/?#]+|/vacanc(?:y|ies)/[^/?#]+|/positions?/[^/?#]+|/openings?/[^/?#]+|"
    r"/opportunit(?:y|ies)/[^/?#]+|/circulars?/[^/?#]+|/job-?details?|/view-?job|/jobdetails?|/apply/[^/?#]+|"
    r"[?&](?:job_?id|jobid|vacancy_?id|position_?id|jid)=\w+|/o/[\w-]+$|/j/[\w-]+)", re.I)
_SKIP_PATH = re.compile(r"\.(?:pdf|docx?|jpe?g|png|gif|zip|xlsx?)$|/(?:login|register|signup|cart|category|tag|feed|search)(?:/|$)|[?&]page=", re.I)


def find_job_links(soup: BeautifulSoup, page_url: str, limit: int = 60) -> List[Tuple[str, str]]:
    out: Dict[str, Tuple[str, str]] = {}
    here = canonical_url(page_url)
    for url, text in _abs_links(soup, page_url):
        if not url.startswith("http") or _SKIP_PATH.search(url):
            continue
        if registrable_domain(url) != registrable_domain(page_url) and not is_ats(url):
            continue
        if not _JOB_PATH.search(url):
            continue
        key = canonical_url(url)
        if key == here or key in out:
            continue
        out[key] = (url, text)
        if len(out) >= limit:
            break
    return list(out.values())


def sitemap_locs(xml_text: str) -> Tuple[bool, List[str]]:
    is_index = "<sitemapindex" in xml_text[:2000].lower()
    return is_index, [htmllib.unescape(u.strip()) for u in re.findall(r"<loc>\s*(.*?)\s*</loc>", xml_text, re.S | re.I)]


def sitemap_job_urls(urls: List[str]) -> List[str]:
    return [u for u in urls if _JOB_PATH.search(u) and not _SKIP_PATH.search(u)]


def mentions_company(text: str, name: str) -> bool:
    low = text.lower()
    n = name.lower().strip()
    return bool(n) and (n in low or re.sub(r"[^a-z0-9]", "", n) in re.sub(r"[^a-z0-9]", "", low))
