"""Hourly scrape: read every watchlist board, store matching jobs, mark vanished ones closed.

Usage: python3 -m tracker.scrape            (one run; launchd calls this every hour)
       python3 -m tracker.scrape --seed     (also import applications.csv from the data folder; safe to repeat)
"""
import csv
import datetime as dt
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from . import config, db
from .boards import FETCHERS, http_get
from .filters import is_senior, loc_ok, title_ok
from .score import fill_pay, score

FIELDS = ["company", "tier", "title", "location", "url", "posted_at", "updated_at", "description", "pay_min", "pay_max",
          "pay_text", "deadline", "workplace"]


def watchlist(path=None):
    with open(path or config.WATCHLIST) as f:
        return [r for r in csv.DictReader(f) if r["board_slug"] and r["ats"] in FETCHERS]


def fetch_board(row, get=http_get):
    """Returns (row, jobs or None, error). One retry on failure, after a short pause."""
    for attempt in range(2):
        try:
            jobs = FETCHERS[row["ats"]](row["board_slug"], get=get)
        except Exception as e:  # a malformed board must not stop the run
            jobs, err = None, f"{type(e).__name__}: {e}"
        else:
            err = None if jobs is not None else "board unreadable"
        if jobs is not None:
            return row, jobs, None
        time.sleep(2 if get is http_get else 0)
    return row, None, err


def upsert(conn, row, j, ts, baseline):
    j = fill_pay(dict(j, company=row["company"], tier=row["tier"]))
    sc, reasons, gaps = score(j)
    key = (row["ats"], row["board_slug"], j["job_id"])
    old = conn.execute("SELECT id, is_open FROM jobs WHERE ats=? AND board=? AND job_id=?", key).fetchone()
    vals = [j[f] for f in FIELDS] + [int(is_senior(j["title"])), sc, json.dumps(reasons), json.dumps(gaps)]
    if old:
        conn.execute(f"UPDATE jobs SET {', '.join(f + '=?' for f in FIELDS)}, senior=?, score=?, reasons=?, gaps=?, "
                     "last_seen_at=?, is_open=1, closed_at=NULL WHERE id=?", vals + [ts, old["id"]])
        return False
    conn.execute(f"INSERT INTO jobs (ats, board, job_id, {', '.join(FIELDS)}, senior, score, reasons, gaps, first_seen_at, last_seen_at, baseline) "
                 f"VALUES ({', '.join('?' * (len(FIELDS) + 10))})", list(key) + vals + [ts, ts, int(baseline)])
    return True


def run(conn, rows=None, get=http_get, workers=8):
    rows = rows if rows is not None else watchlist()
    ts = db.now()
    baseline = conn.execute("SELECT COUNT(*) FROM runs WHERE kind='scrape' AND finished_at IS NOT NULL").fetchone()[0] == 0
    run_id = conn.execute("INSERT INTO runs (kind, started_at) VALUES ('scrape', ?)", (ts,)).lastrowid
    conn.commit()
    new = closed = ok = 0
    errors = []
    with ThreadPoolExecutor(workers) as ex:
        results = list(ex.map(lambda r: fetch_board(r, get), rows))
    for row, jobs, err in results:
        if jobs is None:
            errors.append(f"{row['company']} ({row['ats']}/{row['board_slug']}): {err}")
            continue
        ok += 1
        seen = set()
        for j in jobs:
            if title_ok(j["title"]) and loc_ok(j["location"]):
                seen.add(j["job_id"])
                new += upsert(conn, row, j, ts, baseline)
        # Only boards read successfully can close jobs; a failed fetch leaves them alone.
        open_ids = conn.execute("SELECT id, job_id FROM jobs WHERE ats=? AND board=? AND is_open=1", (row["ats"], row["board_slug"])).fetchall()
        for r in open_ids:
            if r["job_id"] not in seen:
                conn.execute("UPDATE jobs SET is_open=0, closed_at=? WHERE id=?", (ts, r["id"]))
                closed += 1
    conn.execute("UPDATE runs SET finished_at=?, ok=?, failed=?, new_jobs=?, closed_jobs=?, errors=? WHERE id=?",
                 (db.now(), ok, len(errors), new, closed, json.dumps(errors), run_id))
    conn.commit()
    return {"boards_ok": ok, "boards_failed": len(errors), "new": new, "closed": closed, "errors": errors, "baseline": baseline}


# --- applications.csv import -------------------------------------------------------------

CSV_STATUS = {"No response": "applied", "Recruiter call": "interviewing", "Assessment": "next_step", "Assessment expired": "closed",
              "Questionnaire done": "applied", "Interviewed": "interviewing", "Rejected": "rejected",
              "Closed by employer": "closed", "Not submitted": "shortlisted"}


def words(s):
    return set(re.findall(r"[a-z0-9]+", (s or "").lower())) - {"software", "engineer", "the", "and", "of", "a", "-"}


def find_job(conn, company, role, job_id=""):
    rows = conn.execute("SELECT id, job_id, title FROM jobs WHERE lower(company)=lower(?) AND ats!='tracked'", (company,)).fetchall()
    for r in rows:
        if job_id and job_id == r["job_id"]:
            return r["id"]
    want = words(role)
    best = max(rows, key=lambda r: len(want & words(r["title"])) / max(1, len(want | words(r["title"]))), default=None)
    if best and want and len(want & words(best["title"])) / len(want | words(best["title"])) >= 0.6:
        return best["id"]
    return None


def tracked_row(conn, company, role, ts, **extra):
    """A job that isn't (or is no longer) on a watched board, e.g. an application found in Gmail."""
    key = ("tracked", re.sub(r"[^a-z0-9]+", "-", company.lower()), re.sub(r"[^a-z0-9]+", "-", (role or "unknown").lower()).strip("-"))
    r = conn.execute("SELECT id FROM jobs WHERE ats=? AND board=? AND job_id=?", key).fetchone()
    if r:
        return r["id"], False
    cur = conn.execute("INSERT INTO jobs (ats, board, job_id, company, title, first_seen_at, last_seen_at, baseline, is_open, senior, url, notes) "
                       "VALUES (?,?,?,?,?,?,?,1,1,?,?,?)",
                       key + (company, role or "(role unknown)", ts, ts, int(is_senior(role or "")), extra.get("url", ""), extra.get("notes", "")))
    return cur.lastrowid, True


def seed_applications(conn, path=None):
    """Import applications.csv from the data folder, if there is one."""
    n = 0
    path = path or config.APPLICATIONS
    if not os.path.exists(path):
        return 0
    with open(path) as f:
        apps = list(csv.DictReader(f))
    for a in apps:
        ts = (a["status_date"] or a["applied"]) + "T12:00:00+00:00"
        jid = find_job(conn, a["company"], a["role"], a["job_id"])
        if jid is None:
            jid, _ = tracked_row(conn, a["company"], a["role"], a["applied"] + "T12:00:00+00:00", notes=a["notes"])
        if not conn.execute("SELECT 1 FROM status_log WHERE job=? AND status='applied' AND source='applications.csv'", (jid,)).fetchone():
            conn.execute("INSERT INTO status_log VALUES (?,?,?,?)", (jid, a["applied"] + "T12:00:00+00:00", "applied", "applications.csv"))
        cur = conn.execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()["status"]
        if cur == "new":  # never override a status that came later (from email or the page)
            db.set_status(conn, jid, CSV_STATUS.get(a["status"], "applied"), "applications.csv", at=ts, thread=a["gmail_thread"] or None)
            conn.execute("UPDATE jobs SET notes=COALESCE(NULLIF(notes,''), ?) WHERE id=?", (a["notes"], jid))
            n += 1
    conn.commit()
    return n


def main(argv):
    hour = dt.datetime.now().hour
    if config.SCRAPE_HOURS is not None and hour not in config.SCRAPE_HOURS and "--force" not in argv:
        print(f"outside scrape hours ({hour}); skipping")
        return 0
    conn = db.connect()
    t = time.time()
    res = run(conn)
    if "--seed" in argv:
        res["seeded"] = seed_applications(conn)
    res["seconds"] = round(time.time() - t, 1)
    print(json.dumps(res, indent=1))
    return 0 if res["boards_ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
