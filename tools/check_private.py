"""Stop personal data from reaching the repo.

Usage: python3 tools/check_private.py            (check every file git would track)
       python3 tools/check_private.py --staged   (check what is about to be committed; the pre-commit hook runs this)
Fails on data files by name (applications.csv, prefs.json, tracker.db, ...) anywhere outside example/, and on any text
from your data folder's private_terms.txt or any company you applied to (from applications.csv and tracker.db).
Terms listed in the data folder's private_allow.txt are never flagged (for company names that are also ordinary
technical words, such as a tool's name).
"""
import csv
import os
import re
import sqlite3
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.abspath(os.path.expanduser(os.environ.get("JOBHUNT_DATA") or "~/job-hunt-data"))
DATA_FILES = {"applications.csv", "watchlist.csv", "watchlist.md", "prefs.json", "pipeline.md", "skill-gaps.md", "notes.md",
              "private_terms.txt", "private_allow.txt", "known_companies.json", "expected_statuses.json", "emails_labeled.json", "emails_holdout.json"}
DATA_EXT = (".db", ".db-wal", ".db-shm", ".sqlite")
SKIP = {"tools/check_private.py"}  # describes the rules; holds no data


def private_terms(data_dir=DATA_DIR):
    terms = set()
    path = os.path.join(data_dir, "private_terms.txt")
    if os.path.exists(path):
        with open(path) as f:
            terms |= {ln.strip() for ln in f if ln.strip() and not ln.lstrip().startswith("#")}
    apps = os.path.join(data_dir, "applications.csv")
    if os.path.exists(apps):
        with open(apps) as f:
            terms |= {r["company"].strip() for r in csv.DictReader(f) if r.get("company")}
    dbp = os.path.join(data_dir, "tracker.db")
    if os.path.exists(dbp):
        conn = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
        try:
            terms |= {r[0] for r in conn.execute("SELECT DISTINCT company FROM jobs WHERE status NOT IN ('new', 'skipped')")}
        except sqlite3.Error:
            pass
        conn.close()
    allow = set()
    path = os.path.join(data_dir, "private_allow.txt")
    if os.path.exists(path):
        with open(path) as f:
            allow = {ln.strip() for ln in f if ln.strip() and not ln.lstrip().startswith("#")}
    return {t for t in terms if len(t) >= 3 and t not in allow}


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def files(staged):
    if staged:
        for path in git("diff", "--cached", "--name-only", "--diff-filter=ACMR").splitlines():
            yield path, git("show", f":{path}")
    else:
        for path in (git("ls-files") + git("ls-files", "--others", "--exclude-standard")).splitlines():
            full = os.path.join(ROOT, path)
            if os.path.isfile(full):
                with open(full, errors="replace") as f:
                    yield path, f.read()


def check(items, terms):
    pat = re.compile("|".join(rf"(?<![\w@.-]){re.escape(t)}(?![\w-])" for t in sorted(terms, key=len, reverse=True))) if terms else None
    problems = []
    for path, text in items:
        name = os.path.basename(path)
        if not path.startswith("example/") and (name in DATA_FILES or name.endswith(DATA_EXT)):
            problems.append(f"{path}: personal data file; it belongs in {DATA_DIR}")
            continue
        if pat is None or path in SKIP:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for m in pat.finditer(line):
                problems.append(f"{path}:{n}: {m.group(0)!r}")
    return problems


def main(argv):
    terms = private_terms()
    problems = check(files("--staged" in argv), terms)
    if not terms:
        print(f"note: no private terms found in {DATA_DIR}; only file names were checked", file=sys.stderr)
    if problems:
        print("Personal data found; not committing:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
