# 0004. Read public job-board APIs, never LinkedIn

> Reconstructed by /estack:catch-up on 2026-12-03 from the build chat.

Date: 2026-12-03
Status: accepted

## Context
Finding new postings early without LinkedIn, which can't be scraped.

## Options
- Public JSON APIs of Greenhouse, Ashby and Lever boards for a watchlist of companies (hourly).
- Scraping LinkedIn: ruled out.
- Company career sites one by one: only for single pasted links (Workday, amazon.jobs, schema.org JobPosting).

## Decision
Public board APIs for the watchlist; single-posting readers for pasted links; LinkedIn links are refused.

## Why
The user asked: "What can you build for me? Since I can't scrape linkedin", and set the rule not to scrape LinkedIn.

## Consequences
Companies without a public board are only covered by pasted links. Board APIs can change without notice; a failed board closes nothing.
