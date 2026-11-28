"""Collection pipeline: Mode A (company) and Mode B (industry). Rule-based, no AI, all sources free."""
import json
import re
import traceback
from dataclasses import asdict, dataclass, field, fields
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from .config import (
    COMPANY_FIELDS, INDUSTRIES, JOB_BOARD_DOMAINS, JOB_FIELDS, NEEDS_REVIEW, REJECTED, VERIFIED,
)
from .db import Database, verification_rank
from .extract import (
    ATS_DOMAINS, company_description, company_name_from_page, evidence_str, extract_address, extract_emails,
    extract_phones, extract_socials, find_careers_links, find_job_links, find_jobpostings, find_orgs,
    html_to_text, is_ats, job_from_html, job_from_jsonld, make_soup, mentions_company, jsonld_blocks,
    sitemap_job_urls, sitemap_locs,
)
from .http import Control, FetchError, Fetcher, Page, Stopped
from .search import AllSourcesFailed, MultiSearch, SearchHit, SourceError, WikiDirectory, location_terms
from .util import (
    canonical_url, clean_text, compact_name, domain_score, host_of, is_non_official_domain, name_matches,
    name_tokens, norm_key, now_iso, origin_of, registrable_domain, same_site, snippet,
)


@dataclass
class Params:
    mode: str = "company"              # "company" | "industry"
    company: str = ""
    website: str = ""
    industry: str = ""
    location: str = "All Bangladesh"
    keywords: str = ""
    max_companies: int = 10
    max_jobs: int = 25
    include_expired: bool = True
    include_third_party: bool = True
    respect_robots: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Params":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})

    def title(self) -> str:
        if self.mode == "company":
            return f"Company: {self.company or self.website}"
        loc = "" if self.location.startswith("All") else f" / {self.location}"
        return f"Industry: {self.industry}{loc}"


@dataclass
class PageInfo:
    page: Page
    soup: object
    blocks: List[dict]
    lines: List[str]
    text: str


def parse_page(page: Page) -> PageInfo:
    soup = make_soup(page.text)
    blocks = jsonld_blocks(soup)
    text = html_to_text(make_soup(page.text))
    return PageInfo(page, soup, blocks, text.split("\n"), text)


@dataclass
class Candidate:
    name: str
    site: str
    description: str = ""
    source_url: str = ""
    via: str = ""
    trusted_site: bool = False   # website comes from Wikidata / the user (official by definition)


def normalize_url(u: str) -> str:
    u = (u or "").strip()
    if not u:
        return ""
    if not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    return u


def bd_signal(url: str, text: str) -> bool:
    if host_of(url).endswith(".bd"):
        return True
    return bool(re.search(r"banglade|\bdhaka\b|\bchattogram\b|\bchittagong\b", text[:60000], re.I))


def classify_industry(text: str) -> str:
    low = text.lower()
    best, best_n = "", 0
    for name, cfg in INDUSTRIES.items():
        n = sum(1 for k in cfg["keywords"] if k in low)
        if n > best_n:
            best, best_n = name, n
    return best if best_n >= 1 else ""


class Collector:
    def __init__(self, params: Params, db: Database, emit: Callable[[str, object], None],
                 control: Optional[Control] = None, fetcher: Optional[Fetcher] = None,
                 search: Optional[MultiSearch] = None, wiki: Optional[WikiDirectory] = None,
                 session_id: Optional[int] = None):
        self.p = params
        self.db = db
        self.emit = emit
        self.control = control or Control()
        self.fetcher = fetcher or Fetcher(self.control, respect_robots=params.respect_robots)
        self.fetcher.control = self.control
        self.search = search or MultiSearch(self.fetcher, on_result=self._search_result)
        if search is not None:
            search.on_result = self._search_result
        self.wiki = wiki or WikiDirectory(self.fetcher)
        self.sid = session_id or db.create_session(params.mode, params.title(), params.to_dict())
        self.company_recs: Dict[str, dict] = {}
        self.job_recs: Dict[str, dict] = {}
        self.seen_job_urls: set = set()
        self.stats = {"discovered": 0, "extracted": 0, "verified": 0, "duplicates": 0, "failed_sources": 0,
                      "expired": 0, "rejected": 0, "companies": 0, "jobs": 0}
        self.kw = [k.strip().lower() for k in re.split(r"[,;\n]", params.keywords) if k.strip()]
        self.errors: Dict[str, str] = {}
        if session_id:
            self._load_existing()

    # ------------------------------------------------------------------ plumbing
    def _load_existing(self):
        for r in self.db.get_records(self.sid, "company"):
            self.company_recs[r.pop("_key")] = r
        for r in self.db.get_records(self.sid, "job"):
            self.job_recs[r.pop("_key")] = r
            if r.get("source_url"):
                self.seen_job_urls.add(canonical_url(r["source_url"]))
        self._recount()

    def log(self, level: str, source: str, message: str, url: str = "", ok: Optional[bool] = None):
        self.db.log(self.sid, level, source, message, url, ok)
        if ok is False:
            self.stats["failed_sources"] += 1
            self.errors[source] = message
        self.emit("log", {"ts": now_iso(), "level": level, "source": source, "ok": ok, "url": url, "message": message})
        if ok is False:
            self.emit("stats", dict(self.stats))

    def _search_result(self, name: str, ok: bool, msg: str, query: str):
        self.log("info" if ok else "error", name, msg, ok=ok)

    def progress(self, text: str, value: Optional[float] = None):
        self.emit("progress", {"text": text, "value": value})

    def _recount(self):
        recs = list(self.company_recs.values()) + list(self.job_recs.values())
        self.stats["companies"] = sum(1 for r in self.company_recs.values() if r["verification_status"] != REJECTED)
        self.stats["jobs"] = sum(1 for r in self.job_recs.values() if r["verification_status"] != REJECTED)
        self.stats["extracted"] = self.stats["companies"] + self.stats["jobs"]
        self.stats["verified"] = sum(1 for r in recs if r["verification_status"] == VERIFIED)
        self.stats["rejected"] = sum(1 for r in recs if r["verification_status"] == REJECTED)
        self.stats["expired"] = sum(1 for r in self.job_recs.values() if r.get("expiry_status") == "Expired")
        self.emit("stats", dict(self.stats))

    def _store(self, kind: str, key: str, rec: dict):
        store = self.company_recs if kind == "company" else self.job_recs
        store[key] = rec
        self.db.upsert_record(self.sid, kind, key, rec)
        out = dict(rec)
        out["_key"] = key
        self.emit("record", (kind, out))
        self._recount()

    def _fetch(self, url: str, source: str, *, quiet: bool = False, **kw) -> Optional[Page]:
        """Fetch with full logging. Returns None on failure (never raises except Stopped)."""
        try:
            page = self.fetcher.get(url, **kw)
        except FetchError as exc:
            if exc.kind in ("network", "timeout", "blocked") or (exc.kind == "http" and exc.status >= 500):
                self.log("error", source, str(exc), url, ok=False)
            else:
                self.log("warn", source, str(exc), url, ok=None)
            self._last_fetch_error = exc
            return None
        self._last_fetch_error = None
        if not quiet:
            self.log("info", source, f"OK ({len(page.content)//1024} KB)", url, ok=True)
        return page

    # ------------------------------------------------------------------ entry point
    def run(self) -> str:
        status = "Completed"
        try:
            if self.p.mode == "company":
                self._run_company()
            else:
                self._run_industry()
        except Stopped:
            status = "Stopped"
            self.log("warn", "Collector", "Stopped by user. Records collected so far are saved; use Resume to continue.")
        except AllSourcesFailed as exc:
            status = "Failed"
            self.log("error", "Collector", str(exc))
        except Exception as exc:  # never crash the app
            status = "Error"
            self.log("error", "Collector", f"Unexpected error: {exc!r}")
            self.db.log(self.sid, "debug", "Collector", traceback.format_exc())
        self._recount()
        if status == "Completed" and self.stats["extracted"] == 0 and self.errors:
            status = "Failed"
        message = self._summary(status)
        self.db.update_session(self.sid, status=status, stats=self.stats, finished=True)
        self.emit("done", {"status": status, "message": message, "stats": dict(self.stats), "session_id": self.sid})
        return status

    def _summary(self, status: str) -> str:
        s = self.stats
        if s["extracted"] > 0:
            msg = (f"{status}: {s['companies']} company record(s), {s['jobs']} job record(s), {s['verified']} verified, "
                   f"{s['duplicates']} duplicate(s) skipped, {s['failed_sources']} failed source request(s).")
            if s["failed_sources"]:
                msg += " See the Logs and Analytics tabs for which sources failed."
            return msg
        problems = "; ".join(f"{k}: {v}" for k, v in list(self.errors.items())[:6])
        if problems:
            return (f"{status}: NO records were collected because sources failed - this does NOT mean there is no data. "
                    f"{problems}. Try again later, use a different internet connection, or enter the company's official "
                    f"website address directly.")
        if s["rejected"] > 0:
            return (f"{status}: nothing could be verified ({s['rejected']} rejected record(s)). Check the Logs tab, "
                    f"or enter the company's official website address directly.")
        return (f"{status}: the sources responded but no matching public records were found. Try a different spelling, "
                f"add the company's official website, a broader location, or fewer keyword filters.")

    # ------------------------------------------------------------------ search helpers
    def _search(self, query: str, want: int = 15) -> List[SearchHit]:
        self.control.checkpoint()
        try:
            hits = self.search.search(query, want)
        except AllSourcesFailed as exc:
            self.log("error", "Search", str(exc))
            return []
        return hits

    # ------------------------------------------------------------------ MODE A
    def _run_company(self):
        name = self.p.company.strip()
        site = normalize_url(self.p.website)
        if not name and not site:
            raise ValueError("Enter a company name or an official website.")
        self.progress("Resolving official website...", 0.05)
        home: Optional[PageInfo] = None
        hits: List[SearchHit] = []
        if site:
            home = self._load_home(site, name, require_name=bool(name), source="Company website (user supplied)")
            if home is None and name:
                self.log("warn", "Collector", "The supplied website could not be used; trying search instead.")
        if home is None and name:
            hits = self._company_hits(name)
            self.stats["discovered"] += len(hits)
            home = self._resolve_official(name, hits)
        if home is None:
            self._record_unresolved(name, hits, site)
            return
        self.process_company(name, home, hits, industry="", basis="", input_name=name,
                             trusted_site=bool(site) and same_site(site, home.page.final_url))

    def _company_hits(self, name: str) -> List[SearchHit]:
        hits: List[SearchHit] = []
        seen = set()
        for q in (f'"{name}" Bangladesh official website', f'"{name}" careers jobs Bangladesh'):
            for h in self._search(q, 15):
                k = canonical_url(h.url)
                if k not in seen:
                    seen.add(k)
                    hits.append(h)
        return hits

    def _resolve_official(self, name: str, hits: List[SearchHit]) -> Optional[PageInfo]:
        scored: Dict[str, Tuple[int, str]] = {}
        for h in hits:
            sc = domain_score(name, h.url)
            reg = registrable_domain(h.url)
            if sc >= 2 and (reg not in scored or scored[reg][0] < sc):
                scored[reg] = (sc, origin_of(h.url))
        for reg, (sc, origin) in sorted(scored.items(), key=lambda kv: -kv[1][0])[:3]:
            home = self._load_home(origin, name, require_name=True, source="Company website")
            if home is not None:
                return home
        self.progress("Search did not reveal a verifiable official website; trying domain guesses...", 0.15)
        for guess in self._domain_guesses(name):
            home = self._load_home(guess, name, require_name=True, source="Domain guess", quiet=True)
            if home is not None:
                self.log("info", "Domain guess", f"Official site found by domain guess: {guess}", guess, ok=True)
                return home
        return None

    @staticmethod
    def _domain_guesses(name: str) -> List[str]:
        toks = name_tokens(name)
        comp = "".join(toks)
        short = (toks[0] + toks[1][:4]) if len(toks) >= 2 else ""
        out = []
        for base in (comp, short):
            if len(base) >= 3:
                out += [f"https://{base}.com", f"https://{base}.com.bd", f"https://{base}.net", f"https://{base}.org"]
        seen, res = set(), []
        for u in out:
            if u not in seen:
                seen.add(u)
                res.append(u)
        return res[:6]

    def _load_home(self, url: str, name: str, *, require_name: bool, source: str, quiet: bool = False) -> Optional[PageInfo]:
        page = self._fetch(url, source, quiet=quiet)
        if page is None:
            return None
        info = parse_page(page)
        if require_name and name:
            toks = name_tokens(name)[:2]
            hay = re.sub(r"[^a-z0-9]", "", (info.text[:30000] + " " + (info.soup.title.get_text() if info.soup.title else "")).lower())
            if not all(re.sub(r"[^a-z0-9]", "", t)[:5] in hay for t in toks):
                self.log("warn", source, f"Rejected {url}: page does not mention '{name}'.", url)
                return None
        return info

    def _record_unresolved(self, name: str, hits: List[SearchHit], site: str):
        """Nothing verifiable. Keep a clearly-labelled record only if search snippets mention the company."""
        evid = [h for h in hits if mentions_company(h.title + " " + h.snippet, name)][:3]
        notes = "Official website could not be verified."
        if self.errors:
            notes += " Some sources failed: " + "; ".join(f"{k}: {snippet(v, 80)}" for k, v in list(self.errors.items())[:3])
        if not evid:
            rec = self._blank_company(name, name)
            rec.update(verification_status=REJECTED, verification_notes=notes, source_type="None",
                       evidence="No usable source found", website=site)
            self._store("company", "unresolved:" + norm_key(name), rec)
            self.log("warn", "Collector", f"No source could be verified for '{name}'. {notes}")
            return
        h = evid[0]
        rec = self._blank_company(name, name)
        rec.update(source_type="Search snippet only", source_url=h.url, verification_status=NEEDS_REVIEW,
                   evidence=evidence_str({"Search result title": h.title, "snippet": h.snippet, "engine": h.engine}),
                   verification_notes=notes + " Record is based only on a search-result snippet and is not verified.")
        self._store("company", "snippet:" + norm_key(name), rec)

    # ------------------------------------------------------------------ MODE B
    def _run_industry(self):
        ind = self.p.industry.strip()
        if not ind:
            raise ValueError("Choose or enter an industry.")
        cfg = INDUSTRIES.get(ind) or {"terms": [f"{ind} company Bangladesh", f"{ind} Bangladesh"], "keywords": [ind.lower()]}
        loc = location_terms(self.p.location)
        cands: Dict[str, Candidate] = {}
        job_hits: List[SearchHit] = []

        # Phase 1: Wikipedia/Wikidata - gives verified official websites
        self.progress("Discovering companies (Wikipedia/Wikidata)...", 0.02)
        for term in cfg["terms"][:3]:
            self.control.checkpoint()
            try:
                found = self.wiki.discover(term, 20)
                self.log("info", self.wiki.name, f"{len(found)} candidate(s) for: {term}", ok=True)
            except (SourceError, FetchError) as exc:
                self.log("error", self.wiki.name, str(exc), ok=False)
                continue
            for c in found:
                reg = registrable_domain(c.website)
                if reg and reg in cands:
                    self.stats["duplicates"] += 1
                elif reg and not is_non_official_domain(c.website):
                    cands[reg] = Candidate(c.name, origin_of(c.website), c.description, c.source_url, c.source, trusted_site=True)

        # Phase 2: search engines
        queries = list(cfg["terms"])
        if not self.p.location.startswith("All"):
            queries = [f"{t.replace('Bangladesh', '').strip()} {loc}" for t in cfg["terms"]]
        queries += [f"{ind} companies {loc}", f"{ind} careers jobs {loc}"]
        if self.p.include_third_party:
            queries.append(f"{ind} job vacancy circular {loc}")
        failed_all = 0
        for i, q in enumerate(queries):
            self.progress(f"Searching: {q}", 0.05 + 0.1 * i / max(1, len(queries)))
            hits = self._search(q, 20)
            if not hits:
                failed_all += 1
                if failed_all >= 3 and not cands:
                    break
                continue
            for h in hits:
                reg = registrable_domain(h.url)
                if reg in JOB_BOARD_DOMAINS:
                    job_hits.append(h)
                elif not is_non_official_domain(h.url):
                    if reg in cands:
                        self.stats["duplicates"] += 1
                    else:
                        cands[reg] = Candidate(self._title_to_name(h.title), origin_of(h.url), h.snippet, h.url, h.engine)
        self.stats["discovered"] += len(cands)
        self._recount()
        self.log("info", "Collector", f"{len(cands)} candidate company website(s) discovered for '{ind}'.")
        if not cands and not job_hits:
            return

        # Phase 3: process candidates
        done = sum(1 for r in self.company_recs.values() if r["verification_status"] != REJECTED)
        total = self.p.max_companies
        for reg, cand in list(cands.items()):
            if done >= total:
                break
            self.control.checkpoint()
            if self._company_complete(reg):
                self.stats["duplicates"] += 1
                self._recount()
                continue
            self.progress(f"Company {done + 1}/{total}: {cand.name}", min(0.98, 0.15 + 0.8 * done / max(1, total)))
            try:
                ok = self._process_candidate(cand, ind, cfg)
            except (Stopped, KeyboardInterrupt):
                raise
            except Exception as exc:
                self.log("error", "Collector", f"Skipped {cand.site}: {exc!r}", cand.site)
                self.db.log(self.sid, "debug", "Collector", traceback.format_exc())
                ok = False
            if ok:
                done += 1

        # Phase 4: companies discovered through job-board postings (third-party), resolved to their own sites
        if done < total and job_hits and self.p.include_third_party:
            done = self._companies_from_job_boards(job_hits[:8], ind, done, total)

    @staticmethod
    def _title_to_name(title: str) -> str:
        parts = [clean_text(p) for p in re.split(r"\s[|\u2013\u2014\-\u00b7:]\s", title) if clean_text(p)]
        return min(parts, key=len) if len(parts) > 1 else (parts[0] if parts else title)

    def _process_candidate(self, cand: Candidate, ind: str, cfg: dict) -> bool:
        page = self._fetch(cand.site, "Company website")
        if page is None:
            return False
        info = parse_page(page)
        if not cand.trusted_site and not bd_signal(page.final_url, info.text):
            self.log("info", "Collector", f"Skipped {cand.site}: no link to Bangladesh found on the page.", cand.site)
            return False
        kw_hit = any(k in (info.text[:20000] + " " + cand.description).lower() for k in cfg["keywords"])
        if not kw_hit and not cand.trusted_site:
            self.log("info", "Collector", f"Skipped {cand.site}: no '{ind}' keywords found on the homepage.", cand.site)
            return False
        basis = ("Search category '" + ind + "' + industry keywords found on official site (inferred)") if kw_hit else \
            ("Search category '" + ind + "' (inferred, not confirmed on site)")
        rec = self.process_company(cand.name, info, [], industry=ind, basis=basis, input_name="",
                                   trusted_site=cand.trusted_site, discovery=cand)
        return rec is not None and rec["verification_status"] != REJECTED

    def _companies_from_job_boards(self, hits: List[SearchHit], ind: str, done: int, total: int) -> int:
        for h in hits:
            if done >= total:
                break
            self.control.checkpoint()
            page = self._fetch(h.url, "Job board")
            if page is None:
                continue
            info = parse_page(page)
            for jp in find_jobpostings(info.blocks):
                org = clean_text((jp.get("hiringOrganization") or {}).get("name") if isinstance(jp.get("hiringOrganization"), dict)
                                 else jp.get("hiringOrganization") or "")
                if not org or any(name_matches(org, r.get("company_name", "")) for r in self.company_recs.values()):
                    continue
                self.stats["discovered"] += 1
                self.progress(f"Resolving employer from job board: {org}", None)
                hits2 = self._company_hits(org)
                home = self._resolve_official(org, hits2)
                if home is None:
                    continue
                rec = self.process_company(org, home, hits2, industry=ind,
                                           basis=f"Employer found in a job-board posting for '{ind}' search (inferred)",
                                           input_name="", trusted_site=False)
                if rec is not None and rec["verification_status"] != REJECTED:
                    done += 1
                if done >= total:
                    break
        return done

    # ------------------------------------------------------------------ company processing
    def _company_complete(self, key: str) -> bool:
        r = self.company_recs.get(key)
        return bool(r) and r["verification_status"] != REJECTED and r.get("_jobs_done", True)

    def _blank_company(self, name: str, input_name: str) -> dict:
        rec = {k: "" for k in COMPANY_FIELDS}
        rec.update(company_name=name, input_name=input_name, collected_at=now_iso(), jobs_found=0)
        return rec

    def process_company(self, name: str, home: PageInfo, hits: List[SearchHit], *, industry: str, basis: str,
                        input_name: str, trusted_site: bool, discovery: Optional[Candidate] = None) -> Optional[dict]:
        self.control.checkpoint()
        site_url = home.page.final_url or home.page.url
        reg = registrable_domain(site_url)
        ckey = reg or norm_key(name)
        if self._company_complete(ckey):
            self.stats["duplicates"] += 1
            self._recount()
            self.log("info", "Collector", f"Duplicate company skipped: {name} ({reg})")
            return self.company_recs[ckey]

        orgs = find_orgs(home.blocks)
        off_name, name_src = company_name_from_page(home.soup, orgs)
        desc, desc_src = company_description(home.soup, orgs)
        pages = [home]
        # contact / about pages
        extra_links = self._pick_info_pages(home)
        for label, url in extra_links:
            pg = self._fetch(url, "Company website")
            if pg is not None:
                pages.append(parse_page(pg))

        emails, email_ev, phones, phone_ev, address, addr_ev = [], "", [], "", "", ""
        socials: Dict[str, str] = {}
        for info in pages:
            if not emails:
                emails, email_ev = extract_emails(info.soup, info.text, reg)
            if not phones:
                phones, phone_ev = extract_phones(info.soup, info.text)
            if not address:
                address, addr_ev = extract_address(info.soup, info.lines, find_orgs(info.blocks))
            for k, v in extract_socials(info.soup, info.page.final_url).items():
                socials.setdefault(k, v)

        rec = self._blank_company(off_name or name, input_name)
        rec["website"] = f"{urlparse(site_url).scheme}://{urlparse(site_url).netloc}"
        rec["description"] = desc
        rec["location"] = address
        rec["public_email"] = "; ".join(emails)
        rec["public_phone"] = "; ".join(phones)
        rec["social_links"] = " | ".join(f"{k}: {v}" for k, v in socials.items())
        rec["source_url"] = site_url
        rec["source_type"] = "Official website"
        if industry:
            rec["industry"], rec["industry_basis"] = industry, basis
        else:
            inferred = classify_industry(" ".join([desc, home.soup.title.get_text() if home.soup.title else ""]))
            if inferred:
                rec["industry"], rec["industry_basis"] = inferred, "Keyword match on homepage title/description (inferred)"

        # location filter for companies: only exclude on explicit mismatch
        if self.p.mode == "industry" and not self.p.location.startswith("All") and address \
                and self.p.location.lower() not in address.lower():
            self.log("info", "Collector", f"Skipped {rec['company_name']}: office address does not mention {self.p.location}.", site_url)
            return None

        # careers + jobs
        careers_pages = self._find_careers(home, site_url)
        if careers_pages:
            rec["careers_page"] = careers_pages[0][0]
        ev = {"name": f"{off_name} ({name_src})" if off_name else "", "description": f"{desc_src}" if desc else "",
              "email": email_ev, "phone": phone_ev, "location": addr_ev,
              "social": "links found on official site pages" if socials else "",
              "careers page": f"{careers_pages[0][0]} (link text: '{careers_pages[0][1]}')" if careers_pages else ""}
        if discovery:
            ev["discovered via"] = f"{discovery.via} {discovery.source_url}"
        rec["evidence"] = evidence_str(ev)

        notes, missing = [], []
        bd_ok = bd_signal(site_url, home.text + " " + " ".join(i.text for i in pages[1:]))
        if not off_name:
            missing.append("official name not found on site (name taken from input/search)")
        elif name_src == "page <title>":
            missing.append("name was taken from the page title (weak evidence)")
        if not bd_ok:
            missing.append("no Bangladesh link found on site")
        is_official = trusted_site or domain_score(off_name or name, site_url) >= 2
        if not is_official:
            missing.append("domain does not clearly match the company name")
        rec["verification_status"] = VERIFIED if not missing else NEEDS_REVIEW
        notes.append("Official site fetched" + (f"; name from {name_src}" if off_name else ""))
        if trusted_site:
            notes.append("website supplied by user or Wikidata")
        rec["verification_notes"] = "; ".join(notes + (["Check: " + "; ".join(missing)] if missing else []))
        rec["_jobs_done"] = False
        self._store("company", ckey, rec)
        self.progress(f"Collecting vacancies for {rec['company_name']}...", None)
        self._collect_jobs(rec, ckey, home, careers_pages, hits)
        n = sum(1 for k, r in self.job_recs.items() if k.startswith(ckey + "|") and r["verification_status"] != REJECTED)
        rec["jobs_found"] = n
        rec["_jobs_done"] = True
        if n == 0:
            rec["verification_notes"] += ("; no vacancies extracted (careers page missing, empty, JavaScript-rendered, "
                                          "or hosted on a site that blocks automated access)")
        self._store("company", ckey, rec)
        return rec

    def _pick_info_pages(self, home: PageInfo) -> List[Tuple[str, str]]:
        picks: Dict[str, str] = {}
        from .extract import _abs_links  # local helper
        for url, text in _abs_links(home.soup, home.page.final_url):
            if not same_site(url, home.page.final_url):
                continue
            path = urlparse(url).path.lower()
            for label, pat in (("contact", r"contact"), ("about", r"about|who-we-are|company-profile")):
                if label not in picks and re.search(pat, path + " " + text.lower()) and len(text) < 40 and path.count("/") <= 3:
                    picks[label] = url
        return list(picks.items())

    def _find_careers(self, home: PageInfo, site_url: str) -> List[Tuple[str, str]]:
        found = find_careers_links(home.soup, home.page.final_url, limit=4)
        verified: List[Tuple[str, str]] = []
        for url, text in found:
            verified.append((url, text))
        if verified:
            return verified
        origin = origin_of(site_url)
        for path in ("/careers", "/career", "/jobs", "/join-us", "/careers/"):
            page = self._fetch(origin + path, "Company website", quiet=True)
            if page is not None and re.search(r"career|vacanc|opening|position|apply", page.text[:50000], re.I):
                return [(page.final_url, f"probed path {path}")]
        return []

    # ------------------------------------------------------------------ jobs
    def _collect_jobs(self, company: dict, ckey: str, home: PageInfo, careers: List[Tuple[str, str]],
                      hits: List[SearchHit]) -> int:
        site_url = home.page.final_url
        candidates: Dict[str, Tuple[str, str]] = {}
        count = 0

        def add_cand(url: str, text: str):
            k = canonical_url(url)
            if k not in candidates and k not in self.seen_job_urls:
                candidates[k] = (url, text)

        for cu, ctext in careers:
            self.control.checkpoint()
            page = self._fetch(cu, "Careers page")
            if page is None:
                continue
            info = parse_page(page)
            self.seen_job_urls.add(canonical_url(page.final_url))
            if find_jobpostings(info.blocks):
                count += self._jobs_from_page(info, company, ckey, official=True, anchor="")
            for u, t in find_job_links(info.soup, page.final_url):
                add_cand(u, t)
        # sitemap
        if len(candidates) < self.p.max_jobs:
            for u in self._sitemap_candidates(site_url):
                add_cand(u, "")
        self.stats["discovered"] += len(candidates)
        self._recount()
        tried = 0
        for k, (url, text) in list(candidates.items()):
            if count >= self.p.max_jobs or tried >= self.p.max_jobs * 2:
                break
            self.control.checkpoint()
            tried += 1
            self.seen_job_urls.add(k)
            official = same_site(url, site_url) or is_ats(url)
            page = self._fetch(url, "Careers page" if official else "Job board")
            if page is None:
                err = getattr(self, "_last_fetch_error", None)
                if err is not None and err.kind == "http" and err.status in (404, 410) and 4 <= len(text) <= 120:
                    self._store_removed_job(company, ckey, url, text, err.status)
                continue
            info = parse_page(page)
            count += self._jobs_from_page(info, company, ckey, official=official, anchor=text)
        # third-party
        if self.p.include_third_party and count < self.p.max_jobs:
            count += self._third_party_jobs(company, ckey, hits, self.p.max_jobs - count)
        return count

    def _sitemap_candidates(self, site_url: str, limit: int = 80) -> List[str]:
        origin = origin_of(site_url)
        try:
            robots = self.fetcher.robots_text(origin)
        except Exception:
            robots = ""
        maps = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots) or [origin + "/sitemap.xml", origin + "/sitemap_index.xml"]
        queue, fetched, urls = list(maps[:3]), 0, []
        while queue and fetched < 6 and len(urls) < limit:
            self.control.checkpoint()
            u = queue.pop(0)
            if not same_site(u, site_url):
                continue
            page = self._fetch(u, "Sitemap", quiet=True, accept_types=("xml", "text", "gzip", "html"))
            fetched += 1
            if page is None:
                continue
            is_index, locs = sitemap_locs(page.text)
            if is_index:
                pri = [l for l in locs if re.search(r"career|job|vacanc|post|page|opening", l, re.I)]
                queue = (pri + [l for l in locs if l not in pri])[:4] + queue
            else:
                urls += [x for x in sitemap_job_urls(locs) if same_site(x, site_url)]
        if urls:
            self.log("info", "Sitemap", f"{len(urls)} job-like URL(s) found in sitemap of {registrable_domain(site_url)}", ok=True)
        return urls[:limit]

    def _third_party_jobs(self, company: dict, ckey: str, hits: List[SearchHit], room: int) -> int:
        name = company["company_name"]
        qhits = list(hits)
        for h in self._search(f'"{name}" job vacancy circular Bangladesh', 10):
            qhits.append(h)
        count = 0
        seen = set()
        for h in qhits:
            if count >= min(room, 6):
                break
            reg = registrable_domain(h.url)
            if same_site(h.url, company["website"]) or reg in seen:
                continue
            if not (reg in JOB_BOARD_DOMAINS or re.search(r"job|career|vacanc|circular|recruit", h.url + h.title, re.I)):
                continue
            if not mentions_company(h.title + " " + h.snippet, name):
                continue
            k = canonical_url(h.url)
            if k in self.seen_job_urls:
                continue
            self.seen_job_urls.add(k)
            page = self._fetch(h.url, "Job board")
            if page is None:
                continue
            info = parse_page(page)
            if not mentions_company(info.text + " " + json.dumps(info.blocks)[:30000], name):
                continue
            seen.add(reg)
            count += self._jobs_from_page(info, company, ckey, official=False, anchor=h.title, require_org=name)
        return count

    def _jobs_from_page(self, info: PageInfo, company: dict, ckey: str, *, official: bool, anchor: str,
                        require_org: str = "") -> int:
        jobs: List[dict] = []
        for jp in find_jobpostings(info.blocks):
            j = job_from_jsonld(jp, info.page.final_url)
            if j:
                jobs.append(j)
        if not jobs:
            j = job_from_html(info.soup, info.page.final_url)
            if j:
                jobs.append(j)
        if not jobs:
            self.log("info", "Extractor", "No job posting recognised on page (not a vacancy detail page, or JavaScript-rendered).",
                     info.page.final_url)
            return 0
        n = 0
        for j in jobs:
            if require_org and j.get("company") and not name_matches(j["company"], require_org):
                self.log("info", "Extractor", f"Skipped posting by '{j['company']}' (expected {require_org}).", info.page.final_url)
                continue
            if self._finish_job(j, company, ckey, info.page.final_url, official):
                n += 1
        return n

    def _finish_job(self, j: dict, company: dict, ckey: str, page_url: str, official: bool) -> bool:
        title = j["designation"]
        if self.kw and not any(k in (title + " " + j.get("description", "")).lower() for k in self.kw):
            self.log("info", "Filter", f"Excluded by keyword filter: {title}", page_url)
            return False
        loc_f = "" if self.p.location.startswith("All") else self.p.location.lower()
        if loc_f and j.get("location") and loc_f not in j["location"].lower():
            self.log("info", "Filter", f"Excluded by location filter ({j['location']}): {title}", page_url)
            return False
        if j["expiry_status"] == "Expired" and not self.p.include_expired:
            self.log("info", "Filter", f"Expired job excluded: {title}", page_url)
            return False
        rec = {k: "" for k in JOB_FIELDS}
        rec.update({k: j.get(k, "") for k in JOB_FIELDS if k in j})
        rec["company"] = j.get("company") or company["company_name"]
        rec["industry"] = company.get("industry", "")
        rec["source_url"] = page_url
        rec["application_url"] = j.get("application_url") or page_url
        rec["collected_at"] = now_iso()
        rec["evidence"] = j["evidence"]
        rec["expiry_status"] = j["expiry_status"]
        notes = [j["expiry_note"]]
        ats = is_ats(page_url) and not same_site(page_url, company["website"])
        if official:
            rec["source_type"] = "Official careers portal (linked ATS)" if ats else "Official website"
            if j["structured"] and title and (j.get("description") or rec["application_url"]):
                rec["verification_status"] = VERIFIED
                notes.insert(0, "Structured JobPosting data on an official source")
            else:
                rec["verification_status"] = NEEDS_REVIEW
                notes.insert(0, "Extracted by text rules from an official page (no structured data) - check the source")
            if j.get("company") and not name_matches(j["company"], company["company_name"]):
                rec["verification_status"] = NEEDS_REVIEW
                notes.append(f"hiringOrganization '{j['company']}' differs from company name")
        else:
            rec["source_type"] = "Job board (third-party)" if registrable_domain(page_url) in JOB_BOARD_DOMAINS else "Third-party website"
            rec["verification_status"] = NEEDS_REVIEW
            notes.insert(0, "Third-party source - confirm on the company's official channels")
        rec["verification_notes"] = "; ".join(notes)
        jkey = f"{ckey}|{norm_key(title)}|{norm_key(rec['location'])}"
        if jkey in self.job_recs:
            old = self.job_recs[jkey]
            self.stats["duplicates"] += 1
            if verification_rank(rec["verification_status"]) > verification_rank(old["verification_status"]):
                self._store("job", jkey, rec)
                self.log("info", "Dedup", f"Duplicate replaced by a better-verified source: {title}", page_url)
            else:
                self._recount()
                self.log("info", "Dedup", f"Duplicate job skipped: {title}", page_url)
            return False
        self._store("job", jkey, rec)
        return True

    def _store_removed_job(self, company: dict, ckey: str, url: str, text: str, status: int):
        rec = {k: "" for k in JOB_FIELDS}
        rec.update(company=company["company_name"], designation=text, industry=company.get("industry", ""),
                   application_url=url, source_url=url, source_type="Official website", collected_at=now_iso(),
                   evidence=f"Link text on careers page: '{text}'; page returned HTTP {status}",
                   verification_status=REJECTED, verification_notes=f"Listing page no longer available (HTTP {status})",
                   expiry_status="Unavailable")
        self._store("job", f"{ckey}|gone|{canonical_url(url)}", rec)
