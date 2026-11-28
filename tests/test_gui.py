import os, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
try:
    import tkinter as tk
    _r = tk.Tk(); _r.destroy(); HAVE_DISPLAY = True
except Exception:
    HAVE_DISPLAY = False

from mock_web import MockWeb


@unittest.skipUnless(HAVE_DISPLAY, "no display available")
class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = MockWeb()

    @classmethod
    def tearDownClass(cls):
        cls.web.close()

    def setUp(self):
        import lmi.gui as gui
        from lmi.db import Database
        from lmi.http import Fetcher
        self.gui = gui        
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        web = self.web
        web.state.__init__()
        orig = gui.Collector

        def patched(params, db, emit, control=None, session_id=None):
            f = Fetcher(control, min_interval_site=0, min_interval_search=0, rewrite=web.rewrite)
            return orig(params, db, emit, control=control, fetcher=f, session_id=session_id)
        gui.Collector = patched
        self._orig = orig
        gui.messagebox.showinfo = lambda *a, **k: None
        gui.messagebox.showwarning = lambda *a, **k: self.warnings.append(a)
        gui.messagebox.askyesno = lambda *a, **k: True
        self.warnings = []
        self.app = gui.App(Database(os.path.join(self.tmp.name, "g.db")))

    def tearDown(self):
        self.gui.Collector = self._orig
        self.app.destroy()
        self.tmp.cleanup()

    def pump(self, cond, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            self.app.update()
            if cond():
                return True
            time.sleep(0.05)
        return False

    def test_company_run_and_export(self):
        a = self.app
        a.mode.set("company"); a._on_mode()
        a.company.set("AcmeTech")
        a.start()
        self.assertTrue(a.running)
        self.assertTrue(self.pump(lambda: not a.running))
        self.pump(lambda: False, 0.3)
        self.assertEqual(len(a.trees["company"].get_children()), 1)
        self.assertGreaterEqual(len(a.trees["job"].get_children()), 4)
        self.assertEqual(a.stat_vars["companies"].get(), "1")
        # detail view + status filter
        a.trees["job"].selection_set(a.trees["job"].get_children()[0])
        a._show_detail("job")
        self.assertIn("Designation:", a.detail.get("1.0", "end"))
        a.status_filter.set("Verified"); a._refill_all()
        shown = a.trees["job"].get_children()
        self.assertTrue(all(a.trees["job"].set(i, "verification_status") == "Verified" for i in shown))
        a.status_filter.set("All"); a._refill_all()
        # export
        out = os.path.join(self.tmp.name, "jobs.csv")
        self.gui.filedialog.asksaveasfilename = lambda **k: out
        a.export("job")
        self.assertTrue(os.path.getsize(out) > 200)
        # analytics + sessions
        a._refresh_analytics()
        self.assertTrue(a.src_tree.get_children())
        a._refresh_sessions()
        self.assertEqual(len(a.ses_tree.get_children()), 1)
        a.ses_tree.selection_set(a.ses_tree.get_children()[0])
        a._reset_views()
        a.open_session()
        self.assertGreaterEqual(len(a.trees["job"].get_children()), 4)

    def test_pause_stop_and_zero_result_warning(self):
        a = self.app
        a.mode.set("company"); a._on_mode()
        a.company.set("AcmeTech")
        a.start()
        a.pause_resume()
        self.assertTrue(a.control.paused)
        a.pause_resume()
        a.stop()
        self.assertTrue(self.pump(lambda: not a.running))
        # all search sources blocked -> the user must be warned, never a silent zero
        self.web.state.bing = self.web.state.ddg = self.web.state.mojeek = "403"
        a.company.set("NoSuchCorp"); a.start()
        self.assertTrue(self.pump(lambda: not a.running))
        self.pump(lambda: False, 0.3)
        self.assertTrue(self.warnings)
        self.assertIn("sources failed", self.warnings[-1][1])

    def test_validation_and_industry_mode(self):
        a = self.app
        a.mode.set("company"); a._on_mode(); a.company.set(""); a.website.set("")
        a.start(); self.assertFalse(a.running)
        a.mode.set("industry"); a._on_mode(); a.industry.set("IT and software"); a.max_companies.set(2); a.max_jobs.set(5)
        a.inc_third.set(False); a.start()
        self.assertTrue(self.pump(lambda: not a.running))
        self.pump(lambda: False, 0.3)
        self.assertGreaterEqual(len(a.trees["company"].get_children()), 1)

if __name__ == "__main__":
    unittest.main()
