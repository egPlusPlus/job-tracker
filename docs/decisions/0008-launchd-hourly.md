# 0008. Run the hourly check and the page with launchd

> Reconstructed by /estack:catch-up on 2026-12-03 from the build chat.

Date: 2026-12-03
Status: accepted

## Context
The user: "I want the scraper to work every hour." It has to survive reboots and sleep on a Mac.

## Options
- launchd agents (`ops/install.sh`): built into macOS.
- cron: deprecated on macOS, no restart of the page.
- Docker Compose: eStack's rule for servers, but a container runtime always running for a personal tool.

## Decision
Two launchd agents: `com.jobhunt.scrape` (every 3600 s) and `com.jobhunt.web` (KeepAlive), installed from the repo folder, logs in the data folder.

## Why
Asked for by the user; launchd chosen as the macOS-native way. Docker was not discussed.

## Consequences
Mac-only. Missed runs while asleep run on wake. Deviates from eStack's Docker rule (see the gap report).
