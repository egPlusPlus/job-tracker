# Architecture

> Inferred by /estack:catch-up on 2026-12-03 from the code; confirm with the user.
> Rendered diagrams (diagram-design) are not drawn yet; the Mermaid below is the source.

## Level 1: System context
```mermaid
flowchart LR
  user([Job seeker]) -->|browser, localhost only| tracker[Job tracker<br/>on the user's Mac]
  tracker -->|public JSON APIs, hourly| boards[(Job boards<br/>Greenhouse, Ashby, Lever)]
  tracker -->|one posting per pasted link| sites[(Posting pages<br/>Workday, amazon.jobs, career sites)]
  claude[Claude with Gmail connector<br/>read-only] -->|messages.json| tracker
  gmail[(User's Gmail)] --> claude
  tracker --- data[(Data folder<br/>~/job-hunt-data, outside the repo)]
```

## Level 2: Containers
```mermaid
flowchart LR
  launchd[launchd<br/>com.jobhunt.scrape, hourly] --> scrape[scraper<br/>tracker.scrape + boards]
  launchd2[launchd<br/>com.jobhunt.web, KeepAlive] --> web[web page + JSON API<br/>tracker.web, 127.0.0.1:8777]
  scrape --> db[(SQLite<br/>tracker.db in data folder)]
  web --> db
  web -->|POST /api/add| link[link reader<br/>tracker.link]
  link --> db
  sync[email sync<br/>Claude task, ops/email_sync_prompt.md] -->|python3 -m tracker.emails| emails[email rules<br/>tracker.emails]
  emails --> db
  prefs[prefs.json, watchlist.csv<br/>data folder or example/] --> scrape
  prefs --> web
  guard[commit guard<br/>tools/check_private.py] -. pre-commit .-> repo[(git repo)]
```

## Level 3: Components

### scraper
- `tracker/boards.py`: one fetcher per board type, each returns normalized jobs or `None` when the board couldn't be read.
- `tracker/scrape.py`: reads the watchlist, fetches boards in parallel, upserts matches, closes jobs missing from boards that
  were read, imports `applications.csv` (`--seed`).
- `tracker/filters.py`, `tracker/score.py`: title and location filters and the fit score, both driven by `prefs.json`.

### web
- `tracker/web.py`: server-rendered HTML tabs, company page, client-side filter and sort, `/api/jobs`, `/api/status`,
  `/api/add`. Binds to 127.0.0.1, rejects foreign Host headers, and requires an `X-Tracker` header on POST.

### email rules
- `tracker/emails.py`: classifies each message (rejected, closed, assessment, next step, incomplete, applied, ignore),
  extracts company, role and deadline, matches it to a job, and applies status changes oldest first. Idempotent by message id.

### link reader
- `tracker/link.py`: reads one posting from Greenhouse, Ashby, Lever, Workday, amazon.jobs or schema.org JobPosting data,
  saves it, and merges an email-only application for the same role.

## Parts
| Part id | What it is | Runs in | Decision records |
|---|---|---|---|
| scraper | Hourly board check and scoring | launchd job on macOS | 0001, 0002, 0004, 0008 |
| web | Local page and JSON API | launchd job on macOS, 127.0.0.1 only | 0001, 0003 |
| emails | Email classification and status rules | CLI, run by the Claude sync task | 0005 |
| link | Add a job from a pasted link | Inside web, or CLI | 0004 |
| db | SQLite database | File in the data folder | 0002, 0006 |
| guard | Personal-data commit guard | git pre-commit hook | 0006, 0007 |

## Decisions
- [0001 Python standard library only](decisions/0001-python-standard-library-only.md)
- [0002 SQLite in a data folder](decisions/0002-sqlite-in-data-folder.md)
- [0003 Page served only to this Mac](decisions/0003-localhost-only-page.md)
- [0004 Public job-board APIs, never LinkedIn](decisions/0004-public-board-apis-not-linkedin.md)
- [0005 Gmail read by Claude, rules in tested code](decisions/0005-gmail-via-claude-rules-in-code.md)
- [0006 Personal data outside the repo](decisions/0006-personal-data-outside-repo.md)
- [0007 Public repo with fresh history](decisions/0007-public-repo-fresh-history.md)
- [0008 Hourly runs with launchd](decisions/0008-launchd-hourly.md)
- [0009 Hand-weighted fit score](decisions/0009-hand-weighted-fit-score.md)
