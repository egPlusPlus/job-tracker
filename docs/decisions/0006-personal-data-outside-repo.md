# 0006. Keep all personal data outside the repo

> Reconstructed by /estack:catch-up on 2026-12-03 from the build chat.

Date: 2026-12-03
Status: accepted

## Context
The code was to become shareable while the user's preferences, watchlist and statuses stay private.

## Options
- Data folder outside the repo (`~/job-hunt-data`, or `$JOBHUNT_DATA`) with committed examples as fallback.
- A git-ignored folder inside the repo: one `git add -f` away from leaking.
- A separate private data repo: possible later for backups.

## Decision
Data folder outside the repo; `example/` as fallback; a pre-commit guard (`tools/check_private.py`) that blocks data files and private terms, plus a test over every tracked file.

## Why
The user: "If I put this into a repo, keep all my data (company preferences, job status, applied) off the repo."

## Consequences
Fresh clones run on example data. The data folder isn't versioned or backed up.
