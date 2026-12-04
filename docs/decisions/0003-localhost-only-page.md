# 0003. Serve the page only to this Mac

> Inferred by /estack:catch-up on 2026-12-03 from the code. The user said this was not a deliberate choice: open to change.

Date: 2026-12-03
Status: accidental

## Context
The page shows the user's applications and lets anyone who can reach it change statuses and make the Mac fetch URLs.

## Options
- Bind to 127.0.0.1 with a Host-header check and a custom POST header.
- Bind to all interfaces with a login.
- A hosted web app with accounts.

## Decision
127.0.0.1 only; reject Host headers other than localhost (DNS rebinding); POSTs need `X-Tracker: 1` (no cross-site writes); pasted links may not point at local or private addresses.

## Why
Not stated by the user. Follows from a single-user personal tool holding private data.

## Consequences
No auth to build. The page can't be opened from a phone or another computer.
