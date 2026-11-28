"""Tkinter desktop GUI. All collection runs in a background thread; the GUI only reads a queue."""
import os
import queue
import sys
import threading
import tkinter as tk
import traceback
import webbrowser
from tkinter import filedialog, messagebox, ttk

from . import APP_NAME, __version__
from .config import (
    BD_LOCATIONS, COMPANY_FIELDS, INDUSTRIES, JOB_FIELDS, NEEDS_REVIEW, REJECTED, VERIFIED, data_dir, resource_path,
)
from .db import Database, export_csv
from .http import Control
from .pipeline import Collector, Params

NAVY, ACCENT, LIGHT = "#12263f", "#0a8f6a", "#f3f6fa"
STATUS_FILTERS = ["Active (Verified + Needs Review)", "Verified", "Needs Review", "Failed/Rejected", "All"]
COMPANY_COLS = [("company_name", "Company", 190), ("industry", "Industry", 120), ("location", "Location", 190),
                ("website", "Website", 190), ("public_email", "Email", 150), ("public_phone", "Phone", 110),
                ("jobs_found", "Jobs", 50), ("verification_status", "Status", 100)]
JOB_COLS = [("company", "Company", 150), ("designation", "Designation", 230), ("location", "Location", 130),
            ("employment_type", "Type", 80), ("deadline", "Deadline", 90), ("expiry_status", "Expiry", 75),
            ("verification_status", "Status", 100), ("source_type", "Source", 150)]
STAT_LABELS = [("discovered", "Discovered"), ("extracted", "Extracted"), ("verified", "Verified"),
               ("duplicates", "Duplicates"), ("failed_sources", "Failed sources"), ("companies", "Companies"),
               ("jobs", "Jobs"), ("expired", "Expired jobs")]


def pretty(field: str) -> str:
    return field.replace("_", " ").capitalize()


def open_url(url: str):
    if url and url.lower().startswith(("http://", "https://")):
        webbrowser.open(url)
    else:
        messagebox.showinfo("No link", "This record has no web address to open.")


class App(tk.Tk):
    def __init__(self, db: Database = None):
        super().__init__()
        self.title(f"{APP_NAME}  v{__version__}")
        self.geometry("1360x840")
        self.minsize(1120, 700)
        self.configure(bg=LIGHT)
        try:
            self.iconbitmap(str(resource_path("assets/zeropocket.ico")))
        except Exception:
            pass
        self.db = db or Database()
        self.events: "queue.Queue" = queue.Queue()
        self.control = None
        self.thread = None
        self.running = False
        self.session_id = None
        self.records = {"company": {}, "job": {}}
        self.iid_of = {"company": {}, "job": {}}
        self.key_of = {"company": {}, "job": {}}
        self._counter = 0
        self.report_callback_exception = self._on_tk_error
        self._style()
        self._build_header()
        body = ttk.Frame(self, padding=(10, 8, 10, 0))
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        self._build_controls(body)
        self._build_tabs(body)
        self._build_footer()
        self._on_mode()
        self._refresh_sessions()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_id = self.after(150, self._poll)

    # ------------------------------------------------------------------ styling / layout
    def _style(self):
        st = ttk.Style(self)
        for theme in ("vista", "clam"):
            if theme in st.theme_names():
                st.theme_use(theme)
                break
        base = ("Segoe UI", 10)
        self.option_add("*Font", base)
        st.configure("TFrame", background=LIGHT)
        st.configure("TLabel", background=LIGHT)
        st.configure("TLabelframe", background=LIGHT)
        st.configure("TLabelframe.Label", background=LIGHT, font=("Segoe UI", 10, "bold"))
        st.configure("TCheckbutton", background=LIGHT)
        st.configure("TRadiobutton", background=LIGHT)
        st.configure("Treeview", rowheight=24)
        st.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
        st.configure("Start.TButton", font=("Segoe UI", 10, "bold"))
        st.configure("Stat.TLabel", font=("Segoe UI", 15, "bold"), foreground=NAVY)
        st.configure("StatCap.TLabel", font=("Segoe UI", 8), foreground="#52606d")

    def _build_header(self):
        h = tk.Frame(self, bg=NAVY, height=54)
        h.pack(fill="x")
        tk.Label(h, text="Zero Pocket", bg=NAVY, fg="white", font=("Segoe UI", 17, "bold")).pack(side="left", padx=(16, 6), pady=8)
        tk.Label(h, text="LMI Internet Collector  -  Bangladesh labour market data, free and AI-free", bg=NAVY,
                 fg="#b8c7d9", font=("Segoe UI", 10)).pack(side="left", pady=8)

    def _build_controls(self, parent):
        left = ttk.Frame(parent, width=330)
        left.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        left.grid_propagate(False)
        box = ttk.LabelFrame(left, text="Search", padding=10)
        box.pack(fill="x")
        self.mode = tk.StringVar(value="company")
        ttk.Radiobutton(box, text="Company Search", variable=self.mode, value="company", command=self._on_mode).grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(box, text="Industry Search", variable=self.mode, value="industry", command=self._on_mode).grid(row=0, column=1, sticky="w", padx=8)
        box.columnconfigure(0, weight=1)
        box.columnconfigure(1, weight=1)

        self.company_frame = ttk.Frame(box)
        self.company_frame.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Label(self.company_frame, text="Company name  (e.g. bKash, BRAC Bank)").pack(anchor="w")
        self.company = tk.StringVar()
        ttk.Entry(self.company_frame, textvariable=self.company).pack(fill="x", pady=(2, 6))
        ttk.Label(self.company_frame, text="Official website (optional, most reliable)").pack(anchor="w")
        self.website = tk.StringVar()
        ttk.Entry(self.company_frame, textvariable=self.website).pack(fill="x", pady=(2, 0))

        self.industry_frame = ttk.Frame(box)
        self.industry_frame.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Label(self.industry_frame, text="Industry (choose or type your own)").pack(anchor="w")
        self.industry = tk.StringVar(value="Fintech")
        ttk.Combobox(self.industry_frame, textvariable=self.industry, values=list(INDUSTRIES.keys())).pack(fill="x", pady=(2, 0))

        common = ttk.Frame(box)
        common.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Label(common, text="Location (Bangladesh)").pack(anchor="w")
        self.location = tk.StringVar(value=BD_LOCATIONS[0])
        ttk.Combobox(common, textvariable=self.location, values=BD_LOCATIONS).pack(fill="x", pady=(2, 6))
        ttk.Label(common, text="Job title / keywords (comma separated, optional)").pack(anchor="w")
        self.keywords = tk.StringVar()
        ttk.Entry(common, textvariable=self.keywords).pack(fill="x", pady=(2, 6))
        row = ttk.Frame(common)
        row.pack(fill="x")
        self.max_companies = tk.IntVar(value=10)
        self.max_jobs = tk.IntVar(value=25)
        self.lbl_max_companies = ttk.Label(row, text="Max companies")
        self.lbl_max_companies.grid(row=0, column=0, sticky="w")
        self.spin_companies = ttk.Spinbox(row, from_=1, to=200, textvariable=self.max_companies, width=6)
        self.spin_companies.grid(row=1, column=0, sticky="w", padx=(0, 12))
        ttk.Label(row, text="Max jobs per company").grid(row=0, column=1, sticky="w")
        ttk.Spinbox(row, from_=1, to=300, textvariable=self.max_jobs, width=6).grid(row=1, column=1, sticky="w")
        self.inc_expired = tk.BooleanVar(value=True)
        self.inc_third = tk.BooleanVar(value=True)
        self.robots = tk.BooleanVar(value=True)
        ttk.Checkbutton(common, text="Include expired jobs (marked 'Expired')", variable=self.inc_expired).pack(anchor="w", pady=(8, 0))
        ttk.Checkbutton(common, text="Also use third-party job boards", variable=self.inc_third).pack(anchor="w")
        ttk.Checkbutton(common, text="Respect robots.txt (recommended)", variable=self.robots).pack(anchor="w")

        btns = ttk.Frame(left)
        btns.pack(fill="x", pady=8)
        self.btn_start = ttk.Button(btns, text="Start", style="Start.TButton", command=self.start)
        self.btn_start.pack(side="left", fill="x", expand=True)
        self.btn_pause = ttk.Button(btns, text="Pause", command=self.pause_resume, state="disabled")
        self.btn_pause.pack(side="left", fill="x", expand=True, padx=4)
        self.btn_stop = ttk.Button(btns, text="Stop", command=self.stop, state="disabled")
        self.btn_stop.pack(side="left", fill="x", expand=True)

        self.progress = ttk.Progressbar(left, mode="determinate", maximum=100)
        self.progress.pack(fill="x")
        self.status = tk.StringVar(value="Ready. Choose a mode and press Start.")
        ttk.Label(left, textvariable=self.status, wraplength=315, justify="left").pack(fill="x", pady=(6, 6))

        stats = ttk.LabelFrame(left, text="Collection counters", padding=8)
        stats.pack(fill="x")
        self.stat_vars = {}
        for i, (k, label) in enumerate(STAT_LABELS):
            f = ttk.Frame(stats)
            f.grid(row=i // 4, column=i % 4, padx=5, pady=2, sticky="w")
            v = tk.StringVar(value="0")
            self.stat_vars[k] = v
            ttk.Label(f, textvariable=v, style="Stat.TLabel").pack(anchor="w")
            ttk.Label(f, text=label, style="StatCap.TLabel").pack(anchor="w")

    def _build_tabs(self, parent):
        self.tabs = ttk.Notebook(parent)
        self.tabs.grid(row=0, column=1, sticky="nsew")
        # --- results
        res = ttk.Frame(self.tabs, padding=6)
        self.tabs.add(res, text="  Results  ")
        bar = ttk.Frame(res)
        bar.pack(fill="x")
        ttk.Label(bar, text="Show:").pack(side="left")
        self.status_filter = tk.StringVar(value=STATUS_FILTERS[0])
        cb = ttk.Combobox(bar, textvariable=self.status_filter, values=STATUS_FILTERS, state="readonly", width=30)
        cb.pack(side="left", padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: self._refill_all())
        ttk.Label(bar, text="Find:").pack(side="left", padx=(10, 0))
        self.text_filter = tk.StringVar()
        ent = ttk.Entry(bar, textvariable=self.text_filter, width=26)
        ent.pack(side="left", padx=6)
        self.text_filter.trace_add("write", lambda *a: self._refill_all())
        ttk.Button(bar, text="Export companies CSV", command=lambda: self.export("company")).pack(side="right")
        ttk.Button(bar, text="Export jobs CSV", command=lambda: self.export("job")).pack(side="right", padx=6)

        pw = ttk.PanedWindow(res, orient="vertical")
        pw.pack(fill="both", expand=True, pady=(6, 0))
        top = ttk.Notebook(pw)
        pw.add(top, weight=3)
        self.trees = {}
        for kind, label, cols in (("company", " Companies ", COMPANY_COLS), ("job", " Jobs ", JOB_COLS)):
            fr = ttk.Frame(top)
            top.add(fr, text=label)
            tree = ttk.Treeview(fr, columns=[c[0] for c in cols], show="headings", selectmode="browse")
            for cid, head, w in cols:
                tree.heading(cid, text=head, command=lambda t=tree, c=cid: self._sort(t, c, False))
                tree.column(cid, width=w, minwidth=40, stretch=(cid in ("company_name", "designation", "location")))
            vs = ttk.Scrollbar(fr, orient="vertical", command=tree.yview)
            hs = ttk.Scrollbar(fr, orient="horizontal", command=tree.xview)
            tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
            tree.grid(row=0, column=0, sticky="nsew")
            vs.grid(row=0, column=1, sticky="ns")
            hs.grid(row=1, column=0, sticky="ew")
            fr.rowconfigure(0, weight=1)
            fr.columnconfigure(0, weight=1)
            tree.tag_configure("Verified", background="#e3f4e8")
            tree.tag_configure("Needs Review", background="#fff3d1")
            tree.tag_configure("Failed/Rejected", background="#fbe4e4", foreground="#7a1f1f")
            tree.bind("<<TreeviewSelect>>", lambda e, k=kind: self._show_detail(k))
            tree.bind("<Double-1>", lambda e, k=kind: self._open_source(k))
            self.trees[kind] = tree
        self.top_tabs = top

        det = ttk.LabelFrame(pw, text="Details (select a row)", padding=6)
        pw.add(det, weight=2)
        dbar = ttk.Frame(det)
        dbar.pack(fill="x")
        ttk.Button(dbar, text="Open source URL", command=lambda: self._open_source()).pack(side="left")
        ttk.Button(dbar, text="Open application / website", command=self._open_secondary).pack(side="left", padx=6)
        ttk.Button(dbar, text="Copy details", command=self._copy_detail).pack(side="left")
        self.detail = tk.Text(det, wrap="word", height=10, font=("Segoe UI", 10), state="disabled", bg="white", relief="flat")
        dvs = ttk.Scrollbar(det, orient="vertical", command=self.detail.yview)
        self.detail.configure(yscrollcommand=dvs.set)
        dvs.pack(side="right", fill="y")
        self.detail.pack(fill="both", expand=True, pady=(6, 0))
        self.detail.tag_configure("lbl", font=("Segoe UI", 10, "bold"), foreground=NAVY)
        self.detail.tag_configure("Verified", foreground="#0a7a3d", font=("Segoe UI", 10, "bold"))
        self.detail.tag_configure("Needs Review", foreground="#9a6700", font=("Segoe UI", 10, "bold"))
        self.detail.tag_configure("Failed/Rejected", foreground="#a11d1d", font=("Segoe UI", 10, "bold"))
        # --- logs
        logf = ttk.Frame(self.tabs, padding=6)
        self.tabs.add(logf, text="  Logs  ")
        lbar = ttk.Frame(logf)
        lbar.pack(fill="x")
        self.show_ok = tk.BooleanVar(value=False)
        ttk.Checkbutton(lbar, text="Show successful requests", variable=self.show_ok).pack(side="left")
        ttk.Button(lbar, text="Clear view", command=self._clear_log).pack(side="right")
        self.log = tk.Text(logf, wrap="none", font=("Consolas", 9), state="disabled", bg="white")
        lvs = ttk.Scrollbar(logf, orient="vertical", command=self.log.yview)
        lhs = ttk.Scrollbar(logf, orient="horizontal", command=self.log.xview)
        self.log.configure(yscrollcommand=lvs.set, xscrollcommand=lhs.set)
        lvs.pack(side="right", fill="y")
        lhs.pack(side="bottom", fill="x")
        self.log.pack(fill="both", expand=True, pady=(6, 0))
        self.log.tag_configure("error", foreground="#a11d1d")
        self.log.tag_configure("warn", foreground="#9a6700")
        self.log.tag_configure("info", foreground="#222")
        # --- analytics
        an = ttk.Frame(self.tabs, padding=10)
        self.tabs.add(an, text="  Analytics  ")
        self.analytics_text = tk.StringVar(value="No data yet.")
        ttk.Label(an, textvariable=self.analytics_text, justify="left", font=("Segoe UI", 10)).pack(anchor="w")
        ttk.Label(an, text="Source success / failure (this session)", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(12, 2))
        self.src_tree = self._simple_tree(an, [("source", "Source", 200), ("ok", "OK", 60), ("fail", "Failed", 60),
                                               ("rate", "Success %", 80), ("last", "Last error", 520)], height=7)
        ttk.Label(an, text="Source success / failure (all sessions)", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(12, 2))
        self.src_tree_all = self._simple_tree(an, [("source", "Source", 200), ("ok", "OK", 60), ("fail", "Failed", 60),
                                                   ("rate", "Success %", 80), ("last", "Last error", 520)], height=7)
        ttk.Button(an, text="Refresh", command=self._refresh_analytics).pack(anchor="w", pady=8)
        # --- sessions
        ses = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(ses, text="  Sessions  ")
        sbar = ttk.Frame(ses)
        sbar.pack(fill="x")
        ttk.Button(sbar, text="Open / review", command=self.open_session).pack(side="left")
        ttk.Button(sbar, text="Resume (continue collecting)", command=self.resume_session).pack(side="left", padx=6)
        ttk.Button(sbar, text="Delete", command=self.delete_session).pack(side="left")
        ttk.Button(sbar, text="Refresh", command=self._refresh_sessions).pack(side="right")
        self.ses_tree = self._simple_tree(ses, [("id", "#", 40), ("date", "Started", 140), ("mode", "Mode", 80),
                                                ("title", "Search", 300), ("status", "Status", 90), ("companies", "Companies", 80),
                                                ("jobs", "Jobs", 60)], height=18)
        self.ses_tree.bind("<Double-1>", lambda e: self.open_session())
        self.tabs.bind("<<NotebookTabChanged>>", lambda e: self._refresh_analytics())

    def _simple_tree(self, parent, cols, height):
        fr = ttk.Frame(parent)
        fr.pack(fill="both", expand=(height > 10))
        t = ttk.Treeview(fr, columns=[c[0] for c in cols], show="headings", height=height)
        for cid, head, w in cols:
            t.heading(cid, text=head)
            t.column(cid, width=w, minwidth=40, stretch=(cid in ("title", "last")))
        vs = ttk.Scrollbar(fr, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=vs.set)
        t.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        return t

    def _build_footer(self):
        f = tk.Frame(self, bg="#e4e9f0")
        f.pack(fill="x", side="bottom")
        tk.Label(f, bg="#e4e9f0", fg="#44505c", font=("Segoe UI", 8), anchor="w", padx=10, pady=3,
                 text="Public information collected automatically from the internet. 'Verified' = confirmed on an official source; "
                      "'Needs Review' = a human must check the source URL. Data folder: " + str(data_dir())).pack(fill="x")

    # ------------------------------------------------------------------ mode / params
    def _on_mode(self):
        company = self.mode.get() == "company"
        if company:
            self.industry_frame.grid_remove()
            self.company_frame.grid()
            self.spin_companies.state(["disabled"])
        else:
            self.company_frame.grid_remove()
            self.industry_frame.grid()
            self.spin_companies.state(["!disabled"])

    def _params(self) -> Params:
        def to_int(var, default, lo, hi):
            try:
                return max(lo, min(hi, int(var.get())))
            except (tk.TclError, ValueError):
                return default
        return Params(
            mode=self.mode.get(), company=self.company.get().strip(), website=self.website.get().strip(),
            industry=self.industry.get().strip(), location=self.location.get().strip() or BD_LOCATIONS[0],
            keywords=self.keywords.get().strip(), max_companies=to_int(self.max_companies, 10, 1, 200),
            max_jobs=to_int(self.max_jobs, 25, 1, 300), include_expired=self.inc_expired.get(),
            include_third_party=self.inc_third.get(), respect_robots=self.robots.get())

    def _load_params(self, p: Params):
        self.mode.set(p.mode)
        self.company.set(p.company)
        self.website.set(p.website)
        self.industry.set(p.industry)
        self.location.set(p.location)
        self.keywords.set(p.keywords)
        self.max_companies.set(p.max_companies)
        self.max_jobs.set(p.max_jobs)
        self.inc_expired.set(p.include_expired)
        self.inc_third.set(p.include_third_party)
        self.robots.set(p.respect_robots)
        self._on_mode()

    # ------------------------------------------------------------------ run control
    def start(self, session_id=None, params: Params = None):
        if self.running:
            return
        p = params or self._params()
        if p.mode == "company" and not (p.company or p.website):
            messagebox.showinfo("Company required", "Type a company name (and optionally its official website).")
            return
        if p.mode == "industry" and not p.industry:
            messagebox.showinfo("Industry required", "Choose or type an industry.")
            return
        if not p.respect_robots and not messagebox.askyesno(
                "robots.txt", "Ignoring robots.txt is not recommended and may breach website rules.\n\nContinue anyway?"):
            return
        self.control = Control()
        try:
            self.collector = Collector(p, self.db, lambda k, v: self.events.put((k, v)), control=self.control, session_id=session_id)
        except Exception as exc:
            messagebox.showerror("Cannot start", f"Could not prepare the collector:\n{exc}")
            return
        self.session_id = self.collector.sid
        if not session_id:
            self._reset_views()
        self.running = True
        self.btn_start.state(["disabled"])
        self.btn_pause.state(["!disabled"])
        self.btn_pause.config(text="Pause")
        self.btn_stop.state(["!disabled"])
        self.progress.config(mode="indeterminate")
        self.progress.start(12)
        self.status.set("Starting...")
        self.thread = threading.Thread(target=self._worker, daemon=True)
        self.thread.start()

    def _worker(self):
        try:
            self.collector.run()
        except Exception as exc:  # run() already guards, this is the last line of defence
            self.events.put(("done", {"status": "Error", "message": f"Unexpected error: {exc!r}", "stats": {}, "session_id": self.session_id}))

    def pause_resume(self):
        if not self.running or not self.control:
            return
        if self.control.paused:
            self.control.resume()
            self.btn_pause.config(text="Pause")
            self.status.set("Resumed.")
        else:
            self.control.pause()
            self.btn_pause.config(text="Resume")
            self.status.set("Paused. Press Resume to continue.")

    def stop(self):
        if self.running and self.control:
            self.control.stop()
            self.control.resume()
            self.status.set("Stopping after the current request...")
            self.btn_stop.state(["disabled"])

    def _on_close(self):
        if self.running:
            if not messagebox.askyesno("Collection running", "A collection is still running. Stop it and exit?\n"
                                                              "Everything collected so far is already saved."):
                return
            self.control.stop()
            self.control.resume()
            self.after(800, self.destroy)
            return
        self.destroy()

    # ------------------------------------------------------------------ event loop
    def _poll(self):
        try:
            for _ in range(300):
                kind, data = self.events.get_nowait()
                self._handle(kind, data)
        except queue.Empty:
            pass
        except Exception:
            self._write_crash(traceback.format_exc())
        self._poll_id = self.after(120, self._poll)

    def _handle(self, kind, data):
        if kind == "log":
            self._append_log(data)
        elif kind == "stats":
            for k, v in self.stat_vars.items():
                v.set(str(data.get(k, 0)))
        elif kind == "progress":
            self.status.set(data["text"])
            if data["value"] is not None and self.running:
                self.progress.stop()
                self.progress.config(mode="determinate")
                self.progress["value"] = data["value"] * 100
            elif self.running and str(self.progress["mode"]) != "indeterminate":
                self.progress.config(mode="indeterminate")
                self.progress.start(12)
        elif kind == "record":
            k, rec = data
            self._upsert(k, rec)
        elif kind == "done":
            self._finish(data)

    def _finish(self, data):
        self.running = False
        self.progress.stop()
        self.progress.config(mode="determinate")
        self.progress["value"] = 100 if data.get("status") == "Completed" else 0
        self.btn_start.state(["!disabled"])
        self.btn_pause.state(["disabled"])
        self.btn_stop.state(["disabled"])
        self.status.set(data["message"])
        self._refresh_sessions()
        self._refresh_analytics()
        if data.get("status") in ("Failed", "Error") or (data.get("stats", {}).get("extracted", 0) == 0 and data.get("status") != "Stopped"):
            messagebox.showwarning("Collection finished without results", data["message"])
        elif data.get("status") == "Completed":
            self.bell()

    # ------------------------------------------------------------------ tables
    def _reset_views(self):
        for k in ("company", "job"):
            self.records[k].clear()
            self.iid_of[k].clear()
            self.key_of[k].clear()
            self.trees[k].delete(*self.trees[k].get_children())
        self._clear_log()
        self._set_detail("")
        for v in self.stat_vars.values():
            v.set("0")

    def _passes(self, rec: dict) -> bool:
        sel = self.status_filter.get()
        st = rec.get("verification_status", "")
        if sel.startswith("Active") and st == REJECTED:
            return False
        if sel in ("Verified", "Needs Review", "Failed/Rejected") and st != sel:
            return False
        needle = self.text_filter.get().strip().lower()
        if needle and needle not in " ".join(str(v) for k, v in rec.items() if not k.startswith("_")).lower():
            return False
        return True

    def _values(self, kind: str, rec: dict):
        cols = COMPANY_COLS if kind == "company" else JOB_COLS
        return tuple(str(rec.get(c[0], "")).replace("\n", " ")[:160] for c in cols)

    def _upsert(self, kind: str, rec: dict):
        key = rec["_key"]
        self.records[kind][key] = rec
        tree = self.trees[kind]
        iid = self.iid_of[kind].get(key)
        if not self._passes(rec):
            if iid and tree.exists(iid):
                tree.delete(iid)
                self.iid_of[kind].pop(key, None)
                self.key_of[kind].pop(iid, None)
            return
        tag = rec.get("verification_status", "")
        if iid and tree.exists(iid):
            tree.item(iid, values=self._values(kind, rec), tags=(tag,))
        else:
            self._counter += 1
            iid = f"i{self._counter}"
            tree.insert("", "end", iid=iid, values=self._values(kind, rec), tags=(tag,))
            self.iid_of[kind][key] = iid
            self.key_of[kind][iid] = key

    def _refill_all(self):
        for kind in ("company", "job"):
            tree = self.trees[kind]
            tree.delete(*tree.get_children())
            self.iid_of[kind].clear()
            self.key_of[kind].clear()
            for rec in list(self.records[kind].values()):
                self._upsert(kind, rec)

    def _sort(self, tree, col, reverse):
        items = [(tree.set(k, col), k) for k in tree.get_children("")]
        try:
            items.sort(key=lambda t: float(t[0]), reverse=reverse)
        except ValueError:
            items.sort(key=lambda t: t[0].lower(), reverse=reverse)
        for i, (_, k) in enumerate(items):
            tree.move(k, "", i)
        tree.heading(col, command=lambda: self._sort(tree, col, not reverse))

    def _current_kind(self) -> str:
        return "company" if self.top_tabs.index(self.top_tabs.select()) == 0 else "job"

    def _selected(self, kind=None):
        kind = kind or self._current_kind()
        sel = self.trees[kind].selection()
        if not sel:
            return kind, None
        return kind, self.records[kind].get(self.key_of[kind].get(sel[0]))

    def _show_detail(self, kind):
        _, rec = self._selected(kind)
        if rec is None:
            return
        fields = COMPANY_FIELDS if kind == "company" else JOB_FIELDS
        self.detail.config(state="normal")
        self.detail.delete("1.0", "end")
        for f in fields:
            val = str(rec.get(f, "") or "")
            self.detail.insert("end", pretty(f) + ": ", "lbl")
            self.detail.insert("end", (val if val else "(not found)") + "\n", f == "verification_status" and val or "")
        self.detail.config(state="disabled")

    def _set_detail(self, text):
        self.detail.config(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("end", text)
        self.detail.config(state="disabled")

    def _open_source(self, kind=None):
        kind, rec = self._selected(kind)
        if rec:
            open_url(rec.get("source_url", ""))
        else:
            messagebox.showinfo("Select a row", "Select a company or job first.")

    def _open_secondary(self):
        kind, rec = self._selected()
        if not rec:
            messagebox.showinfo("Select a row", "Select a company or job first.")
            return
        open_url(rec.get("website") if kind == "company" else rec.get("application_url"))

    def _copy_detail(self):
        text = self.detail.get("1.0", "end").strip()
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.status.set("Details copied to clipboard.")

    # ------------------------------------------------------------------ logs
    def _append_log(self, d):
        if d.get("ok") is True and not self.show_ok.get():
            return
        line = f"{d['ts']}  [{d['level'].upper():5}] {d['source']}: {d['message']}" + (f"  <{d['url']}>" if d.get("url") else "") + "\n"
        self.log.config(state="normal")
        self.log.insert("end", line, d["level"] if d["level"] in ("error", "warn") else "info")
        if int(self.log.index("end-1c").split(".")[0]) > 5000:
            self.log.delete("1.0", "500.0")
        self.log.see("end")
        self.log.config(state="disabled")

    def _clear_log(self):
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")

    # ------------------------------------------------------------------ analytics / sessions
    def _refresh_analytics(self):
        for tree, sid in ((self.src_tree, self.session_id), (self.src_tree_all, None)):
            tree.delete(*tree.get_children())
            if tree is self.src_tree and sid is None:
                continue
            for r in self.db.source_stats(sid):
                tree.insert("", "end", values=(r["source"], r["ok"], r["fail"], f"{r['rate']:.0f}%", r["last_error"][:200]))
        comps, jobs = list(self.records["company"].values()), list(self.records["job"].values())

        def n(rs, st):
            return sum(1 for r in rs if r.get("verification_status") == st)
        exp = sum(1 for r in jobs if r.get("expiry_status") == "Expired")
        self.analytics_text.set(
            f"This session  -  Companies: {len(comps)} (Verified {n(comps, VERIFIED)}, Needs Review {n(comps, NEEDS_REVIEW)}, "
            f"Rejected {n(comps, REJECTED)})\n"
            f"Jobs: {len(jobs)} (Verified {n(jobs, VERIFIED)}, Needs Review {n(jobs, NEEDS_REVIEW)}, Rejected {n(jobs, REJECTED)}; "
            f"Expired {exp})\nFailed source requests: {self.stat_vars['failed_sources'].get()}   Duplicates skipped: "
            f"{self.stat_vars['duplicates'].get()}")

    def _refresh_sessions(self):
        self.ses_tree.delete(*self.ses_tree.get_children())
        for s in self.db.list_sessions():
            self.ses_tree.insert("", "end", iid=str(s["id"]), values=(s["id"], s["created_at"], s["mode"], s["title"], s["status"],
                                                                     s["companies"], s["jobs"]))

    def _selected_session(self):
        sel = self.ses_tree.selection()
        if not sel:
            messagebox.showinfo("Select a session", "Select a session in the list first.")
            return None
        return int(sel[0])

    def open_session(self):
        if self.running:
            messagebox.showinfo("Busy", "Wait for the running collection to finish (or press Stop) before opening another session.")
            return
        sid = self._selected_session()
        if sid is None:
            return
        s = self.db.get_session(sid)
        self.session_id = sid
        self._reset_views()
        self._load_params(Params.from_dict(s["params"]))
        for kind in ("company", "job"):
            for rec in self.db.get_records(sid, kind):
                self._upsert(kind, rec)
        for r in self.db.get_log(sid, 1500):
            self._append_log({"ts": r["ts"], "level": r["level"], "source": r["source"], "ok": r["ok"] if r["ok"] is None else bool(r["ok"]),
                              "url": r["url"], "message": r["message"]})
        for k, v in self.stat_vars.items():
            v.set(str(s["stats"].get(k, 0)))
        self.status.set(f"Opened session #{sid} ({s['status']}). Use 'Resume' to continue collecting.")
        self._refresh_analytics()
        self.tabs.select(0)

    def resume_session(self):
        if self.running:
            return
        sid = self._selected_session()
        if sid is None:
            return
        s = self.db.get_session(sid)
        params = Params.from_dict(s["params"])
        self.session_id = sid
        self._reset_views()
        self._load_params(params)
        for kind in ("company", "job"):
            for rec in self.db.get_records(sid, kind):
                self._upsert(kind, rec)
        self.tabs.select(0)
        self.start(session_id=sid, params=params)

    def delete_session(self):
        sid = self._selected_session()
        if sid is None or self.running:
            return
        if messagebox.askyesno("Delete session", f"Permanently delete session #{sid} and all its records?"):
            self.db.delete_session(sid)
            if sid == self.session_id:
                self.session_id = None
                self._reset_views()
            self._refresh_sessions()

    # ------------------------------------------------------------------ export
    def export(self, kind: str):
        if self.session_id is None:
            messagebox.showinfo("Nothing to export", "Run a search or open a session first.")
            return
        recs = self.db.get_records(self.session_id, kind)
        if not recs:
            messagebox.showinfo("Nothing to export", f"This session has no {kind} records.")
            return
        name = f"ZeroPocket_{kind}s_session{self.session_id}.csv"
        path = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV (Excel / Google Sheets)", "*.csv")], initialfile=name)
        if not path:
            return
        try:
            n = export_csv(recs, COMPANY_FIELDS if kind == "company" else JOB_FIELDS, path)
            messagebox.showinfo("Export complete", f"Saved {n} {kind} record(s) to:\n{path}\n\nOpen it in Excel, or import it in Google Sheets (File > Import > Upload).")
        except OSError as exc:
            messagebox.showerror("Export failed", f"Could not write the file:\n{exc}\n\nIs it open in another program?")

    def destroy(self):
        try:
            self.after_cancel(self._poll_id)
        except Exception:
            pass
        super().destroy()

    # ------------------------------------------------------------------ errors
    def _write_crash(self, text: str):
        try:
            with open(data_dir() / "crash.log", "a", encoding="utf-8") as f:
                f.write(text + "\n")
        except OSError:
            pass

    def _on_tk_error(self, exc, val, tb):
        text = "".join(traceback.format_exception(exc, val, tb))
        self._write_crash(text)
        self.status.set(f"An internal error occurred (logged to {data_dir() / 'crash.log'}). The app is still running.")
