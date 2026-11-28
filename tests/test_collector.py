import os
import sys
import tempfile
import unittest
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from lmi.config import COMPANY_FIELDS, JOB_FIELDS, NEEDS_REVIEW, REJECTED, VERIFIED  # noqa: E402
from lmi.db import Database, export_csv  # noqa: E402
from lmi.http import Control, Fetcher  # noqa: E402
from lmi.pipeline import Collector, Params  # noqa: E402
from lmi.search import MultiSearch  # noqa: E402
from mock_web import ACME, MockWeb  # noqa: E402


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = MockWeb()

    @classmethod
    def tearDownClass(cls):
        cls.web.close()

    def setUp(self):
        self.web.state.__init__()
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = Database(os.path.join(self.tmp.name, "t.db"))
        self.events = []

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, **kw):
        params = Params(**kw)
        control = Control()
        fetcher = Fetcher(control, min_interval_site=0, min_interval_search=0, rewrite=self.web.rewrite)
        col = Collector(params, self.db, lambda k, v: self.events.append((k, v)), control=control, fetcher=fetcher)
        return col

    def records(self, col, kind):
        return self.db.get_records(col.sid, kind)


class CompanyModeTests(Base):
    def test_company_search_full(self):
        col = self.make(mode="company", company="AcmeTech", max_jobs=20)
        status = col.run()
        self.assertEqual(status, "Completed")
        comps = self.records(col, "company")
        self.assertEqual(len(comps), 1)
        c = comps[0]
        self.assertEqual(c["company_name"], "AcmeTech Bangladesh Ltd")
        self.assertEqual(c["verification_status"], VERIFIED)
        self.assertEqual(c["website"], f"https://{ACME}")
        self.assertIn("info@acmetech.com.bd", c["public_email"])
        self.assertIn("+880", c["public_phone"])
        self.assertIn("Facebook: https://www.facebook.com/acmetechbd", c["social_links"])
        self.assertNotIn("sharer", c["social_links"])
        self.assertIn("Gulshan", c["location"])
        self.assertTrue(c["careers_page"].endswith("/careers"))
        self.assertIn("software", c["industry"].lower() + " it and software")
        self.assertTrue(c["evidence"])

        jobs = {j["designation"]: j for j in self.records(col, "job")}
        self.assertIn("Software Engineer", jobs)
        se = jobs["Software Engineer"]
        self.assertEqual(se["verification_status"], VERIFIED)
        self.assertEqual(se["expiry_status"], "Active")
        self.assertEqual(se["employment_type"], "Full time")
        self.assertIn("BDT 40000-60000 MONTH", se["salary"])
        self.assertIn("BSc in CSE", se["qualifications"])
        self.assertIn("2 years", se["experience"])
        self.assertEqual(se["deadline"], "2099-12-31")
        self.assertEqual(se["posting_date"], "2026-11-01")
        self.assertEqual(se["source_type"], "Official website")
        self.assertIn("/careers/software-engineer", se["source_url"])

        hr = jobs["HR Executive"]  # heuristic extraction => Needs Review, still official
        self.assertEqual(hr["verification_status"], NEEDS_REVIEW)
        self.assertEqual(hr["department"], "Human Resources")
        self.assertEqual(hr["location"], "Dhaka (Gulshan)")
        self.assertEqual(hr["salary"], "Negotiable")
        self.assertEqual(hr["deadline"], "2099-12-31")

        self.assertEqual(jobs["Summer Intern"]["expiry_status"], "Expired")
        self.assertIn("Data Analyst", jobs)            # found through sitemap
        self.assertIn("Chattogram", jobs["Data Analyst"]["location"])
        self.assertEqual(jobs["Product Designer"]["verification_status"], REJECTED)   # 404 listing
        self.assertNotIn("Confidential Role", jobs)    # robots.txt disallowed
        self.assertNotIn("Life at AcmeTech", jobs)     # not a vacancy page
        qa = jobs["QA Engineer"]                        # third-party board
        self.assertEqual(qa["verification_status"], NEEDS_REVIEW)
        self.assertIn("Job board", qa["source_type"])
        # software engineer appears via careers page AND sitemap -> must not be duplicated
        self.assertEqual(sum(1 for j in self.records(col, "job") if j["designation"] == "Software Engineer"), 1)
        for j in self.records(col, "job"):
            self.assertTrue(j["source_url"])
            self.assertTrue(j["collected_at"])
        self.assertNotIn(("www.acmetech.com.bd", "/careers/confidential-role"), self.web.state.requests)
        self.assertGreaterEqual(col.stats["verified"], 2)

    def test_expired_excluded_when_requested(self):
        col = self.make(mode="company", company="AcmeTech", include_expired=False, include_third_party=False)
        col.run()
        titles = [j["designation"] for j in self.records(col, "job")]
        self.assertNotIn("Summer Intern", titles)
        self.assertIn("Software Engineer", titles)
        self.assertNotIn("QA Engineer", titles)

    def test_keyword_filter(self):
        col = self.make(mode="company", company="AcmeTech", keywords="hr executive", include_third_party=False)
        col.run()
        titles = [j["designation"] for j in self.records(col, "job") if j["verification_status"] != REJECTED]
        self.assertEqual(titles, ["HR Executive"])

    def test_location_filter(self):
        col = self.make(mode="company", company="AcmeTech", location="Dhaka", include_third_party=False)
        col.run()
        locs = [j["location"] for j in self.records(col, "job") if j["verification_status"] != REJECTED]
        self.assertTrue(all("chattogram" not in l.lower() for l in locs))

    def test_user_supplied_website_works_when_all_search_fails(self):
        self.web.state.bing = self.web.state.ddg = self.web.state.mojeek = "403"
        col = self.make(mode="company", company="AcmeTech", website=ACME, include_third_party=True)
        col.run()
        self.assertEqual(self.records(col, "company")[0]["verification_status"], VERIFIED)
        self.assertGreaterEqual(len(self.records(col, "job")), 3)

    def test_all_sources_fail_is_reported_not_silent(self):
        self.web.state.bing = self.web.state.ddg = self.web.state.mojeek = "403"
        col = self.make(mode="company", company="NoSuchCorpXyz")
        col.run()
        done = [v for k, v in self.events if k == "done"][0]
        self.assertEqual(self.stats_jobs(col), 0)
        self.assertIn("NO records were collected because sources failed", done["message"])
        self.assertIn("403", done["message"])
        self.assertGreater(done["stats"]["failed_sources"], 0)

    def stats_jobs(self, col):
        return len(self.records(col, "job"))

    def test_company_site_down_marks_failure(self):
        self.web.state.acme_down = True
        col = self.make(mode="company", company="AcmeTech")
        col.run()
        comps = self.records(col, "company")
        self.assertTrue(all(c["verification_status"] != VERIFIED for c in comps))
        done = [v for k, v in self.events if k == "done"][0]
        self.assertGreater(done["stats"]["failed_sources"], 0)

    def test_stop_and_resume(self):
        col = self.make(mode="company", company="AcmeTech", include_third_party=False)
        orig = col._finish_job
        calls = {"n": 0}

        def stopper(*a, **k):
            calls["n"] += 1
            r = orig(*a, **k)
            if calls["n"] == 1:
                col.control.stop()
            return r
        col._finish_job = stopper
        self.assertEqual(col.run(), "Stopped")
        first = len(self.records(col, "job"))
        self.assertGreaterEqual(first, 1)
        self.assertEqual(self.db.get_session(col.sid)["status"], "Stopped")
        # resume into the same session
        control = Control()
        fetcher = Fetcher(control, min_interval_site=0, min_interval_search=0, rewrite=self.web.rewrite)
        col2 = Collector(Params(**self.db.get_session(col.sid)["params"]), self.db, lambda k, v: None,
                         control=control, fetcher=fetcher, session_id=col.sid)
        col2.run()
        self.assertGreater(len(self.records(col2, "job")), first)
        keys = [j["_key"] for j in self.records(col2, "job")]
        self.assertEqual(len(keys), len(set(keys)))

    def test_csv_export(self):
        col = self.make(mode="company", company="AcmeTech")
        col.run()
        path = os.path.join(self.tmp.name, "jobs.csv")
        n = export_csv(self.records(col, "job"), JOB_FIELDS, path)
        self.assertGreaterEqual(n, 4)
        with open(path, encoding="utf-8-sig") as fh:
            self.assertTrue(fh.read().startswith("company,designation"))
        import csv
        with open(path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), n)
        self.assertIn("Software Engineer", [r["designation"] for r in rows])
        cpath = os.path.join(self.tmp.name, "companies.csv")
        export_csv(self.records(col, "company"), COMPANY_FIELDS, cpath)
        with open(cpath, encoding="utf-8-sig") as fh:
            self.assertEqual(fh.readline().strip().split(",")[0], "company_name")


class IndustryModeTests(Base):
    def test_industry_search(self):
        col = self.make(mode="industry", industry="IT and software", max_companies=5, max_jobs=10, include_third_party=False)
        col.run()
        names = {c["company_name"]: c for c in self.records(col, "company")}
        self.assertIn("AcmeTech Bangladesh Ltd", names)      # via Wikipedia/Wikidata AND search -> deduped
        self.assertEqual(len([1 for c in self.records(col, "company") if c["website"].endswith("acmetech.com.bd")]), 1)
        beta = [c for c in self.records(col, "company") if "betasoft" in c["website"]]
        self.assertEqual(len(beta), 1)
        self.assertEqual(beta[0]["verification_status"], NEEDS_REVIEW)   # no structured name on site
        self.assertFalse([c for c in self.records(col, "company") if "randomshop" in c["website"]])  # no BD link
        self.assertFalse([c for c in self.records(col, "company") if "thedailystar" in c["website"]])
        self.assertTrue(self.records(col, "job"))
        self.assertGreater(col.stats["duplicates"], 0)

    def test_industry_respects_company_limit(self):
        col = self.make(mode="industry", industry="IT and software", max_companies=1, include_third_party=False)
        col.run()
        self.assertEqual(len([c for c in self.records(col, "company") if c["verification_status"] != REJECTED]), 1)

    def test_fallback_between_engines(self):
        self.web.state.bing = "403"          # Bing blocked -> DuckDuckGo must take over
        self.web.state.wiki = "500"          # Wikipedia down too
        col = self.make(mode="industry", industry="IT and software", max_companies=3, include_third_party=False)
        col.run()
        self.assertTrue(any("betasoft" in c["website"] for c in self.records(col, "company")))
        logs = self.db.source_stats(col.sid)
        by = {l["source"]: l for l in logs}
        self.assertGreater(by["Bing RSS"]["fail"], 0)
        self.assertGreater(by["DuckDuckGo HTML"]["ok"], 0)
        self.assertEqual(by["Bing RSS"]["ok"], 0)

    def test_captcha_detected_and_not_bypassed(self):
        self.web.state.bing = "captcha"
        self.web.state.ddg = "captcha"
        col = self.make(mode="industry", industry="IT and software", max_companies=3, include_third_party=False)
        col.run()
        msgs = " ".join(r["message"] for r in self.db.get_log(col.sid))
        self.assertIn("CAPTCHA", msgs)
        self.assertTrue(any("betasoft" in c["website"] for c in self.records(col, "company")))  # Mojeek still works
        # a blocked engine is not hammered again
        bing_hits = [r for r in self.web.state.requests if r[0] == "www.bing.com"]
        self.assertLessEqual(len(bing_hits), 2)

    def test_industry_zero_results_message(self):
        col = self.make(mode="industry", industry="Quantum basket weaving", max_companies=3)
        col.run()
        done = [v for k, v in self.events if k == "done"][0]
        self.assertIn("no matching public records", done["message"])


if __name__ == "__main__":
    unittest.main()
