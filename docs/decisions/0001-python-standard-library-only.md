# 0001. Use Python with the standard library only

> Inferred by /estack:catch-up on 2026-12-03 from the code. The user said this was not a deliberate choice: open to change.

Date: 2026-12-03
Status: accidental

## Context
The tracker needed an HTTP client, a small web server, SQLite and JSON, and had to run unattended on a Mac from launchd.

## Options
- Python standard library only: nothing to install, runs with the system's Python 3.11.
- Python with packages (FastAPI, requests, SQLAlchemy): nicer APIs, but a virtualenv to manage under launchd.
- TypeScript/Node: another runtime to keep installed.

## Decision
Python 3.11, standard library only (`http.server`, `urllib`, `sqlite3`, `unittest`).

## Why
Not stated by the user. Likely: zero setup for a personal tool, and nothing that can break when launchd runs it.

## Consequences
No dependency updates to manage. Harder: no linter or type checker configured, a hand-rolled HTTP server and HTML templates.
