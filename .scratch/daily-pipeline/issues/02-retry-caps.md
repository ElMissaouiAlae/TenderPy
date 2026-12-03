# 02: Retry failed downloads and indexing, up to 3 attempts each

**What to build:** A tender whose download or indexing failed is retried on later runs, until it has failed the same stage 3 times. After that it is an **abandoned tender** and is skipped. Download attempts and indexing attempts are counted separately. See `.scratch/daily-pipeline/spec.md`.

**Blocked by:** 01

**Status:** ready-for-agent

- [ ] Alembic migration adds `download_attempts` and `index_attempts` (non-null integers, default 0) to `tender_records`
- [ ] Moving a tender to `DOWNLOADING` adds 1 to `download_attempts`. Moving it to `CHUNKING` adds 1 to `index_attempts`
- [ ] The crawl run also downloads tenders that are `FAILED` before upload (`last_status` is `DISCOVERED`, or the legacy `DOWNLOADING`) with `download_attempts < 3`
- [ ] Indexing selection excludes tenders with `index_attempts >= 3`
- [ ] The summary line adds tenders newly abandoned at download and at indexing
- [ ] Integration test against real Postgres for the selection: failed before upload below and at the cap, legacy `last_status = DOWNLOADING`, failed after upload below and at the cap. Rows are cleaned up afterwards
- [ ] Unit test with fakes: a tender that keeps failing is tried 3 times across 3 runs, then skipped

## Comments
