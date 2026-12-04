"""SQLite storage. One file (tracker.db, not committed); every write path is safe to repeat."""
import datetime as dt
import json
import os
import sqlite3

from . import config

STATUSES = ["new", "shortlisted", "applied", "next_step", "interviewing", "offer", "rejected", "closed", "skipped"]
ACTIVE = ("applied", "next_step", "interviewing", "offer")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY,
  ats TEXT NOT NULL, board TEXT NOT NULL, job_id TEXT NOT NULL,
  company TEXT NOT NULL, tier TEXT, title TEXT NOT NULL, location TEXT, url TEXT,
  posted_at TEXT, updated_at TEXT, description TEXT,
  pay_min INTEGER, pay_max INTEGER, pay_text TEXT, deadline TEXT, workplace TEXT,
  senior INTEGER DEFAULT 0, score INTEGER DEFAULT 0, reasons TEXT DEFAULT '[]', gaps TEXT DEFAULT '[]',
  first_seen_at TEXT, last_seen_at TEXT, baseline INTEGER DEFAULT 0,
  is_open INTEGER DEFAULT 1, closed_at TEXT,
  status TEXT DEFAULT 'new', status_at TEXT, next_action TEXT, next_deadline TEXT,
  gmail_thread TEXT, notes TEXT,
  UNIQUE (ats, board, job_id)
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, is_open);
CREATE INDEX IF NOT EXISTS jobs_company ON jobs(company);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, kind TEXT, started_at TEXT, finished_at TEXT,
  ok INTEGER DEFAULT 0, failed INTEGER DEFAULT 0, new_jobs INTEGER DEFAULT 0, closed_jobs INTEGER DEFAULT 0, errors TEXT DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS emails (
  message_id TEXT PRIMARY KEY, thread_id TEXT, date TEXT, sender TEXT, subject TEXT,
  label TEXT, deadline TEXT, company TEXT, job INTEGER REFERENCES jobs(id), summary TEXT
);
CREATE TABLE IF NOT EXISTS status_log (
  job INTEGER REFERENCES jobs(id), at TEXT, status TEXT, source TEXT
);
"""


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def connect(path=None):
    path = path or config.DB_PATH
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def set_status(conn, job, status, source, at=None, next_action=None, next_deadline=None, thread=None):
    assert status in STATUSES, status
    at = at or now()
    conn.execute("UPDATE jobs SET status=?, status_at=?, next_action=?, next_deadline=?, gmail_thread=COALESCE(?, gmail_thread) WHERE id=?",
                 (status, at, next_action, next_deadline, thread, job))
    conn.execute("INSERT INTO status_log VALUES (?,?,?,?)", (job, at, status, source))


def row_dict(r):
    d = dict(r)
    for k in ("reasons", "gaps"):
        if k in d and isinstance(d[k], str):
            d[k] = json.loads(d[k] or "[]")
    return d
