"""Polite HTTP layer: robots.txt, per-host rate limiting, size caps, block detection, pause/stop control."""
import gzip
import re
import threading
import time
import urllib.robotparser
from dataclasses import dataclass, field
from typing import Callable, Dict, Optional, Tuple
from urllib.parse import urlparse

import requests

from .config import (
    API_USER_AGENT, MAX_BODY_BYTES, MAX_CRAWL_DELAY, MIN_INTERVAL_SEARCH, MIN_INTERVAL_SITE,
    REQUEST_TIMEOUT, ROBOTS_AGENT, USER_AGENT,
)


class Stopped(Exception):
    """Raised inside the worker when the user pressed Stop."""


class FetchError(Exception):
    """A fetch failed. kind: blocked | robots | http | network | timeout | size | type"""

    def __init__(self, kind: str, message: str, status: int = 0):
        super().__init__(message)
        self.kind = kind
        self.status = status


class Control:
    """Pause / stop flags shared between the GUI thread and the worker thread."""

    def __init__(self):
        self._stop = threading.Event()
        self._pause = threading.Event()

    def stop(self):
        self._stop.set()

    def pause(self):
        self._pause.set()

    def resume(self):
        self._pause.clear()

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    @property
    def paused(self) -> bool:
        return self._pause.is_set()

    def checkpoint(self):
        while self._pause.is_set() and not self._stop.is_set():
            time.sleep(0.2)
        if self._stop.is_set():
            raise Stopped()

    def sleep(self, seconds: float):
        """Interruptible sleep."""
        end = time.time() + seconds
        while time.time() < end:
            self.checkpoint()
            time.sleep(min(0.2, max(0.0, end - time.time())))


@dataclass
class Page:
    url: str
    final_url: str
    status: int
    content: bytes
    content_type: str
    encoding: Optional[str] = None
    _text: Optional[str] = field(default=None, repr=False)

    @property
    def text(self) -> str:
        if self._text is None:
            raw = self.content
            if raw[:2] == b"\x1f\x8b":
                try:
                    raw = gzip.decompress(raw)
                except OSError:
                    pass
            enc = self.encoding or "utf-8"
            try:
                self._text = raw.decode(enc, errors="replace")
            except LookupError:
                self._text = raw.decode("utf-8", errors="replace")
        return self._text


BLOCK_MARKERS = (
    "captcha", "unusual traffic", "are you a robot", "verify you are human", "detected unusual",
    "anomaly-modal", "bots use duckduckgo", "access denied", "request blocked", "attention required",
)


class Fetcher:
    def __init__(self, control: Optional[Control] = None, min_interval_site: float = MIN_INTERVAL_SITE,
                 min_interval_search: float = MIN_INTERVAL_SEARCH, respect_robots: bool = True,
                 rewrite: Optional[Callable[[str], str]] = None):
        self.control = control or Control()
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.5",
            "Accept-Language": "en-US,en;q=0.9,bn;q=0.6",
        })
        self.min_interval_site = min_interval_site
        self.min_interval_search = min_interval_search
        self.respect_robots = respect_robots
        self.rewrite = rewrite            # test hook only
        self._last: Dict[str, float] = {}
        self._robots: Dict[str, Tuple[Optional[urllib.robotparser.RobotFileParser], str, float]] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ robots.txt
    def _load_robots(self, origin: str):
        """Returns (parser or None, mode, crawl_delay). mode: ok | allow_all | disallow_all"""
        if origin in self._robots:
            return self._robots[origin]
        result = (None, "allow_all", 0.0)
        try:
            self._wait_turn(origin, self.min_interval_site)
            url = origin + "/robots.txt"
            r = self.session.get(self.rewrite(url) if self.rewrite else url, timeout=8,
                                 headers={"User-Agent": USER_AGENT}, allow_redirects=True)
            if r.status_code == 200 and "html" not in r.headers.get("Content-Type", "").lower():
                rp = urllib.robotparser.RobotFileParser()
                rp.parse(r.text.splitlines())
                delay = rp.crawl_delay(ROBOTS_AGENT) or rp.crawl_delay("*") or 0.0
                result = (rp, "ok", min(float(delay), MAX_CRAWL_DELAY))
            elif r.status_code >= 500:
                result = (None, "disallow_all", 0.0)   # RFC 9309: server errors -> assume disallowed
        except requests.RequestException:
            result = (None, "allow_all", 0.0)
        self._robots[origin] = result
        return result

    def robots_text(self, origin: str) -> str:
        """Raw robots.txt (used only to discover Sitemap: lines)."""
        try:
            url = origin + "/robots.txt"
            r = self.session.get(self.rewrite(url) if self.rewrite else url, timeout=8)
            if r.status_code == 200:
                return r.text
        except requests.RequestException:
            pass
        return ""

    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        p = urlparse(url)
        origin = f"{p.scheme}://{p.netloc}"
        rp, mode, _ = self._load_robots(origin)
        if mode == "disallow_all":
            return False
        if rp is None:
            return True
        return rp.can_fetch(ROBOTS_AGENT, url)

    # ------------------------------------------------------------------ pacing
    def _wait_turn(self, key: str, interval: float):
        with self._lock:
            now = time.time()
            wait = self._last.get(key, 0.0) + interval - now
            self._last[key] = max(now, self._last.get(key, 0.0) + interval)
        if wait > 0:
            self.control.sleep(wait)

    # ------------------------------------------------------------------ GET / POST
    def get(self, url: str, *, search: bool = False, api: bool = False, check_robots: bool = True,
            data: Optional[dict] = None, params: Optional[dict] = None, accept_types: Tuple[str, ...] = (),
            headers: Optional[dict] = None) -> Page:
        self.control.checkpoint()
        p = urlparse(url)
        if p.scheme not in ("http", "https"):
            raise FetchError("type", f"Unsupported URL scheme: {url}")
        origin = f"{p.scheme}://{p.netloc}"
        interval = self.min_interval_search if search else self.min_interval_site
        if check_robots and not search and not api:
            if not self.allowed(url):
                if self._load_robots(origin)[1] == "disallow_all":
                    raise FetchError("http", f"Site returned a server error for robots.txt, so it was skipped to be safe: {url}", 503)
                raise FetchError("robots", f"Blocked by robots.txt: {url}")
            _, _, delay = self._load_robots(origin)
            interval = max(interval, delay)
        self._wait_turn(p.netloc, interval)
        real = self.rewrite(url) if self.rewrite else url
        hdrs = {"User-Agent": API_USER_AGENT} if api else {}
        if headers:
            hdrs.update(headers)
        last_err: Optional[FetchError] = None
        for attempt in range(2):
            self.control.checkpoint()
            try:
                if data is not None:
                    resp = self.session.post(real, data=data, headers=hdrs, timeout=REQUEST_TIMEOUT, stream=True)
                else:
                    resp = self.session.get(real, params=params, headers=hdrs, timeout=REQUEST_TIMEOUT, stream=True)
            except requests.Timeout:
                last_err = FetchError("timeout", f"Timed out after {REQUEST_TIMEOUT}s: {url}")
                self.control.sleep(1.5)
                continue
            except requests.ConnectionError as exc:
                raise FetchError("network", f"Connection failed ({type(exc).__name__}): {url}")
            except requests.RequestException as exc:
                raise FetchError("network", f"Request error ({type(exc).__name__}): {url}")
            try:
                status = resp.status_code
                if status in (401, 403, 429, 451):
                    raise FetchError("blocked", f"HTTP {status} - the site refused automated access: {url}", status)
                if status >= 500:
                    last_err = FetchError("http", f"HTTP {status} server error: {url}", status)
                    self.control.sleep(2.0)
                    continue
                if status >= 400:
                    raise FetchError("http", f"HTTP {status}: {url}", status)
                ctype = resp.headers.get("Content-Type", "").lower()
                if accept_types and not any(t in ctype for t in accept_types) and "octet-stream" not in ctype \
                        and not real.lower().endswith((".gz", ".xml")):
                    raise FetchError("type", f"Unexpected content type '{ctype}': {url}", status)
                body = bytearray()
                for chunk in resp.iter_content(65536):
                    body.extend(chunk)
                    if len(body) > MAX_BODY_BYTES:
                        break
                enc = _detect_encoding(ctype, bytes(body))
                return Page(url=url, final_url=resp.url if not self.rewrite else url, status=status,
                            content=bytes(body), content_type=ctype, encoding=enc)
            finally:
                resp.close()
        raise last_err or FetchError("network", f"Failed: {url}")


def _detect_encoding(ctype: str, body: bytes) -> str:
    """Charset from the Content-Type header, then <meta charset>, then UTF-8 (falling back to cp1252)."""
    m = re.search(r"charset=([\w\-]+)", ctype)
    if m:
        return m.group(1)
    m = re.search(rb"<meta[^>]+charset=[\"']?\s*([\w\-]+)", body[:4096], re.I)
    if m:
        return m.group(1).decode("ascii", "ignore")
    try:
        body.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        return "cp1252"


def looks_blocked(text: str) -> bool:
    low = text[:6000].lower()
    return any(m in low for m in BLOCK_MARKERS)
