# 0009. Rank jobs with a hand-weighted fit score

> Inferred by /estack:catch-up on 2026-12-03 from the code. The user said this was not a deliberate choice: open to change.

Date: 2026-12-03
Status: accidental

## Context
Hundreds of matching jobs need an order, with a reason for each score.

## Options
- Points for role type, region, level, pay against a floor, posting age, strengths and gaps, set in `prefs.json`.
- A model trained on the user's labels: needs labels first.

## Decision
Hand-picked weights, shown as reasons on every card.

## Why
Not validated: the user hasn't checked the scores against their own judgment.

## Consequences
Easy to explain and tune. Unknown accuracy; feature score-03 tests it against about 50 labeled jobs.
