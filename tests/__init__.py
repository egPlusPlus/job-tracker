"""The tests run on example/prefs.json, never on your own preferences or database.
Checks against your real emails live in your data folder and run only when it is there (see PrivateDataChecks)."""
import os

PRIVATE_DIR = os.path.abspath(os.path.expanduser(os.environ.get("JOBHUNT_DATA") or "~/job-hunt-data"))
os.environ["JOBHUNT_DATA"] = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "example")
os.environ.pop("TRACKER_DB", None)
