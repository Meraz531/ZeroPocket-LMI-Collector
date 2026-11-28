"""Local persistence (SQLite) and CSV export. Safe to use from several threads (one connection per thread)."""
import csv
import json
import sqlite3
import threading
from pathlib import Path
from typing import Dict, List, Optional

from .config import COMPANY_FIELDS, JOB_FIELDS, data_dir
from .util import now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, finished_at TEXT, mode TEXT, title TEXT,
  params TEXT, status TEXT, stats TEXT);
CREATE TABLE IF NOT EXISTS records(
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, kind TEXT, key TEXT, verification TEXT,
  data TEXT, created_at TEXT, UNIQUE(session_id, kind, key));
CREATE TABLE IF NOT EXISTS source_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, ts TEXT, level TEXT, source TEXT, ok INTEGER,
  url TEXT, message TEXT);
CREATE INDEX IF NOT EXISTS idx_records_session ON records(session_id, kind);
CREATE INDEX IF NOT EXISTS idx_log_session ON source_log(session_id);
"""


class Database:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else data_dir() / "lmi.db"
        self._local = threading.local()
        self.conn().executescript(SCHEMA)
        self.conn().execute("UPDATE sessions SET status='Interrupted' WHERE status='Running'")
        self.conn().commit()

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(str(self.path), timeout=30)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            self._local.c = c
        return c

    # ------------------------------------------------------------------ sessions
    def create_session(self, mode: str, title: str, params: dict) -> int:
        cur = self.conn().execute(
            "INSERT INTO sessions(created_at, mode, title, params, status, stats) VALUES(?,?,?,?,?,?)",
            (now_iso(), mode, title, json.dumps(params), "Running", "{}"))
        self.conn().commit()
        return cur.lastrowid

    def update_session(self, sid: int, status: Optional[str] = None, stats: Optional[dict] = None, finished: bool = False):
        c = self.conn()
        if status:
            c.execute("UPDATE sessions SET status=? WHERE id=?", (status, sid))
        if stats is not None:
            c.execute("UPDATE sessions SET stats=? WHERE id=?", (json.dumps(stats), sid))
        if finished:
            c.execute("UPDATE sessions SET finished_at=? WHERE id=?", (now_iso(), sid))
        c.commit()

    def get_session(self, sid: int) -> Optional[dict]:
        r = self.conn().execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        return self._session(r) if r else None

    def list_sessions(self) -> List[dict]:
        rows = self.conn().execute("SELECT * FROM sessions ORDER BY id DESC").fetchall()
        out = []
        for r in rows:
            s = self._session(r)
            n = self.conn().execute("SELECT kind, COUNT(*) c FROM records WHERE session_id=? GROUP BY kind", (r["id"],)).fetchall()
            counts = {x["kind"]: x["c"] for x in n}
            s["companies"], s["jobs"] = counts.get("company", 0), counts.get("job", 0)
            out.append(s)
        return out

    @staticmethod
    def _session(r) -> dict:
        d = dict(r)
        d["params"] = json.loads(d.get("params") or "{}")
        d["stats"] = json.loads(d.get("stats") or "{}")
        return d

    def delete_session(self, sid: int):
        c = self.conn()
        for t in ("records", "source_log"):
            c.execute(f"DELETE FROM {t} WHERE session_id=?", (sid,))
        c.execute("DELETE FROM sessions WHERE id=?", (sid,))
        c.commit()

    # ------------------------------------------------------------------ records
    def upsert_record(self, sid: int, kind: str, key: str, rec: dict):
        c = self.conn()
        c.execute(
            "INSERT INTO records(session_id, kind, key, verification, data, created_at) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(session_id, kind, key) DO UPDATE SET verification=excluded.verification, data=excluded.data",
            (sid, kind, key, rec.get("verification_status", ""), json.dumps(rec, ensure_ascii=False), now_iso()))
        c.commit()

    def get_records(self, sid: int, kind: str) -> List[dict]:
        rows = self.conn().execute("SELECT key, data FROM records WHERE session_id=? AND kind=? ORDER BY id", (sid, kind)).fetchall()
        out = []
        for r in rows:
            d = json.loads(r["data"])
            d["_key"] = r["key"]
            out.append(d)
        return out

    def record_keys(self, sid: int, kind: str) -> set:
        return {r["key"] for r in self.conn().execute("SELECT key FROM records WHERE session_id=? AND kind=?", (sid, kind))}

    # ------------------------------------------------------------------ logging / analytics
    def log(self, sid: Optional[int], level: str, source: str, message: str, url: str = "", ok: Optional[bool] = None):
        c = self.conn()
        c.execute("INSERT INTO source_log(session_id, ts, level, source, ok, url, message) VALUES(?,?,?,?,?,?,?)",
                  (sid, now_iso(), level, source, None if ok is None else int(ok), url, message[:1000]))
        c.commit()

    def get_log(self, sid: int, limit: int = 2000) -> List[dict]:
        rows = self.conn().execute("SELECT * FROM source_log WHERE session_id=? ORDER BY id DESC LIMIT ?", (sid, limit)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def source_stats(self, sid: Optional[int] = None) -> List[dict]:
        q = "SELECT source, SUM(CASE WHEN ok=1 THEN 1 ELSE 0 END) ok, SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) fail FROM source_log WHERE ok IS NOT NULL"
        args = ()
        if sid is not None:
            q += " AND session_id=?"
            args = (sid,)
        q += " GROUP BY source ORDER BY source"
        out = []
        for r in self.conn().execute(q, args):
            ok, fail = r["ok"] or 0, r["fail"] or 0
            tot = ok + fail
            last = self.conn().execute(
                "SELECT message FROM source_log WHERE source=? AND ok=0 " + ("AND session_id=? " if sid is not None else "") +
                "ORDER BY id DESC LIMIT 1", (r["source"],) + args).fetchone()
            out.append({"source": r["source"], "ok": ok, "fail": fail, "rate": (100.0 * ok / tot) if tot else 0.0,
                        "last_error": last["message"] if last else ""})
        return out


# ----------------------------------------------------------------------------- CSV
def _flat(v) -> str:
    if v is None:
        return ""
    s = str(v).replace("\r\n", "\n").replace("\r", "\n")
    return " ".join(x.strip() for x in s.split("\n") if x.strip())


def export_csv(records: List[dict], fields: List[str], path: str) -> int:
    """UTF-8 with BOM so Excel and Google Sheets show Bangla / special characters correctly."""
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, quoting=csv.QUOTE_MINIMAL)
        w.writerow(fields)
        for r in records:
            w.writerow([_flat(r.get(k, "")) for k in fields])
    return len(records)


def verification_rank(status: str) -> int:
    return {"Verified": 2, "Needs Review": 1}.get(status, 0)
