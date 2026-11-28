"""Free search-source adapters with fallback. No API keys, no AI.

Adapters: Bing RSS, Bing HTML, DuckDuckGo HTML, DuckDuckGo Lite, Mojeek HTML.
Discovery source (not a search engine): Wikipedia search + Wikidata entities (official websites).
"""
import base64
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

from bs4 import BeautifulSoup

from .config import BD_LOCATIONS
from .http import FetchError, Fetcher, looks_blocked
from .util import clean_text, host_of, registrable_domain


class SourceError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


class AllSourcesFailed(Exception):
    pass


@dataclass
class SearchHit:
    title: str
    url: str
    snippet: str
    engine: str


@dataclass
class CompanyCandidate:
    name: str
    website: str
    description: str
    source_url: str
    source: str


ENGINE_HOSTS = ("bing.com", "duckduckgo.com", "mojeek.com", "microsoft.com", "yahoo.com", "google.com")


def _decode_bing_url(href: str) -> str:
    """Bing wraps results as https://www.bing.com/ck/a?...&u=a1<base64url>. Unwrap to the real URL."""
    try:
        p = urlparse(href)
        if p.hostname and p.hostname.endswith("bing.com") and p.path.startswith("/ck/"):
            u = parse_qs(p.query).get("u", [""])[0]
            if u.startswith("a1"):
                b = u[2:]
                b += "=" * (-len(b) % 4)
                return base64.urlsafe_b64decode(b).decode("utf-8", "replace")
    except Exception:
        pass
    return href


def _decode_ddg_url(href: str) -> str:
    if href.startswith("//"):
        href = "https:" + href
    try:
        p = urlparse(href)
        if p.hostname and p.hostname.endswith("duckduckgo.com") and p.path.startswith("/l/"):
            u = parse_qs(p.query).get("uddg", [""])[0]
            if u:
                return unquote(u)
    except Exception:
        pass
    return href


def _is_result_url(url: str) -> bool:
    if not url.startswith(("http://", "https://")):
        return False
    h = host_of(url)
    return bool(h) and not any(h == d or h.endswith("." + d) for d in ENGINE_HOSTS)


def _generic_links(soup: BeautifulSoup, engine: str) -> List[SearchHit]:
    """Layout-independent fallback: every external link with substantial anchor text."""
    hits, seen = [], set()
    for a in soup.find_all("a", href=True):
        url = _decode_ddg_url(_decode_bing_url(a["href"]))
        title = clean_text(a.get_text(" "))
        if not _is_result_url(url) or len(title) < 8 or url in seen:
            continue
        seen.add(url)
        hits.append(SearchHit(title, url, "", engine))
    return hits


class Adapter:
    name = "base"
    search = True  # use search-engine pacing

    def __init__(self, base_url: Optional[str] = None):
        self.base_url = base_url

    def url(self) -> str:
        raise NotImplementedError

    def fetch(self, fetcher: Fetcher, query: str):
        raise NotImplementedError

    def parse(self, text: str) -> List[SearchHit]:
        raise NotImplementedError

    def run(self, fetcher: Fetcher, query: str, limit: int) -> List[SearchHit]:
        try:
            page = self.fetch(fetcher, query)
        except FetchError as exc:
            kind = "blocked" if exc.kind == "blocked" else exc.kind
            raise SourceError(kind, str(exc))
        text = page.text
        if looks_blocked(text) and "<li class=\"b_algo\"" not in text and "result__a" not in text:
            raise SourceError("blocked", f"{self.name} returned a CAPTCHA / bot-check page (not bypassed).")
        hits = self.parse(text)
        return hits[:limit]


class BingRSS(Adapter):
    name = "Bing RSS"

    def url(self):
        return self.base_url or "https://www.bing.com/search"

    def fetch(self, fetcher, query):
        return fetcher.get(self.url(), search=True, params={"q": query, "format": "rss", "count": 30, "setmkt": "en-BD"},
                           headers={"Accept": "application/rss+xml,application/xml,text/xml,*/*"})

    def parse(self, text):
        hits = []
        try:
            root = ET.fromstring(text.encode("utf-8", "replace"))
        except ET.ParseError:
            return hits
        for item in root.iter("item"):
            link = clean_text(item.findtext("link"))
            if _is_result_url(link):
                hits.append(SearchHit(clean_text(item.findtext("title")), link,
                                      clean_text(BeautifulSoup(item.findtext("description") or "", "html.parser").get_text(" ")),
                                      self.name))
        return hits


class BingHTML(Adapter):
    name = "Bing HTML"

    def url(self):
        return self.base_url or "https://www.bing.com/search"

    def fetch(self, fetcher, query):
        return fetcher.get(self.url(), search=True, params={"q": query, "count": 30, "setmkt": "en-BD", "setlang": "en"})

    def parse(self, text):
        soup = BeautifulSoup(text, "html.parser")
        hits = []
        for li in soup.select("li.b_algo"):
            a = li.select_one("h2 a") or li.find("a", href=True)
            if not a or not a.get("href"):
                continue
            url = _decode_bing_url(a["href"])
            if not _is_result_url(url):
                continue
            cap = li.select_one(".b_caption p") or li.select_one("p")
            hits.append(SearchHit(clean_text(a.get_text(" ")), url, clean_text(cap.get_text(" ")) if cap else "", self.name))
        return hits or _generic_links(soup, self.name)


class DuckDuckGoHTML(Adapter):
    name = "DuckDuckGo HTML"

    def url(self):
        return self.base_url or "https://html.duckduckgo.com/html/"

    def fetch(self, fetcher, query):
        return fetcher.get(self.url(), search=True, data={"q": query, "kl": "bd-en"})

    def parse(self, text):
        soup = BeautifulSoup(text, "html.parser")
        hits = []
        for a in soup.select("a.result__a"):
            url = _decode_ddg_url(a.get("href", ""))
            if not _is_result_url(url):
                continue
            box = a.find_parent(class_=re.compile(r"result"))
            sn = box.select_one(".result__snippet") if box else None
            hits.append(SearchHit(clean_text(a.get_text(" ")), url, clean_text(sn.get_text(" ")) if sn else "", self.name))
        return hits or _generic_links(soup, self.name)


class DuckDuckGoLite(Adapter):
    name = "DuckDuckGo Lite"

    def url(self):
        return self.base_url or "https://lite.duckduckgo.com/lite/"

    def fetch(self, fetcher, query):
        return fetcher.get(self.url(), search=True, data={"q": query, "kl": "bd-en"})

    def parse(self, text):
        soup = BeautifulSoup(text, "html.parser")
        hits = []
        for a in soup.select("a.result-link"):
            url = _decode_ddg_url(a.get("href", ""))
            if not _is_result_url(url):
                continue
            sn = ""
            tr = a.find_parent("tr")
            if tr:
                nxt = tr.find_next_sibling("tr")
                cell = nxt.select_one("td.result-snippet") if nxt else None
                sn = clean_text(cell.get_text(" ")) if cell else ""
            hits.append(SearchHit(clean_text(a.get_text(" ")), url, sn, self.name))
        return hits or _generic_links(soup, self.name)


class Mojeek(Adapter):
    name = "Mojeek"

    def url(self):
        return self.base_url or "https://www.mojeek.com/search"

    def fetch(self, fetcher, query):
        return fetcher.get(self.url(), search=True, params={"q": query})

    def parse(self, text):
        soup = BeautifulSoup(text, "html.parser")
        hits = []
        for li in soup.select("ul.results-standard li"):
            a = li.select_one("a.title") or li.find("a", href=True)
            if not a or not _is_result_url(a.get("href", "")):
                continue
            p = li.select_one("p.s")
            hits.append(SearchHit(clean_text(a.get_text(" ")), a["href"], clean_text(p.get_text(" ")) if p else "", self.name))
        return hits or _generic_links(soup, self.name)


def default_adapters() -> List[Adapter]:
    return [BingRSS(), BingHTML(), DuckDuckGoHTML(), DuckDuckGoLite(), Mojeek()]


class MultiSearch:
    """Runs adapters in order with fallback. A blocked adapter is switched off for the rest of the session."""

    def __init__(self, fetcher: Fetcher, adapters: Optional[List[Adapter]] = None,
                 on_result: Optional[Callable[[str, bool, str, str], None]] = None):
        self.fetcher = fetcher
        self.adapters = adapters if adapters is not None else default_adapters()
        self.disabled: Dict[str, str] = {}
        self.on_result = on_result or (lambda name, ok, msg, url: None)
        self.last_errors: Dict[str, str] = {}

    def search(self, query: str, want: int = 20) -> List[SearchHit]:
        """Returns merged unique hits. Raises AllSourcesFailed if every adapter errored/was disabled."""
        merged: List[SearchHit] = []
        seen = set()
        errors, succeeded = {}, 0
        for ad in self.adapters:
            if len(merged) >= want:
                break
            if ad.name in self.disabled:
                errors[ad.name] = self.disabled[ad.name]
                continue
            try:
                hits = ad.run(self.fetcher, query, want)
            except SourceError as exc:
                errors[ad.name] = str(exc)
                self.last_errors[ad.name] = str(exc)
                self.on_result(ad.name, False, str(exc), query)
                if exc.kind == "blocked":
                    self.disabled[ad.name] = str(exc)
                continue
            succeeded += 1
            self.on_result(ad.name, True, f"{len(hits)} result(s) for: {query}", query)
            for h in hits:
                key = h.url.split("#")[0].rstrip("/").lower()
                if key not in seen:
                    seen.add(key)
                    merged.append(h)
        if succeeded == 0:
            detail = "; ".join(f"{k}: {v}" for k, v in errors.items()) or "no adapters configured"
            raise AllSourcesFailed(f"Every search source failed for '{query}'. {detail}")
        return merged[:want]


# ----------------------------------------------------------------------------- Wikipedia / Wikidata discovery
WIKI_API = "https://en.wikipedia.org/w/api.php"
WD_API = "https://www.wikidata.org/w/api.php"


class WikiDirectory:
    """Discovers companies and their official websites from Wikipedia search + Wikidata (free JSON APIs)."""
    name = "Wikipedia/Wikidata"

    def __init__(self, fetcher: Fetcher, wiki_api: str = WIKI_API, wd_api: str = WD_API):
        self.fetcher = fetcher
        self.wiki_api = wiki_api
        self.wd_api = wd_api

    def _json(self, url: str, params: dict) -> dict:
        page = self.fetcher.get(url, api=True, params=params, check_robots=False)
        try:
            return json.loads(page.text)
        except ValueError:
            raise SourceError("parse", f"{self.name}: response was not valid JSON")

    def discover(self, term: str, limit: int = 20) -> List[CompanyCandidate]:
        try:
            data = self._json(self.wiki_api, {"action": "query", "list": "search", "srsearch": term,
                                              "srlimit": min(limit, 40), "format": "json"})
            titles = [r["title"] for r in data.get("query", {}).get("search", [])]
            if not titles:
                return []
            props = self._json(self.wiki_api, {"action": "query", "prop": "pageprops", "ppprop": "wikibase_item",
                                               "titles": "|".join(titles[:40]), "redirects": 1, "format": "json"})
            qids = [p["pageprops"]["wikibase_item"] for p in props.get("query", {}).get("pages", {}).values()
                    if "pageprops" in p and "wikibase_item" in p["pageprops"]]
            if not qids:
                return []
            ents = self._json(self.wd_api, {"action": "wbgetentities", "ids": "|".join(qids[:40]),
                                            "props": "claims|labels|descriptions", "languages": "en", "format": "json"})
        except FetchError as exc:
            raise SourceError(exc.kind, str(exc))
        out = []
        for qid, ent in ents.get("entities", {}).items():
            claims = ent.get("claims", {})
            site = self._claim_str(claims, "P856")
            if not site:
                continue
            label = ent.get("labels", {}).get("en", {}).get("value", "")
            desc = ent.get("descriptions", {}).get("en", {}).get("value", "")
            in_bd = self._claim_qid(claims, "P17") == "Q902" or "banglade" in (desc + " " + label).lower()
            if not (label and in_bd):
                continue
            out.append(CompanyCandidate(label, site, desc, f"https://www.wikidata.org/wiki/{qid}", self.name))
        return out

    @staticmethod
    def _claim_str(claims: dict, pid: str) -> str:
        for c in claims.get(pid, []):
            v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
            if isinstance(v, str) and v.startswith("http"):
                return v
        return ""

    @staticmethod
    def _claim_qid(claims: dict, pid: str) -> str:
        for c in claims.get(pid, []):
            v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
            if isinstance(v, dict) and "id" in v:
                return v["id"]
        return ""


def location_terms(location: str) -> str:
    if not location or location == BD_LOCATIONS[0]:
        return "Bangladesh"
    return f"{location} Bangladesh"
