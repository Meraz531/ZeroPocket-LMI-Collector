import os, sys, unittest
from datetime import date
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lmi.util import parse_date, registrable_domain, domain_score, canonical_url, name_matches
from lmi.extract import (make_soup, extract_emails, extract_phones, extract_socials, find_label, expiry_status,
                         job_from_html, format_salary, sitemap_locs, find_careers_links, html_to_text)
from lmi.search import BingHTML, BingRSS, DuckDuckGoLite, Mojeek, _decode_bing_url
from lmi.http import looks_blocked
from tests.mock_web import bing_ck


class Units(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(parse_date("Deadline: 31 Dec 2099"), date(2099, 12, 31))
        self.assertEqual(parse_date("March 5, 2027"), date(2027, 3, 5))
        self.assertEqual(parse_date("25/12/2026"), date(2026, 12, 25))
        self.assertEqual(parse_date("2026-11-30T00:00"), date(2026, 11, 30))
        self.assertIsNone(parse_date("no date here"))
        self.assertIsNone(parse_date("31/02/2026"))

    def test_domains(self):
        self.assertEqual(registrable_domain("https://www.squarepharma.com.bd/x"), "squarepharma.com.bd")
        self.assertEqual(registrable_domain("careers.bkash.com"), "bkash.com")
        self.assertEqual(domain_score("BRAC Bank", "https://www.bracbank.com/"), 3)
        self.assertEqual(domain_score("Square Pharmaceuticals", "https://www.squarepharma.com.bd"), 3)
        self.assertEqual(domain_score("Grameenphone", "https://www.grameenphone.com"), 3)
        self.assertEqual(domain_score("bKash", "https://www.facebook.com/bkash"), 0)
        self.assertLess(domain_score("Square Pharmaceuticals", "https://squareup.com"), 3)
        self.assertEqual(canonical_url("https://www.X.com/a/?utm_source=z#f"), "https://x.com/a")
        self.assertTrue(name_matches("BRAC Bank Limited", "BRAC Bank Ltd."))

    def test_contacts(self):
        s = make_soup('<a href="mailto:Hr@Firm.com.bd?subject=x">m</a><a href="tel:+8801711000000">c</a>'
                      '<a href="https://twitter.com/firm">t</a><a href="https://twitter.com/intent/tweet?x">s</a>'
                      '<span data-cfemail="%s"></span>' % "6a0f020b1f2a1b0f1f180e04050b0e4b060a04")
        e, _ = extract_emails(s, "contact: sales@example.com", "firm.com.bd")
        self.assertEqual(e[0], "hr@firm.com.bd")
        self.assertNotIn("sales@example.com", e)
        ph, _ = extract_phones(s, "Phone: +880 2-9876543\nYear 2026-01-01 call")
        self.assertIn("+8801711000000", ph)
        self.assertEqual(list(extract_socials(s, "https://firm.com").items()), [("X/Twitter", "https://twitter.com/firm")])

    def test_labels_and_expiry(self):
        v, _ = find_label(["Deadline", "10 Jan 2020", "Salary: 20000"], ["deadline"])
        self.assertEqual(v, "10 Jan 2020")
        self.assertEqual(expiry_status(date(2020, 1, 1), "")[0], "Expired")
        self.assertEqual(expiry_status(None, "This position has been filled")[0], "Expired")
        self.assertEqual(expiry_status(None, "hello")[0], "Unknown")
        self.assertEqual(format_salary({"currency": "BDT", "value": {"minValue": 1, "maxValue": 2, "unitText": "MONTH"}}), "BDT 1-2 MONTH")
        self.assertEqual(format_salary(None), "")

    def test_not_a_job_page(self):
        s = make_soup("<html><body><h1>Careers</h1><p>Join us apply</p></body></html>")
        self.assertIsNone(job_from_html(s, "https://x.com/careers"))
        s = make_soup("<html><body><main><h1>About our Company</h1>" + "<p>text</p>" * 80 + "</main></body></html>")
        self.assertIsNone(job_from_html(s, "https://x.com/about"))

    def test_sitemap_and_links(self):
        idx, locs = sitemap_locs("<sitemapindex><sitemap><loc>https://a.com/s1.xml</loc></sitemap></sitemapindex>")
        self.assertTrue(idx and locs == ["https://a.com/s1.xml"])
        s = make_soup('<a href="/blog/careers-tips">Careers tips</a><a href="/careers">Careers</a><a href="https://facebook.com/x/jobs">Jobs</a>')
        links = find_careers_links(s, "https://a.com/")
        self.assertEqual(links[0][0], "https://a.com/careers")

    def test_search_parsers(self):
        u = "https://www.example.com.bd/path?a=1"
        self.assertEqual(_decode_bing_url(bing_ck(u)), u)
        self.assertEqual(len(BingHTML().parse(f'<li class="b_algo"><h2><a href="{bing_ck(u)}">Example co</a></h2></li>')), 1)
        self.assertEqual(BingRSS().parse("<rss><channel><item><title>T</title><link>https://a.com/</link></item></channel></rss>")[0].url, "https://a.com/")
        self.assertEqual(BingRSS().parse("not xml"), [])
        self.assertEqual(Mojeek().parse('<ul class="results-standard"><li><a class="title" href="https://m.com/">M</a></li></ul>')[0].url, "https://m.com/")
        # layout change -> generic fallback still finds external links
        self.assertEqual(DuckDuckGoLite().parse('<div><a href="https://z.com/page">A long enough title</a></div>')[0].url, "https://z.com/page")
        self.assertTrue(looks_blocked("Please complete the CAPTCHA"))

if __name__ == "__main__":
    unittest.main()
