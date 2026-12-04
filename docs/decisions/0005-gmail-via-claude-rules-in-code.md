# 0005. Read Gmail through Claude, decide status in tested code

> Reconstructed by /estack:catch-up on 2026-12-03 from the build chat.

Date: 2026-12-03
Status: accepted

## Context
The user asked to "keep track of the status of jobs by scraping my email, prioritize ones with next steps and deadlines". Gmail access has to be read-only.

## Options
- A Claude scheduled task with the Gmail connector fetches messages; `tracker/emails.py` classifies them with fixed rules.
- Gmail API with OAuth from the tracker itself: credentials to store and refresh.
- Ask a model to judge each email: not testable with specific assertions.

## Decision
Claude fetches (read-only) per `ops/email_sync_prompt.md`; rules in code decide labels, companies, roles and deadlines, tested on labeled emails.

## Why
Chosen in the /estack:advise round and approved with "Build it". Rules in code can be tested; Claude never sends, labels or deletes mail.

## Consequences
The sync runs only when Claude runs it (manually so far; a schedule is feature email-06). New email wording can need new rules.
