"""SQLite store. One short-lived connection per call keeps it safe across threads."""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager

from . import config

# found -> queued -> building -> built -> submitting -> submitted -> selected / not_selected
# side states: skipped, waiting (registered, next round later), needs_you, ready (waiting for your click), failed
SCHEMA = """
CREATE TABLE IF NOT EXISTS hackathons(
  id TEXT PRIMARY KEY, source TEXT, title TEXT, url TEXT, listing TEXT, brief TEXT, state TEXT, score INTEGER DEFAULT 0,
  reason TEXT DEFAULT '', next_check REAL DEFAULT 0, workdir TEXT DEFAULT '', links TEXT DEFAULT '{}',
  filled TEXT DEFAULT '[]', attempts INTEGER DEFAULT 0, submitted_at REAL, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, hid TEXT, level TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS questions(id INTEGER PRIMARY KEY, hid TEXT, question TEXT UNIQUE, answer TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS usage(ts REAL, usd REAL, purpose TEXT);
CREATE TABLE IF NOT EXISTS mails(uid TEXT PRIMARY KEY, ts REAL);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
"""
JSON_COLS = ("listing", "brief", "links", "filled")


@contextmanager
def conn():
    config.HOME.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(config.path("ronthon.db"), timeout=30)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()


def init() -> None:
    with conn() as c:
        c.executescript(SCHEMA)


def _row(r) -> dict:
    d = dict(r)
    for k in JSON_COLS:
        d[k] = json.loads(d[k]) if d.get(k) else None
    return d


def add_listing(item: dict) -> bool:
    """Returns True if this hackathon was not known before."""
    now = time.time()
    with conn() as c:
        cur = c.execute(
            "INSERT OR IGNORE INTO hackathons(id,source,title,url,listing,state,created,updated) VALUES(?,?,?,?,?,'found',?,?)",
            (item["id"], item["source"], item["title"], item["url"], json.dumps(item), now, now))
        return cur.rowcount == 1


def update(hid: str, **values) -> None:
    values["updated"] = time.time()
    for k in JSON_COLS:
        if k in values:
            values[k] = json.dumps(values[k])
    with conn() as c:
        c.execute(f"UPDATE hackathons SET {','.join(f'{k}=?' for k in values)} WHERE id=?", (*values.values(), hid))


def get(hid: str) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM hackathons WHERE id=?", (hid,)).fetchone()
    return _row(r) if r else None


def by_state(*states: str) -> list[dict]:
    with conn() as c:
        rows = c.execute(f"SELECT * FROM hackathons WHERE state IN ({','.join('?' * len(states))}) "
                         "ORDER BY score DESC, created", states).fetchall()
    return [_row(r) for r in rows]


def counts() -> dict:
    with conn() as c:
        return {r["state"]: r["n"] for r in c.execute("SELECT state, COUNT(*) n FROM hackathons GROUP BY state")}


def submitted_since(ts: float) -> int:
    with conn() as c:
        return c.execute("SELECT COUNT(*) FROM hackathons WHERE submitted_at>?", (ts,)).fetchone()[0]


def log(text: str, hid: str = "", level: str = "info") -> None:
    with conn() as c:
        c.execute("INSERT INTO events(ts,hid,level,text) VALUES(?,?,?,?)", (time.time(), hid, level, text))


def events(hid: str | None = None, limit: int = 60) -> list[dict]:
    q, a = ("WHERE hid=?", (hid, limit)) if hid is not None else ("", (limit,))
    with conn() as c:
        return [dict(r) for r in c.execute(f"SELECT * FROM events {q} ORDER BY id DESC LIMIT ?", a)]


def ask(hid: str, question: str) -> None:
    with conn() as c:
        c.execute("INSERT OR IGNORE INTO questions(hid,question) VALUES(?,?)", (hid, question))


def questions(answered: bool) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(f"SELECT * FROM questions WHERE answer{'!=' if answered else '='}''")]


def answer(qid: int, text: str) -> str:
    with conn() as c:
        c.execute("UPDATE questions SET answer=? WHERE id=?", (text, qid))
        r = c.execute("SELECT hid FROM questions WHERE id=?", (qid,)).fetchone()
    return r["hid"] if r else ""


def spend(usd: float, purpose: str) -> None:
    with conn() as c:
        c.execute("INSERT INTO usage VALUES(?,?,?)", (time.time(), usd, purpose))


def spent_since(ts: float) -> float:
    with conn() as c:
        return c.execute("SELECT COALESCE(SUM(usd),0) FROM usage WHERE ts>?", (ts,)).fetchone()[0]


def mail_is_new(uid: str) -> bool:
    with conn() as c:
        return c.execute("SELECT 1 FROM mails WHERE uid=?", (uid,)).fetchone() is None


def mail_done(uid: str) -> None:
    with conn() as c:
        c.execute("INSERT OR IGNORE INTO mails VALUES(?,?)", (uid, time.time()))


def kv_get(k: str, default: str = "") -> str:
    with conn() as c:
        r = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default


def kv_set(k: str, v) -> None:
    with conn() as c:
        c.execute("INSERT INTO kv VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))
