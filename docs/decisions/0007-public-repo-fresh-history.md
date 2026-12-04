# 0007. Publish the code as a new public repo with fresh history

> Reconstructed by /estack:catch-up on 2026-12-03 from the build chat.

Date: 2026-12-03
Status: accepted

## Context
The original private repo's history contained the user's data, so it couldn't be made public.

## Options
- New public repo from the cleaned tree, one fresh commit.
- Rewrite the old repo's history: risky and easy to get wrong.

## Decision
New public repo; commits use the GitHub no-reply address; the old private repo keeps its history.

## Why
The user: "Make it a new public repo".

## Consequences
Anything committed here is public. The guard runs before every commit.
