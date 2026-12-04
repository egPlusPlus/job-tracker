"""Where your data lives and the preferences read from it.

Nothing personal is in the repo. Your preferences, watchlist, applications and the database live in a data folder
outside it: $JOBHUNT_DATA, or ~/job-hunt-data by default. Any file missing there falls back to example/.
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLE_DIR = os.path.join(ROOT, "example")
DATA_DIR = os.path.abspath(os.path.expanduser(os.environ.get("JOBHUNT_DATA") or "~/job-hunt-data"))


def data_file(name, fallback=True):
    """Path to `name` in the data folder; the example copy if it isn't there (and fallback is on)."""
    path = os.path.join(DATA_DIR, name)
    if os.path.exists(path) or not fallback:
        return path
    ex = os.path.join(EXAMPLE_DIR, name)
    return ex if os.path.exists(ex) else path


def load_prefs(path=None):
    with open(path or data_file("prefs.json")) as f:
        return json.load(f)


PREFS = load_prefs()
DB_PATH = os.environ.get("TRACKER_DB") or os.path.join(DATA_DIR, "tracker.db")
WATCHLIST = data_file("watchlist.csv")
APPLICATIONS = data_file("applications.csv", fallback=False)

PAY_FLOOR = PREFS["pay_floor"]                    # jobs listing a max below this drop out of "To apply"
TO_APPLY_MIN_SCORE = PREFS["to_apply_min_score"]  # fit score needed to show up in "To apply"
SHOW_NO_PAY = PREFS.get("show_no_pay", True)      # show jobs that list no pay range (flagged "no pay listed")
HIDE_SENIOR = PREFS.get("hide_senior", True)      # keep senior/staff/principal titles out of "To apply" (still in "All open")
SCRAPE_HOURS = PREFS.get("scrape_hours")          # None = every hour; or a list of hours, e.g. [11, 12, 13, 14]
NEW_WINDOW_HOURS = PREFS.get("new_window_hours", 48)  # how long a job stays in the "New" tab
PORT = int(os.environ.get("TRACKER_PORT") or os.environ.get("PORT") or "8777")
