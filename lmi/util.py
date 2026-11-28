"""Small pure helpers: text cleaning, URL/domain handling, date parsing, company-name matching."""
import re
from datetime import date, datetime
from typing import Optional
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode

from .config import SECOND_LEVEL, NON_OFFICIAL_DOMAINS

STOPWORDS = {
    "ltd", "limited", "plc", "pvt", "private", "inc", "co", "company", "corp", "corporation", "the", "of", "and",
    "bangladesh", "bd", "group", "llc",
}
_WS = re.compile(r"\s+")


def clean_text(s) -> str:
    if s is None:
        return ""
    return _WS.sub(" ", str(s).replace("\xa0", " ")).strip()


def snippet(s, n: int = 220) -> str:
    s = clean_text(s)
    return s if len(s) <= n else s[: n - 1].rstrip() + "\u2026"


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today() -> date:
    return date.today()


# ----------------------------------------------------------------------------- URLs
def host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def registrable_domain(host_or_url: str) -> str:
    host = host_or_url
    if "/" in host or ":" in host:
        host = host_of(host_or_url) or host_or_url
    host = host.lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    if re.fullmatch(r"[\d.]+", host) or host in ("localhost",):
        return host
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    last2 = ".".join(parts[-2:])
    if last2 in SECOND_LEVEL and len(parts) >= 3:
        return ".".join(parts[-3:])
    return last2


def domain_label(host_or_url: str) -> str:
    """The distinctive part of a domain: 'bracbank' for www.bracbank.com / bracbank.com.bd."""
    reg = registrable_domain(host_or_url)
    return reg.split(".")[0] if reg else ""


def same_site(a: str, b: str) -> bool:
    return bool(a and b) and registrable_domain(a) == registrable_domain(b)


def is_non_official_domain(url_or_host: str) -> bool:
    reg = registrable_domain(url_or_host)
    return reg in NON_OFFICIAL_DOMAINS


def canonical_url(url: str) -> str:
    """Normalised URL used as a deduplication key (no fragment, no tracking params, no trailing slash)."""
    try:
        p = urlparse(url.strip())
    except ValueError:
        return url.strip().lower()
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
         if not k.lower().startswith("utm_") and k.lower() not in ("fbclid", "gclid", "ref", "source")]
    path = p.path.rstrip("/") or "/"
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    port = f":{p.port}" if p.port and p.port not in (80, 443) else ""
    return urlunparse((p.scheme.lower() or "https", host + port, path, "", urlencode(q), ""))


def origin_of(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


# ----------------------------------------------------------------------------- names
def name_tokens(name: str):
    """Significant lowercase alphanumeric tokens of a company name."""
    toks = re.findall(r"[a-z0-9]+", name.lower())
    sig = [t for t in toks if t not in STOPWORDS]
    return sig or toks


def compact_name(name: str) -> str:
    return "".join(name_tokens(name))


def norm_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def name_matches(a: str, b: str) -> bool:
    """Loose equality of two company names (case, punctuation, legal suffixes ignored)."""
    ta, tb = name_tokens(a), name_tokens(b)
    if not ta or not tb:
        return False
    ca, cb = "".join(ta), "".join(tb)
    return ca == cb or ca in cb or cb in ca


def domain_score(name: str, host_or_url: str) -> int:
    """How strongly a domain looks like the official domain of `name` (0-3)."""
    if is_non_official_domain(host_or_url):
        return 0
    label = domain_label(host_or_url)
    if not label:
        return 0
    label_c = re.sub(r"[^a-z0-9]", "", label)
    toks = name_tokens(name)
    if not toks:
        return 0
    comp = "".join(toks)
    if len(comp) >= 3 and (comp == label_c or comp in label_c):
        return 3
    if len(toks) >= 2 and toks[0] in label_c and toks[1][:4] in label_c[len(toks[0]) - 1:]:
        return 3
    if len(toks[0]) >= 4 and (label_c.startswith(toks[0]) or toks[0] in label_c):
        return 2
    if len(label_c) >= 3 and (comp.startswith(label_c) or label_c in comp):
        return 1
    return 0


# ----------------------------------------------------------------------------- dates
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MONTH_RE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"


def parse_date(text) -> Optional[date]:
    """Parse the first recognisable date in `text`. Numeric dd/mm/yyyy is read day-first (Bangladesh convention)."""
    if not text:
        return None
    s = clean_text(text)
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return _mk(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s,.\-/]+" + _MONTH_RE + r"[a-z]*[\s,.\-/]+(\d{4})\b", s, re.I)
    if m:
        return _mk(int(m.group(3)), _MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
    m = re.search(r"\b" + _MONTH_RE + r"[a-z]*\.?[\s,.\-/]+(\d{1,2})(?:st|nd|rd|th)?,?[\s,.\-/]+(\d{4})\b", s, re.I)
    if m:
        return _mk(int(m.group(3)), _MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
    m = re.search(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})\b", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if mo > 12 >= d:
            d, mo = mo, d
        return _mk(y, mo, d)
    return None


def _mk(y: int, m: int, d: int) -> Optional[date]:
    try:
        if 1990 <= y <= 2100:
            return date(y, m, d)
    except ValueError:
        pass
    return None


def fmt_date(d: Optional[date]) -> str:
    return d.isoformat() if d else ""
