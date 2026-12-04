# Job tracker

Python 3.11, standard library only. Code in `tracker/`, tests in `tests/`, tools in `tools/`, launchd setup in `ops/`.
Personal data lives in the data folder (`$JOBHUNT_DATA`, default `~/job-hunt-data`), never in this public repo.

## How we work on this project

This project uses the eStack plugin (`estack`). Commands: /estack:plan, /estack:start, /estack:frontend-design, /estack:architecture, /estack:build-feature, /estack:fix, /estack:test, /estack:progress, /estack:benchmark, /estack:profile, /estack:observe, /estack:catch-up, /estack:summarize.

- features.json and bugs.json are the source of truth for work. Only the main session updates their status, on main, after a merge.
- Start of every session: read PROGRESS.md, check open PRs and recent merges, run the tests. (No `./init.sh` yet: gap.) If tests fail, fixing them comes first.
- One feature or bug per branch and PR. Write the failing test first.
- Done means: `python3 -m unittest -v` and `python3 tools/check_private.py` pass, and the reviewer found no proven problems. (No linter, type checker, CI or trace check yet: gaps.)
- Never weaken or delete a test to make it pass. If a test looks wrong, stop and ask.
- After any correction from the user, record the lesson: a test or lint rule if possible, otherwise a line here or in PROGRESS.md "Never".
- PRs marked risky in features.json, or touching email access, the data folder or database layout, the commit guard, or link fetching, wait for the user's approval to merge.
- Everything committed is public: the pre-commit guard must stay on (`git config core.hooksPath .githooks`).
- max parallel features: 1
