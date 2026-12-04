# Job hunt tracker

Checks the public job boards (Greenhouse, Ashby, Lever) of companies you choose every hour, ranks the matching jobs
for fit, and tracks each application's status from your email. Everything runs on your Mac; the page is only reachable
from it.

## Your data stays out of this repo

The repo holds code only. Your preferences, watchlist, applications and the database live in a **data folder**
outside it: `~/job-hunt-data` by default, or wherever `JOBHUNT_DATA` points.

| File in the data folder | What it holds |
|---|---|
| `prefs.json` | Cities and their points, pay floor, role types, title filters, your strengths and gaps (start from [example/prefs.json](example/prefs.json)) |
| `watchlist.csv` | Companies to check, with each one's board (start from [example/watchlist.csv](example/watchlist.csv)) |
| `applications.csv` | Optional: applications to import once with `--seed` |
| `tracker.db` | Every job and status (created on the first run) |
| `private_terms.txt` | Your name, email, address and anything else the commit guard should block |
| `sources/`, `fixtures/` | Inputs for the watchlist tools, and your own labeled emails for extra checks |

Any file missing from the data folder falls back to the copy in `example/`, so a fresh clone runs as is.

**Commit guard.** Run this once per clone:

```bash
git config core.hooksPath .githooks
```

From then on every commit is checked by [tools/check_private.py](tools/check_private.py). It refuses data files by
name, the text in `private_terms.txt`, and the name of any company you have applied to (read from your data folder).
Run `python3 tools/check_private.py` to check the whole repo.

## Commands

| Command | What it does |
|---|---|
| `python3 -m tracker.scrape` | Check every board once (`--seed` also imports `applications.csv`) |
| `python3 -m tracker.web` | Run the page at http://127.0.0.1:8777 |
| `python3 -m tracker.gmail_sync` | Sync job emails now (`--check` shows whether Claude Code can see the Gmail tools) |
| `python3 -m tracker.emails messages.json` | Apply job emails (fetched by the sync in [ops/email_sync_prompt.md](ops/email_sync_prompt.md)) |
| `sh ops/install.sh` / `sh ops/uninstall.sh` | Run the hourly check and the page in the background (launchd), or stop them |
| `python3 -m unittest -v` | Offline checks on example data; checks on your own emails also run when your data folder has them |
| `python3 tools/probe_boards.py candidates.json` then `python3 tools/build_watchlist.py probe.json` | Find companies' boards and rebuild `watchlist.csv` |

The page has tabs for **Next steps** (interviews, assessments, questionnaires; soonest deadline first), **To apply**
(newest posting first), **New**, **Applied**, **Rejected & closed** and **Skipped**. Each job's fit score shows its
reasons: role type, location, level, pay against your floor, posting age, and which strengths and gaps the description mentions.

**Check boards now** and **Sync email** at the top of the page run the same jobs on demand. The page reloads itself
after every new board check or sync (hourly, from a button, or from another tab), keeping your filters and scroll position,
unless you're typing.

Email sync runs [Claude Code](https://claude.com/claude-code) headless with your claude.ai Gmail connector. Claude gets no
shell or file tools and only the two Gmail tools that read (search and open a thread); every Gmail tool that could change
your mailbox is denied by name. Claude Code must be signed in (`claude`, then `/login`). If your connector's tools have a
different prefix than `mcp__claude_ai_Gmail__`, set `"gmail_tool_prefix"` in your `prefs.json`.
