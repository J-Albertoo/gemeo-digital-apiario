"""Persistência do gêmeo em SQLite (leituras, análises, alertas, comandos, registro do apicultor)."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (hive TEXT, ts INTEGER, data TEXT);
CREATE INDEX IF NOT EXISTS ix_readings ON readings(hive, ts);
CREATE TABLE IF NOT EXISTS weather (ts INTEGER PRIMARY KEY, data TEXT);
CREATE TABLE IF NOT EXISTS analysis (hive TEXT, ts INTEGER, data TEXT);
CREATE INDEX IF NOT EXISTS ix_analysis ON analysis(hive, ts);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, hive TEXT, kind TEXT, severity TEXT, title TEXT, detail TEXT,
  action TEXT, risk REAL, opened_at INTEGER, closed_at INTEGER, ack INTEGER DEFAULT 0, explain TEXT);
CREATE TABLE IF NOT EXISTS commands (id TEXT PRIMARY KEY, hive TEXT, cmd TEXT, sent_at INTEGER,
  acked_at INTEGER, ok INTEGER, origin TEXT);
CREATE TABLE IF NOT EXISTS log (id INTEGER PRIMARY KEY AUTOINCREMENT, hive TEXT, ts INTEGER, kind TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS hives (hive TEXT PRIMARY KEY, config TEXT);
"""


class Storage:
    def __init__(self, path: Path | str):
        path = Path(path)
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()
        self._pending: list = []

    def _x(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args)

    # --------------------------------------------------- leituras (em lote, para desempenho)
    def add_reading(self, hive: str, ts: int, data: dict):
        self._pending.append((hive, ts, json.dumps(data, separators=(",", ":"))))
        if len(self._pending) >= 50:
            self.flush()

    def flush(self):
        if not self._pending:
            return
        rows, self._pending = self._pending, []
        with self.lock:
            self.db.execute("BEGIN")
            self.db.executemany("INSERT INTO readings VALUES (?,?,?)", rows)
            self.db.execute("COMMIT")

    def readings(self, hive: str, since: int) -> list[tuple[int, dict]]:
        self.flush()
        cur = self._x("SELECT ts, data FROM readings WHERE hive=? AND ts>=? ORDER BY ts", (hive, since))
        return [(ts, json.loads(d)) for ts, d in cur.fetchall()]

    def hives_with_data(self) -> list[str]:
        self.flush()
        return [r[0] for r in self._x("SELECT DISTINCT hive FROM readings").fetchall()]

    def last_ts(self) -> int | None:
        self.flush()
        r = self._x("SELECT MAX(ts) FROM readings").fetchone()
        return r[0] if r else None

    def add_weather(self, ts: int, data: dict):
        self._x("INSERT OR REPLACE INTO weather VALUES (?,?)", (ts, json.dumps(data)))

    def weather(self, since: int) -> list[tuple[int, dict]]:
        cur = self._x("SELECT ts, data FROM weather WHERE ts>=? ORDER BY ts", (since,))
        return [(ts, json.loads(d)) for ts, d in cur.fetchall()]

    def add_analysis(self, hive: str, ts: int, data: dict):
        self._x("INSERT INTO analysis VALUES (?,?,?)", (hive, ts, json.dumps(data)))

    def analysis(self, hive: str, since: int) -> list[tuple[int, dict]]:
        cur = self._x("SELECT ts, data FROM analysis WHERE hive=? AND ts>=? ORDER BY ts", (hive, since))
        return [(ts, json.loads(d)) for ts, d in cur.fetchall()]

    # --------------------------------------------------- alertas
    def open_alert(self, a: dict) -> int:
        cur = self._x("INSERT INTO alerts (hive,kind,severity,title,detail,action,risk,opened_at,explain) "
                      "VALUES (?,?,?,?,?,?,?,?,?)",
                      (a["hive"], a["kind"], a["severity"], a["title"], a.get("detail", ""), a.get("action", ""),
                       a.get("risk"), a["opened_at"], json.dumps(a.get("explain", []))))
        return int(cur.lastrowid)

    def update_alert(self, aid: int, **kw):
        if not kw:
            return
        if "explain" in kw:
            kw["explain"] = json.dumps(kw["explain"])
        sets = ",".join(f"{k}=?" for k in kw)
        self._x(f"UPDATE alerts SET {sets} WHERE id=?", (*kw.values(), aid))

    def alerts(self, active: bool | None = None, hive: str | None = None, limit: int = 200) -> list[dict]:
        q = "SELECT id,hive,kind,severity,title,detail,action,risk,opened_at,closed_at,ack,explain FROM alerts"
        cond, args = [], []
        if active is True:
            cond.append("closed_at IS NULL")
        elif active is False:
            cond.append("closed_at IS NOT NULL")
        if hive:
            cond.append("hive=?")
            args.append(hive)
        if cond:
            q += " WHERE " + " AND ".join(cond)
        q += " ORDER BY opened_at DESC, id DESC LIMIT ?"
        args.append(limit)
        cols = ["id", "hive", "kind", "severity", "title", "detail", "action", "risk", "opened_at", "closed_at",
                "ack", "explain"]
        out = []
        for r in self._x(q, args).fetchall():
            d = dict(zip(cols, r))
            d["explain"] = json.loads(d["explain"] or "[]")
            d["ack"] = bool(d["ack"])
            out.append(d)
        return out

    # --------------------------------------------------- comandos
    def add_command(self, cid: str, hive: str, cmd: dict, sent_at: int, origin: str):
        self._x("INSERT OR REPLACE INTO commands VALUES (?,?,?,?,?,?,?)",
                (cid, hive, json.dumps(cmd), sent_at, None, None, origin))

    def ack_command(self, cid: str, ok: bool, at: int):
        self._x("UPDATE commands SET acked_at=?, ok=? WHERE id=?", (at, int(ok), cid))

    def commands(self, hive: str, limit=30) -> list[dict]:
        cur = self._x("SELECT id,hive,cmd,sent_at,acked_at,ok,origin FROM commands WHERE hive=? "
                      "ORDER BY sent_at DESC LIMIT ?", (hive, limit))
        return [dict(id=r[0], hive=r[1], cmd=json.loads(r[2]), sent_at=r[3], acked_at=r[4],
                     ok=None if r[5] is None else bool(r[5]), origin=r[6]) for r in cur.fetchall()]

    # --------------------------------------------------- registro do apicultor e config
    def add_log(self, hive: str, ts: int, kind: str, data: dict) -> int:
        cur = self._x("INSERT INTO log (hive,ts,kind,data) VALUES (?,?,?,?)", (hive, ts, kind, json.dumps(data)))
        return int(cur.lastrowid)

    def log(self, hive: str | None = None, since: int = 0) -> list[dict]:
        if hive:
            cur = self._x("SELECT id,hive,ts,kind,data FROM log WHERE hive=? AND ts>=? ORDER BY ts DESC", (hive, since))
        else:
            cur = self._x("SELECT id,hive,ts,kind,data FROM log WHERE ts>=? ORDER BY ts DESC", (since,))
        return [dict(id=r[0], hive=r[1], ts=r[2], kind=r[3], **json.loads(r[4])) for r in cur.fetchall()]

    def hive_config(self, hive: str) -> dict:
        r = self._x("SELECT config FROM hives WHERE hive=?", (hive,)).fetchone()
        return json.loads(r[0]) if r else {}

    def set_hive_config(self, hive: str, cfg: dict):
        self._x("INSERT OR REPLACE INTO hives VALUES (?,?)", (hive, json.dumps(cfg)))

    def reset(self):
        with self.lock:
            for t in ("readings", "weather", "analysis", "alerts", "commands", "log"):
                self.db.execute(f"DELETE FROM {t}")
        self._pending = []
