# 03: Pick up interrupted tenders and stop at the time budget

**What to build:** A tender left at `DOWNLOADING`, `CHUNKING`, `CHUNKED` or `EMBEDDING` by a killed run is retried on the next run, and the retry uses up an attempt for that stage. Indexing starts no new tender once `RUN_TIME_BUDGET_MINUTES` has passed since the run started, but it finishes the one in progress. See `.scratch/daily-pipeline/spec.md`.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] Each stage records its start time from the injected clock. The crawl run's download selection also returns `DOWNLOADING` tenders whose `updated_at` is before that time
- [ ] Indexing selection also returns `CHUNKING`, `CHUNKED` and `EMBEDDING` tenders whose `updated_at` is before that time, subject to the `index_attempts` cap
- [ ] Indexing checks the elapsed time before each tender and stops starting new ones once the budget has passed
- [ ] The summary line adds tenders not reached because of the time budget
- [ ] Integration test against real Postgres: interrupted tenders older and newer than the run start, for each in-progress status. Rows are cleaned up afterwards
- [ ] Unit test with a fake clock: the budget stops new work and finishes the tender already started

## Comments
