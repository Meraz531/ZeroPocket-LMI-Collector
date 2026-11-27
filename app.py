self.progress = ttk.Progressbar(self, mode="indeterminate"); self.progress.pack(fill="x", padx=12)
        self.status = tk.StringVar(value="Ready. Search uses free public search pages; availability may vary.")
        ttk.Label(self, textvariable=self.status, padding=(12, 5)).pack(fill="x")
        stats = ttk.Frame(self, padding=(12, 0)); stats.pack(fill="x")
        self.stat_discovered = tk.StringVar(value="Discovered: 0")
        self.stat_extracted = tk.StringVar(value="Pages processed: 0")
        self.stat_unique = tk.StringVar(value="Unique: 0")
        for var in (self.stat_discovered, self.stat_extracted, self.stat_unique):
            ttk.Label(stats, textvariable=var, font=("Segoe UI", 10, "bold")).pack(side="left", padx=(0, 20))
        area = ttk.Frame(self, padding=12); area.pack(fill="both", expand=True)
        cols = ("company", "job_title", "location", "employment_type", "date_posted", "verification_status", "source_url")
        self.cols = cols
        self.tree = ttk.Treeview(area, columns=cols, show="headings")
        headings = {"company":"Company", "job_title":"Exact job title", "location":"Location", "employment_type":"Employment", "date_posted":"Date posted", "verification_status":"Review status", "source_url":"Original source URL"}
        widths = {"company":180, "job_title":190, "location":130, "employment_type":120, "date_posted":110, "verification_status":210, "source_url":360}
        for c in cols:
            self.tree.heading(c, text=headings[c]); self.tree.column(c, width=widths[c], minwidth=90)
        vs = ttk.Scrollbar(area, orient="vertical", command=self.tree.yview); hs = ttk.Scrollbar(area, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        self.tree.grid(row=0, column=0, sticky="nsew"); vs.grid(row=0, column=1, sticky="ns"); hs.grid(row=1, column=0, sticky="ew")
        area.rowconfigure(0, weight=1); area.columnconfigure(0, weight=1)
        bottom = ttk.Frame(self, padding=(12, 0, 12, 12)); bottom.pack(fill="x")
        ttk.Button(bottom, text="Export CSV", command=self.export).pack(side="left")
        ttk.Button(bottom, text="Clear results", command=self.clear).pack(side="left", padx=6)
        ttk.Label(bottom, text="No automated scrape is guaranteed accurate; verify every record against its source.", foreground="#666").pack(side="right")

    def start(self):
        q = self.query.get().strip()
        if not q:
            messagebox.showinfo("Search required", "Enter a search query first."); return
        if self.running: return
        try:
            limit = max(5, min(100, int(self.limit.get())))
        except Exception:
            limit = 30
        self.running = True
        self.start_btn.config(state="disabled"); self.stop_btn.config(state="normal")
        self.progress.start(10); self.status.set("Trying free search sources...")
        threading.Thread(target=self.worker, args=(q, limit), daemon=True).start()

    def stop(self):
        self.running = False; self.status.set("Stopping after the current page...")

    def worker(self, query, limit):
        try:
            results, note = discover(query, limit)
            self.events.put(("discovered", len(results)))
            self.events.put(("status", note))
            for i, (title, url, snippet, provider) in enumerate(results, 1):
                if not self.running: break
                if url in self.seen: continue
                self.events.put(("status", f"Processing {i}/{len(results)}: {url}"))
                row = extract_page(title, url, snippet, provider, query)
                self.events.put(("row", row))
                time.sleep(1.0)
            self.events.put(("done", "Collection finished. Review source URLs and export CSV."))
        except Exception as exc:
            self.events.put(("error", str(exc)))
        finally:
            self.running = False

    def _poll(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "discovered": self.stat_discovered.set(f"Discovered: {data}")
                elif kind == "row":
                    key = data["source_url"].lower()
                    if key not in self.seen:
                        self.seen.add(key); self.rows.append(data)
                        self.tree.insert("", "end", values=tuple(data.get(k, "") for k in self.cols))
                        self.stat_extracted.set(f"Pages processed: {len(self.rows)}")
                        self.stat_unique.set(f"Unique: {len(self.seen)}")
                elif kind == "status": self.status.set(data)
                elif kind == "error":
                    self.status.set("Search failed. See details.")
                    messagebox.showerror("Search failed", data)
                elif kind == "done": self.status.set(data)
        except queue.Empty:
            pass
        if not self.running:
            self.progress.stop(); self.start_btn.config(state="normal"); self.stop_btn.config(state="disabled")
        self.after(150, self._poll)

    def export(self):
        if not self.rows:
            messagebox.showinfo("No data", "Collect some results first."); return
        path = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV files", "*.csv")], initialfile="ZeroPocket_LMI_Collected.csv")
        if not path: return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=list(self.rows[0].keys())); writer.writeheader(); writer.writerows(self.rows)
            messagebox.showinfo("Export complete", f"Saved {len(self.rows)} pages to:\n{path}")
        except Exception as exc:
            messagebox.showerror("Export failed", str(exc))

    def clear(self):
        self.rows, self.seen = [], set()
        for item in self.tree.get_children(): self.tree.delete(item)
        self.stat_discovered.set("Discovered: 0"); self.stat_extracted.set("Pages processed: 0"); self.stat_unique.set("Unique: 0")
        self.status.set("Results cleared.")


if __name__ == "__main__":
    CollectorApp().mainloop()
