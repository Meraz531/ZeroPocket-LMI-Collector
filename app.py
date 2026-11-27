import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import threading, queue, csv, re, time
from urllib.parse import urlparse, urljoin
import requests
from bs4 import BeautifulSoup

APP_NAME = "Zero Pocket LMI Internet Collector"
HEADERS = {"User-Agent": "ZeroPocketLMICollector/1.0 (public-web research; contact: user)"}
EMAIL_RE = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
PHONE_RE = re.compile(r"(?:\+?880|0)?1[3-9]\d{8}|\+?\d[\d\s().-]{7,}\d")

class CollectorApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1120x720")
        self.minsize(900, 600)
        self.rows=[]
        self.seen=set()
        self.events=queue.Queue()
        self.running=False
        self._build()
        self.after(150, self._poll)

    def _build(self):
        top=ttk.Frame(self,padding=12); top.pack(fill="x")
        ttk.Label(top,text="ZERO POCKET  /  LABOUR MARKET INTELLIGENCE",font=("Segoe UI",10,"bold")).pack(anchor="w")
        ttk.Label(top,text="Internet Collector",font=("Segoe UI",22,"bold")).pack(anchor="w",pady=(5,2))
        ttk.Label(top,text="Search public web pages, extract company/job information, and export collected results.",foreground="#555").pack(anchor="w")
        frm=ttk.LabelFrame(self,text="Collection settings",padding=12); frm.pack(fill="x",padx=12,pady=8)
        ttk.Label(frm,text="Search terms (e.g. garments companies hiring in Bangladesh)").grid(row=0,column=0,sticky="w")
        self.query=tk.StringVar()
        ent=ttk.Entry(frm,textvariable=self.query,width=90); ent.grid(row=1,column=0,sticky="ew",pady=5)
        ent.bind("<Return>",lambda e:self.start())
        ttk.Label(frm,text="Maximum search results").grid(row=0,column=1,padx=(15,5),sticky="w")
        self.limit=tk.IntVar(value=30)
        ttk.Spinbox(frm,from_=5,to=100,increment=5,textvariable=self.limit,width=8).grid(row=1,column=1,padx=(15,5),sticky="w")
        frm.columnconfigure(0,weight=1)
        self.start_btn=ttk.Button(frm,text="Start Collection",command=self.start); self.start_btn.grid(row=1,column=2,padx=(15,0))
        self.stop_btn=ttk.Button(frm,text="Stop",command=self.stop,state="disabled"); self.stop_btn.grid(row=1,column=3,padx=(6,0))
        self.progress=ttk.Progressbar(self,mode="indeterminate"); self.progress.pack(fill="x",padx=12)
        self.status=tk.StringVar(value="Ready. Enter a search query to begin.")
        ttk.Label(self,textvariable=self.status,padding=(12,5)).pack(fill="x")
        stats=ttk.Frame(self,padding=(12,0)); stats.pack(fill="x")
        self.stat_discovered=tk.StringVar(value="Discovered: 0")
        self.stat_extracted=tk.StringVar(value="Extracted: 0")
        self.stat_unique=tk.StringVar(value="Unique: 0")
        for var in [self.stat_discovered,self.stat_extracted,self.stat_unique]:
            ttk.Label(stats,textvariable=var,font=("Segoe UI",10,"bold")).pack(side="left",padx=(0,20))
        area=ttk.Frame(self,padding=12); area.pack(fill="both",expand=True)
        cols=("title","company","job","location","email","phone","url","snippet")
        self.tree=ttk.Treeview(area,columns=cols,show="headings")
        headings={"title":"Page title","company":"Company (estimated)","job":"Job / keyword match","location":"Location (estimated)","email":"Email(s)","phone":"Phone(s)","url":"Source URL","snippet":"Search/page summary"}
        widths={"title":200,"company":150,"job":160,"location":120,"email":180,"phone":120,"url":270,"snippet":300}
        for c in cols:
            self.tree.heading(c,text=headings[c]); self.tree.column(c,width=widths[c],minwidth=80)
        vs=ttk.Scrollbar(area,orient="vertical",command=self.tree.yview); hs=ttk.Scrollbar(area,orient="horizontal",command=self.tree.xview)
        self.tree.configure(yscrollcommand=vs.set,xscrollcommand=hs.set)
        self.tree.grid(row=0,column=0,sticky="nsew"); vs.grid(row=0,column=1,sticky="ns"); hs.grid(row=1,column=0,sticky="ew")
        area.rowconfigure(0,weight=1); area.columnconfigure(0,weight=1)
        bottom=ttk.Frame(self,padding=(12,0,12,12)); bottom.pack(fill="x")
        ttk.Button(bottom,text="Export CSV",command=self.export).pack(side="left")
        ttk.Button(bottom,text="Clear results",command=self.clear).pack(side="left",padx=6)
        ttk.Label(bottom,text="Uses public search results and accessible pages; some sites block automated access.",foreground="#666").pack(side="right")

    def start(self):
        q=self.query.get().strip()
        if not q: messagebox.showinfo("Search required","Enter what you want to collect."); return
        if self.running:return
        self.running=True; self.start_btn.config(state="disabled"); self.stop_btn.config(state="normal")
        self.progress.start(10); self.status.set("Searching public web…")
        threading.Thread(target=self.worker,args=(q,max(5,min(100,int(self.limit.get())))),daemon=True).start()

    def stop(self):
        self.running=False; self.status.set("Stopping after current page…")

    def worker(self,q,limit):
        try:
            search_url="https://html.duckduckgo.com/html/"
            r=requests.get(search_url,params={"q":q},headers=HEADERS,timeout=20)
            r.raise_for_status()
            soup=BeautifulSoup(r.text,"html.parser")
            results=[]
            for item in soup.select(".result"):
                link=item.select_one(".result__a")
                snippet=item.select_one(".result__snippet")
                if not link: continue
                url=link.get("href","")
                if url.startswith("//"): url="https:"+url
                if not url.startswith("http"): continue
                results.append((link.get_text(" ",strip=True),url,snippet.get_text(" ",strip=True) if snippet else ""))
                if len(results)>=limit:break
            self.events.put(("discovered",len(results)))
            for i,(search_title,url,snippet) in enumerate(results,1):
                if not self.running:break
                self.events.put(("status",f"Extracting {i}/{len(results)}: {url}"))
                row={"title":search_title,"company":"","job":"","location":"","email":"","phone":"","url":url,"snippet":snippet}
                try:
                    page=requests.get(url,headers=HEADERS,timeout=15)
                    if page.status_code==200 and "text/html" in page.headers.get("content-type","").lower():
                        ps=BeautifulSoup(page.text[:2_000_000],"html.parser")
                        title=ps.title.get_text(" ",strip=True) if ps.title else search_title
                        row["title"]=title[:300]
                        text=ps.get_text(" ",strip=True)
                        meta=ps.find("meta",attrs={"name":"description"})
                        if meta and meta.get("content"): row["snippet"]=meta["content"][:600]
                        emails=sorted(set(EMAIL_RE.findall(text)))[:8]
                        phones=sorted(set(PHONE_RE.findall(text)))[:8]
                        row["email"]="; ".join(emails); row["phone"]="; ".join(phones)
                        # conservative keyword heuristics, not AI classification
                        terms=q.lower().split()
                        row["job"]="; ".join([t for t in terms if t in text.lower()][:8])
                        parsed=urlparse(url)
                        row["company"]=parsed.netloc.replace("www.","")
                        # extract a Bangladesh city if explicitly found
                        cities=["Dhaka","Chattogram","Gazipur","Narayanganj","Sylhet","Rajshahi","Khulna","Cumilla","Mymensingh","Barishal","Rangpur"]
                        row["location"]=next((c for c in cities if c.lower() in text.lower()),"")
                except Exception as e:
                    row["snippet"]=(snippet+" | Extraction error: "+str(e))[:600]
                self.events.put(("row",row))
                time.sleep(1.0) # gentle pacing
            self.events.put(("done",None))
        except Exception as e:
            self.events.put(("error",str(e)))
        finally:
            self.running=False

    def _poll(self):
        try:
            while True:
                kind,data=self.events.get_nowait()
                if kind=="discovered":
                    self.stat_discovered.set(f"Discovered: {data}")
                elif kind=="row":
                    key=data["url"].lower()
                    if key not in self.seen:
                        self.seen.add(key); self.rows.append(data)
                        self.tree.insert("", "end", values=tuple(data[k] for k in ("title","company","job","location","email","phone","url","snippet")))
                    self.stat_extracted.set(f"Extracted: {len(self.rows)}")
                    self.stat_unique.set(f"Unique: {len(self.seen)}")
                elif kind=="status": self.status.set(data)
                elif kind=="error": self.status.set("Search error: "+data); messagebox.showerror("Collection error",data)
                elif kind=="done": self.status.set("Collection finished. Review and export the results.")
        except queue.Empty: pass
        if not self.running:
            self.progress.stop(); self.start_btn.config(state="normal"); self.stop_btn.config(state="disabled")
        self.after(150,self._poll)

    def export(self):
        if not self.rows: messagebox.showinfo("No data","Collect some results first.");return
        path=filedialog.asksaveasfilename(defaultextension=".csv",filetypes=[("CSV files","*.csv")],initialfile="ZeroPocket_LMI_Collected.csv")
        if not path:return
        try:
            with open(path,"w",newline="",encoding="utf-8-sig") as f:
                writer=csv.DictWriter(f,fieldnames=list(self.rows[0].keys()));writer.writeheader();writer.writerows(self.rows)
            messagebox.showinfo("Export complete",f"Saved {len(self.rows)} records to:\n{path}")
        except Exception as e:messagebox.showerror("Export failed",str(e))
    def clear(self):
        self.rows=[];self.seen=set()
        for item in self.tree.get_children():self.tree.delete(item)
        self.stat_discovered.set("Discovered: 0");self.stat_extracted.set("Extracted: 0");self.stat_unique.set("Unique: 0")
        self.status.set("Results cleared.")

if __name__=="__main__":
    CollectorApp().mainloop()
