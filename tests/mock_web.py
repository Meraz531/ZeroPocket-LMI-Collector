"""A tiny local 'internet' used by the tests: company sites, job boards, search engines, Wikipedia/Wikidata.

Every request URL is rewritten to http://127.0.0.1:PORT/<original-host><path>, so the application's real
domain-matching, robots.txt, sitemap and search-adapter code runs unchanged.
"""
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

ACME = "www.acmetech.com.bd"

ACME_HOME = """<html><head><title>AcmeTech Bangladesh | Software Solutions</title>
<meta name="description" content="AcmeTech Bangladesh Ltd builds banking and payment software for companies across Bangladesh.">
<meta property="og:site_name" content="AcmeTech Bangladesh Ltd">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Organization","name":"AcmeTech Bangladesh Ltd",
"description":"Software company in Dhaka building payment software.","address":{"@type":"PostalAddress",
"streetAddress":"House 12, Road 5, Gulshan","addressLocality":"Dhaka","addressCountry":"BD"}}</script></head>
<body><nav><a href="/">Home</a><a href="/about">About us</a><a href="/careers">Careers</a><a href="/contact">Contact</a></nav>
<h1>AcmeTech Bangladesh</h1><p>We build software in Dhaka, Bangladesh.</p>
<footer><a href="mailto:info@acmetech.com.bd">info@acmetech.com.bd</a> <a href="tel:+880255667788">+880 2 5566 7788</a>
<a href="https://www.facebook.com/acmetechbd">Facebook</a><a href="https://www.linkedin.com/company/acmetech-bd">LinkedIn</a>
<a href="https://www.facebook.com/sharer/sharer.php?u=x">Share</a></footer></body></html>"""

ACME_CONTACT = """<html><head><title>Contact - AcmeTech</title></head><body><h1>Contact</h1>
<p>Head Office: House 12, Road 5, Gulshan, Dhaka 1212, Bangladesh</p><p>Hotline: 16999</p>
<p>Phone: +880 2 5566 7788</p><p>Email: hr@acmetech.com.bd</p></body></html>"""

ACME_CAREERS = """<html><head><title>Careers - AcmeTech</title></head><body><h1>Careers at AcmeTech</h1>
<ul>
<li><a href="/careers/software-engineer">Software Engineer</a></li>
<li><a href="/careers/hr-executive">HR Executive</a></li>
<li><a href="/careers/old-intern">Summer Intern</a></li>
<li><a href="/careers/gone-job">Product Designer</a></li>
<li><a href="/careers/confidential-role">Confidential Role</a></li>
<li><a href="/careers/life-at-acme">Life at AcmeTech</a></li>
<li><a href="https://jobs.bdjobs.com/ads/12345">External board listing</a></li>
</ul></body></html>"""


def jobposting(title, valid, org="AcmeTech Bangladesh Ltd", loc="Dhaka", extra=""):
    return f"""<html><head><title>{title} - AcmeTech</title><script type="application/ld+json">
{{"@context":"https://schema.org/","@type":"JobPosting","title":"{title}","datePosted":"2026-11-01","validThrough":"{valid}",
"employmentType":"FULL_TIME","hiringOrganization":{{"@type":"Organization","name":"{org}","sameAs":"https://{ACME}"}},
"jobLocation":{{"@type":"Place","address":{{"@type":"PostalAddress","addressLocality":"{loc}","addressCountry":"BD"}}}},
"baseSalary":{{"@type":"MonetaryAmount","currency":"BDT","value":{{"@type":"QuantitativeValue","minValue":40000,"maxValue":60000,"unitText":"MONTH"}}}},
"description":"&lt;p&gt;Build payment services.&lt;/p&gt;&lt;h3&gt;Responsibilities&lt;/h3&gt;&lt;ul&gt;&lt;li&gt;Write code&lt;/li&gt;&lt;/ul&gt;&lt;h3&gt;Requirements&lt;/h3&gt;&lt;ul&gt;&lt;li&gt;BSc in CSE&lt;/li&gt;&lt;li&gt;At least 2 years of experience in Python&lt;/li&gt;&lt;/ul&gt;{extra}"}}
</script></head><body><h1>{title}</h1><p>Apply now.</p></body></html>"""


HR_PAGE = """<html><head><title>HR Executive | AcmeTech</title></head><body><main>
<h1>HR Executive</h1>
<p>Employment Status: Full Time</p><p>Job Location: Dhaka (Gulshan)</p><p>Department: Human Resources</p>
<p>Application Deadline: 31 Dec 2099</p><p>Salary: Negotiable</p>
<h3>Job Responsibilities</h3><ul><li>Manage recruitment</li><li>Maintain employee records</li></ul>
<h3>Educational Requirements</h3><ul><li>Bachelor degree in HRM</li></ul>
<h3>Experience Requirements</h3><ul><li>At least 3 years of experience in HR</li></ul>
<p>Apply now by sending your CV to hr@acmetech.com.bd</p></main></body></html>"""

LIFE_PAGE = "<html><head><title>Life at AcmeTech</title></head><body><main><h1>Life at AcmeTech</h1><p>" + "We love our team. " * 30 + "</p></main></body></html>"

SITEMAP = f"""<?xml version="1.0"?><urlset><url><loc>https://{ACME}/careers/software-engineer</loc></url>
<url><loc>https://{ACME}/jobs/data-analyst</loc></url><url><loc>https://{ACME}/blog/hello</loc></url></urlset>"""

BETA = "www.betasoft.com.bd"
BETA_HOME = """<html><head><title>BetaSoft Ltd - Software company in Dhaka</title>
<meta name="description" content="BetaSoft is a software development company in Dhaka, Bangladesh."></head>
<body><h1>BetaSoft</h1><p>Our office: Dhaka, Bangladesh. Contact us: <a href="mailto:hello@betasoft.com.bd">hello@betasoft.com.bd</a></p></body></html>"""
SHOP = "www.randomshop.com"
SHOP_HOME = "<html><head><title>Random Shop</title></head><body><h1>Random Shop</h1><p>Shoes for everyone in Texas.</p></body></html>"


def enc(u):
    return quote(u, safe="")


def bing_ck(u):
    return "https://www.bing.com/ck/a?!&&p=abc&u=a1" + base64.urlsafe_b64encode(u.encode()).decode().rstrip("=") + "&ntb=1"


ACME_HITS = [
    ("AcmeTech Bangladesh Ltd - Official Website", f"https://{ACME}/", "AcmeTech Bangladesh Ltd is a software company in Dhaka."),
    ("AcmeTech Bangladesh - Facebook", "https://www.facebook.com/acmetechbd", "AcmeTech page"),
    ("QA Engineer - AcmeTech Bangladesh Ltd | BDJobs", "https://jobs.bdjobs.com/ads/qa-engineer", "AcmeTech Bangladesh Ltd is hiring a QA Engineer"),
    ("AcmeTech expands - The Daily Star", "https://www.thedailystar.net/acmetech-news", "AcmeTech news"),
]
IND_HITS = [
    ("BetaSoft Ltd - Software company in Dhaka", f"https://{BETA}/", "Software development company in Bangladesh"),
    ("Random Shop - shoes", f"https://{SHOP}/", "software shoes"),
    ("Top software companies in Bangladesh - The Daily Star", "https://www.thedailystar.net/top-software", "list"),
    ("AcmeTech Bangladesh Ltd - Official Website", f"https://{ACME}/", "software company Dhaka"),
]


class State:
    def __init__(self):
        self.bing = "ok"      # ok | 403 | captcha
        self.ddg = "ok"       # ok | 403 | captcha
        self.mojeek = "ok"
        self.wiki = "ok"      # ok | 500
        self.requests = []
        self.acme_down = False


class Handler(BaseHTTPRequestHandler):
    state: State = None

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        form = parse_qs(self.rfile.read(n).decode())
        self._route(form)

    def do_GET(self):
        self._route({})

    def _hits(self, q):
        ql = q.lower()
        if "acmetech" in ql:
            return ACME_HITS
        if any(w in ql for w in ("software", "it company", "outsourcing", "it and software")):
            return IND_HITS
        return []

    def _route(self, form):
        u = urlparse(self.path)
        parts = u.path.lstrip("/").split("/", 1)
        host, path = parts[0], "/" + (parts[1] if len(parts) > 1 else "")
        qs = parse_qs(u.query)
        self.state.requests.append((host, path))
        if host == "www.bing.com":
            return self._bing(qs)
        if host == "html.duckduckgo.com":
            return self._ddg(form, lite=False)
        if host == "lite.duckduckgo.com":
            return self._ddg(form, lite=True)
        if host == "www.mojeek.com":
            return self._mojeek(qs)
        if host == "en.wikipedia.org":
            return self._wikipedia(qs)
        if host == "www.wikidata.org":
            return self._wikidata(qs)
        if host == ACME:
            return self._acme(path)
        if host == BETA:
            return self._send(200, BETA_HOME) if path == "/" else self._send(404, "nf")
        if host == SHOP:
            return self._send(200, SHOP_HOME) if path == "/" else self._send(404, "nf")
        if host == "jobs.bdjobs.com":
            return self._send(200, jobposting("QA Engineer", "2099-12-31"))
        self._send(404, "not found")

    # --- search engines
    def _bing(self, qs):
        st = self.state.bing
        if st == "403":
            return self._send(403, "Forbidden")
        if st == "captcha":
            return self._send(200, "<html><body>Our systems have detected unusual traffic. Please complete the captcha.</body></html>")
        q = qs.get("q", [""])[0]
        hits = self._hits(q)
        if qs.get("format") == ["rss"]:
            items = "".join(f"<item><title>{t}</title><link>{l}</link><description>{d}</description></item>" for t, l, d in hits)
            return self._send(200, f'<?xml version="1.0"?><rss version="2.0"><channel><title>Bing</title>{items}</channel></rss>',
                              "application/rss+xml")
        lis = "".join(f'<li class="b_algo"><h2><a href="{bing_ck(l)}">{t}</a></h2><div class="b_caption"><p>{d}</p></div></li>' for t, l, d in hits)
        self._send(200, f"<html><body><ol id='b_results'>{lis}</ol></body></html>")

    def _ddg(self, form, lite):
        st = self.state.ddg
        if st == "403":
            return self._send(403, "Forbidden")
        if st == "captcha":
            return self._send(200, "<html><body><div class='anomaly-modal'>Unfortunately, bots use DuckDuckGo too.</div></body></html>")
        hits = self._hits(form.get("q", [""])[0])
        if lite:
            rows = "".join(f'<tr><td><a class="result-link" href="//duckduckgo.com/l/?uddg={enc(l)}&rut=x">{t}</a></td></tr>'
                           f'<tr><td class="result-snippet">{d}</td></tr>' for t, l, d in hits)
            return self._send(200, f"<html><body><table>{rows}</table></body></html>")
        rs = "".join(f'<div class="result results_links"><h2><a class="result__a" href="//duckduckgo.com/l/?uddg={enc(l)}&rut=x">{t}</a></h2>'
                     f'<a class="result__snippet">{d}</a></div>' for t, l, d in hits)
        self._send(200, f"<html><body>{rs}</body></html>")

    def _mojeek(self, qs):
        if self.state.mojeek == "403":
            return self._send(403, "Forbidden")
        hits = self._hits(qs.get("q", [""])[0])
        lis = "".join(f'<li><h2><a class="title" href="{l}">{t}</a></h2><p class="s">{d}</p></li>' for t, l, d in hits)
        self._send(200, f'<html><body><ul class="results-standard">{lis}</ul></body></html>')

    # --- wikipedia / wikidata
    def _wikipedia(self, qs):
        if self.state.wiki == "500":
            return self._send(500, "boom")
        if qs.get("list") == ["search"]:
            term = qs.get("srsearch", [""])[0].lower()
            res = [{"title": "AcmeTech"}] if "software" in term else []
            return self._send(200, json.dumps({"query": {"search": res}}), "application/json")
        if qs.get("prop") == ["pageprops"]:
            return self._send(200, json.dumps({"query": {"pages": {"1": {"title": "AcmeTech", "pageprops": {"wikibase_item": "Q111"}}}}}),
                              "application/json")
        self._send(200, "{}", "application/json")

    def _wikidata(self, qs):
        ent = {"entities": {"Q111": {"labels": {"en": {"value": "AcmeTech Bangladesh Ltd"}},
                                     "descriptions": {"en": {"value": "Bangladeshi software company"}},
                                     "claims": {"P856": [{"mainsnak": {"datavalue": {"value": f"https://{ACME}/"}}}],
                                                "P17": [{"mainsnak": {"datavalue": {"value": {"id": "Q902"}}}}]}}}}
        self._send(200, json.dumps(ent), "application/json")

    # --- acme site
    def _acme(self, path):
        if self.state.acme_down:
            return self._send(503, "down")
        if path == "/robots.txt":
            return self._send(200, f"User-agent: *\nDisallow: /private/\nDisallow: /careers/confidential\nSitemap: https://{ACME}/sitemap.xml\n",
                              "text/plain")
        if path == "/sitemap.xml":
            return self._send(200, SITEMAP, "application/xml")
        pages = {"/": ACME_HOME, "/contact": ACME_CONTACT, "/careers": ACME_CAREERS,
                 "/careers/software-engineer": jobposting("Software Engineer", "2099-12-31"),
                 "/careers/old-intern": jobposting("Summer Intern", "2020-01-31"),
                 "/careers/hr-executive": HR_PAGE, "/careers/life-at-acme": LIFE_PAGE,
                 "/jobs/data-analyst": jobposting("Data Analyst", "2099-06-30", loc="Chattogram"),
                 "/about": "<html><head><title>About</title></head><body><h1>About</h1><p>Founded in Dhaka.</p></body></html>"}
        if path in pages:
            return self._send(200, pages[path])
        self._send(404, "not found")


class MockWeb:
    def __init__(self):
        self.state = State()
        Handler.state = self.state
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def rewrite(self, url: str) -> str:
        p = urlparse(url)
        q = f"?{p.query}" if p.query else ""
        return f"http://127.0.0.1:{self.port}/{p.netloc}{p.path or '/'}{q}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
