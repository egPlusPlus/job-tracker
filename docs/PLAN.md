# Job tracker

> Reconstructed by /estack:catch-up on 2026-12-03; purpose and users confirmed by the user the same day.

## Problem
A job seeker applying to many companies has to check dozens of company job boards by hand to catch new postings early,
and keep track of where they applied and what each employer replied, spread across an inbox. LinkedIn can't be scraped,
so its alerts miss companies and arrive late. The cost is missed postings, duplicate applications, and next steps
(interviews, assessments, questionnaires) buried in email past their deadlines.

## Users
One person running their own job search on their own Mac. They open a local page to decide what to apply to next and
to see what is waiting on them. Anyone else can clone the repo and run it with their own data folder.

## What we're building
A local tool that checks the public job boards (Greenhouse, Ashby, Lever) of a watchlist of companies every hour, keeps
the jobs that match the user's role and location filters, ranks them with an explained fit score, and shows them on a
page served only to this Mac. Application status comes from the user's job emails (read-only, through Claude's Gmail
connector feeding tested rules in code), from the page, and from pasted job links whose details are read automatically.
The user's preferences, watchlist and statuses live in a data folder outside the repo, so the code can be public.

## Success criteria
- Every matching posting on a watched board is on the page within about an hour of being published (coverage test:
  every posting that passes the filters is stored; nothing else).
- No application is lost or duplicated: each confirmation, rejection or next-step email lands on the right job, and
  re-running a sync changes nothing.
- Next steps with deadlines are listed first, soonest deadline on top.
- Nothing personal is ever committed to the repo (commit guard plus a test over every tracked file).
- *Open:* a measurable bar for the fit score (see Open questions).

## Non-goals
- Scraping LinkedIn, or reading any site that forbids automated access.
- Submitting applications. The tool tracks; the user applies.
- Sending, labeling or deleting email. Email access is read-only.
- Multiple users, accounts, or hosting the page anywhere but the user's own Mac.

## Riskiest assumption
That the fit score ranks jobs the way the user would. The weights were picked by hand and have never been checked
against the user's own judgment. The test: label about 50 jobs good or bad and compare with the score (feature score-03).

## Open questions
- What fit-score agreement counts as good enough (e.g. 80% of jobs the user labels "good" score at or above the To apply bar)? User decides.
- Should the Gmail sync run on a schedule without being asked (feature email-06)? User decides; it reads their email.
- License for the public repo (none yet: others can read but not reuse the code). User decides.
- Whether eStack's Docker and OpenTelemetry rules apply to a single-user local tool (see the gap report). User decides.
