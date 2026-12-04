"""Build watchlist.csv and watchlist.md (in your data folder) from probe results.

Usage: python3 tools/probe_boards.py ~/job-hunt-data/sources/watchlist_candidates.json > probe.json
       python3 tools/build_watchlist.py probe.json
Reads sources/career_site_companies.csv and applications.csv (to flag recent rejections) from the data folder.
"""
import csv, datetime, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tracker import config  # noqa: E402

D = lambda name: os.path.join(config.DATA_DIR, name)  # noqa: E731
today = datetime.date.today().isoformat()

probe = json.load(open(sys.argv[1]))
career_path = D("sources/career_site_companies.csv")
career = list(csv.DictReader(open(career_path))) if os.path.exists(career_path) else []
TIER = lambda t: "AI" if t.lower() == "ai" else t[:1].upper() + t[1:]  # noqa: E731
ORDER = list(dict.fromkeys(TIER(x["tier"]) for x in probe))  # tiers in the order the candidates list them

# Most recent rejection per company, from the application tracker.
rejected = {}
for row in (csv.DictReader(open(config.APPLICATIONS)) if os.path.exists(config.APPLICATIONS) else []):
    if row["status"] == "Rejected":
        key = row["company"].lower()
        rejected[key] = max(rejected.get(key, ""), row["status_date"])


def flag(company):
    d = rejected.get(company.lower())
    return f"Rejected {d}" if d else ""


found = [x for x in probe if x["ats"]]
missing = sorted(x["company"] for x in probe if not x["ats"] and x["company"] not in {c["company"] for c in career})

with open(D("watchlist.csv"), "w", newline="") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["company", "tier", "ats", "board_slug", "mid_level_matches", "recent_rejection", "checked"])
    for x in sorted(found, key=lambda x: (ORDER.index(TIER(x["tier"])), x["company"])):
        w.writerow([x["company"], TIER(x["tier"]), x["ats"], x["slug"], x["mid"], flag(x["company"]), today])
    for c in career:
        w.writerow([c["company"], c["tier"], f"career site ({c['where']})", "", "", flag(c["company"]), today])

md = [
    "# Company watchlist", "",
    f"Built {today}. The daily job finder checks these companies' public job boards directly, so it doesn't need to touch LinkedIn.", "",
    "**Mid-level matches** counts openings whose title and location pass the filters in prefs.json, without a senior title. "
    "Counts come from titles and locations only, before reading each posting.", "",
    "**Recent rejection** marks companies that turned you down in this search; their other roles are still watched.", "",
    "To add a company, add it to `sources/watchlist_candidates.json` (board on Greenhouse, Ashby or Lever) or "
    "`sources/career_site_companies.csv` (own career site) in the data folder, then rerun the two scripts in `tools/`.", "",
]
groups = {}
for x in found:
    groups.setdefault(TIER(x["tier"]), []).append(x)
for t in ORDER:
    rows = sorted(groups.get(t, []), key=lambda x: (-x["mid"], x["company"]))
    md += [f"## {t}: public job board ({len(rows)})", "", "| Company | Board | Mid-level matches | Recent rejection | Example opening |", "|---|---|---|---|---|"]
    for x in rows:
        ex = (x["examples"][0].split(" | ")[0] if x["examples"] else "").replace("|", "/")
        md.append(f"| {x['company']} | {x['ats']} | {x['mid']} | {flag(x['company'])} | {ex} |")
    md.append("")
md += [f"## Career site only ({len(career)})", "", "No public job-board feed. The LinkedIn alerts cover these, or Claude checks the career site directly.", "",
       "| Company | Tier | Where jobs are posted | Recent rejection | Note |", "|---|---|---|---|---|"]
for c in career:
    md.append(f"| {c['company']} | {c['tier']} | {c['where']} | {flag(c['company'])} | {c['note']} |")
md += ["", "## Not found", "", "No public board found: " + ", ".join(missing) + ". Add them to the career-site list if you want them watched.", ""]
open(D("watchlist.md"), "w").write("\n".join(md))
print(f"{len(found)} boards, {len(career)} career-site, {sum(x['mid'] for x in found)} mid-level matches")
