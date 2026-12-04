# Progress

> Written by /estack:catch-up on 2026-12-03 from the repo and the build chat.

## Current state
- The hourly board check, scoring, local page, company pages, add-by-link and email rules all work; 37 offline tests pass.
- Runs from launchd on the owner's Mac (`ops/install.sh`); personal data lives in the data folder, never in the repo.
- Email sync is manual: Claude runs `ops/email_sync_prompt.md` when asked.

## Working on
Nothing in progress. Last change: add-by-link and two email-matching fixes (579372f).

## Tried and failed
- Reading Workday job APIs repeatedly in a short time: HTTP 429 rate limits (bug-001).
- Guessing the company from an email subject: picked up the job title for Workday senders (fixed, email-03).
- Matching role-less confirmations to the latest application: attached a new application to a closed one (fixed, email-04).

## Learned
- The first scrape is a baseline: its jobs never show as New.
- A board is only allowed to close jobs if it was read successfully this run.
- Older emails never override newer statuses; confirmations never undo later steps.
- Tests run on example/prefs.json; private checks (real emails) skip without the data folder.
- The commit guard flags applied-to company names, so tool names that are also companies go in the data folder's private_allow.txt.

## Next
email-06 (scheduled Gmail sync), then web-12 (job source labels), then ci-01. Open: Docker vs launchd decision.

## Never
- Never edit feature behaviors or verify commands without asking the user.
- Never commit personal data: preferences, watchlist, applications, statuses, emails, names, addresses or applied-to companies.
- Never scrape LinkedIn.
- Never send, reply to, label, archive or delete email; Gmail access is read-only.
- Never submit a job application on the user's behalf.
- Never write to the user's database except through the tracker's own code paths; back it up first for one-off fixes.
