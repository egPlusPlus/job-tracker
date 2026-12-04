"""Find which public job board each watchlist company uses, and count matching jobs.

Usage: python3 tools/probe_boards.py candidates.json > probe.json
Each candidate: {"company": str, "tier": str, "slugs": [str, ...]}.
Tries Greenhouse, Ashby and Lever with each slug, keeps the first that answers.
"""
import json, os, re, sys, urllib.request, urllib.error
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from concurrent.futures import ThreadPoolExecutor

UA = {"User-Agent": "job-board-probe/0.1"}

from tracker.filters import TITLE_OK, TITLE_BAD, SENIOR, LOC_OK, LOC_NON_US, loc_ok, title_ok, is_senior  # noqa: F401


def get(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
            return json.load(r)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None


def greenhouse(slug):
    d = get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
    if not d or "jobs" not in d:
        return None
    jobs = [(j["title"], (j.get("location") or {}).get("name", "")) for j in d["jobs"]]
    # Some boards put only "Hybrid"/"In-Office" in location; the real cities are in offices.
    if jobs and sum("," in l for _, l in jobs) < len(jobs) / 2:
        full = get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
        if full and "jobs" in full:
            jobs = [(j["title"], "; ".join([(j.get("location") or {}).get("name", "")] + [o.get("name", "") for o in j.get("offices") or []])) for j in full["jobs"]]
    return jobs


def ashby(slug):
    d = get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    if not d or "jobs" not in d:
        return None
    out = []
    for j in d["jobs"]:
        locs = [j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        if j.get("isRemote"):
            locs.append("Remote")
        out.append((j["title"], "; ".join(locs)))
    return out


def lever(slug):
    d = get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if not isinstance(d, list) or not d:
        return None
    return [(j["text"], ", ".join((j.get("categories") or {}).get("allLocations") or [(j.get("categories") or {}).get("location", "")])) for j in d]


def score(jobs):
    match, mid = [], []
    for title, loc in jobs:
        if title_ok(title) and loc_ok(loc):
            match.append(f"{title} | {loc}")
            if not is_senior(title):
                mid.append(f"{title} | {loc}")
    return match, mid


def probe(c):
    for slug in c["slugs"]:
        for ats, fn in (("greenhouse", greenhouse), ("ashby", ashby), ("lever", lever)):
            jobs = fn(slug)
            if jobs:
                match, mid = score(jobs)
                return {**c, "ats": ats, "slug": slug, "total": len(jobs), "match": len(match), "mid": len(mid), "examples": (mid or match)[:3]}
    return {**c, "ats": None, "slug": None, "total": 0, "match": 0, "mid": 0, "examples": []}


if __name__ == "__main__":
    cands = json.load(open(sys.argv[1]))
    with ThreadPoolExecutor(12) as ex:
        res = list(ex.map(probe, cands))
    json.dump(res, sys.stdout, indent=1)
