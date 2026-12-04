# 0002. Store jobs and statuses in SQLite

> Reconstructed by /estack:catch-up on 2026-12-03; confirmed by the user.

Date: 2026-12-03
Status: accepted

## Context
About 2,000 jobs, one user, one machine, hourly writes plus occasional page writes.

## Options
- SQLite file (WAL mode): no server.
- Postgres in Docker: eStack's default, but a server to keep running.
- CSV files: the original tracker, no safe concurrent writes.

## Decision
SQLite with WAL, one file `tracker.db` in the data folder.

## Why
Confirmed as a deliberate choice by the user on 2026-12-03 (no further reason given). A single-user local tool doesn't need a database server.

## Consequences
Easy backups (copy the file). Rules out sharing the data between machines without extra work.
