"""Zero Pocket LMI Internet Collector - entry point.

Normal start: opens the desktop window.
    ZeroPocketLMICollector.exe --selftest --out result.txt   (headless checks used by the build pipeline)
"""
import os
import sys
import tempfile
import threading
import traceback


def _crash(text: str):
    try:
        from lmi.config import data_dir
        with open(data_dir() / "crash.log", "a", encoding="utf-8") as f:
            f.write(text + "\n")
    except Exception:
        pass


def selftest(out_path: str) -> int:
    lines, ok = [], True

    def step(name, fn):
        nonlocal ok
        try:
            detail = fn()
            lines.append(f"PASS  {name}" + (f" - {detail}" if detail else ""))
        except Exception:
            ok = False
            lines.append(f"FAIL  {name}\n{traceback.format_exc()}")

    tmp = tempfile.mkdtemp(prefix="zp_selftest_")
    os.environ["ZP_LMI_DATA_DIR"] = tmp

    def imports():
        import bs4, requests, certifi, sqlite3, tkinter  # noqa: F401
        import lmi.gui, lmi.pipeline, lmi.search, lmi.extract, lmi.db, lmi.http  # noqa: F401
        return f"requests {requests.__version__}, bs4 {bs4.__version__}"

    def tls_bundle():
        import certifi
        assert os.path.exists(certifi.where()), "CA bundle missing"
        return "CA bundle present"

    def extraction():
        from lmi.extract import jsonld_blocks, find_jobpostings, job_from_jsonld, make_soup
        html = ('<script type="application/ld+json">{"@type":"JobPosting","title":"Analyst","validThrough":"2099-01-01",'
                '"hiringOrganization":{"name":"X"},"description":"<p>Hi</p>"}</script>')
        jp = find_jobpostings(jsonld_blocks(make_soup(html)))
        j = job_from_jsonld(jp[0], "https://x.test/j")
        assert j["designation"] == "Analyst" and j["expiry_status"] == "Active"

    def database_and_csv():
        from lmi.db import Database, export_csv
        from lmi.config import JOB_FIELDS
        db = Database(os.path.join(tmp, "t.db"))
        sid = db.create_session("company", "t", {})
        db.upsert_record(sid, "job", "k", {"designation": "A", "verification_status": "Verified"})
        p = os.path.join(tmp, "x.csv")
        assert export_csv(db.get_records(sid, "job"), JOB_FIELDS, p) == 1
        assert open(p, encoding="utf-8-sig").read().startswith("company,designation")

    def search_parsers():
        from lmi.search import BingHTML, DuckDuckGoHTML
        h = BingHTML().parse('<li class="b_algo"><h2><a href="https://a.com.bd/">A Co</a></h2></li>')
        assert h and h[0].url == "https://a.com.bd/"
        d = DuckDuckGoHTML().parse('<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fb.com%2F">B</a>')
        assert d and d[0].url == "https://b.com/"

    def gui():
        from lmi.db import Database
        from lmi.gui import App
        app = App(Database(os.path.join(tmp, "g.db")))
        app.update_idletasks()
        app.update()
        app.destroy()

    for n, f in (("imports", imports), ("tls certificates", tls_bundle), ("extraction", extraction),
                 ("database + CSV export", database_and_csv), ("search parsers", search_parsers), ("GUI window", gui)):
        step(n, f)
    lines.append("SELFTEST " + ("OK" if ok else "FAILED"))
    text = "\n".join(lines)
    if out_path:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0 if ok else 1


def main():
    if "--selftest" in sys.argv:
        out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else ""
        sys.exit(selftest(out))
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    sys.excepthook = lambda *a: _crash("".join(traceback.format_exception(*a)))
    threading.excepthook = lambda a: _crash("".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))
    try:
        from lmi.gui import App
        App().mainloop()
    except Exception:
        _crash(traceback.format_exc())
        try:
            from tkinter import messagebox, Tk
            r = Tk(); r.withdraw()
            messagebox.showerror("Zero Pocket LMI Collector", "The application could not start.\nDetails were saved to crash.log in "
                                 "%LOCALAPPDATA%\\ZeroPocketLMI.")
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()
