# 01: `python -m pipeline` runs a crawl run, then indexing

**What to build:** An operator runs `python -m pipeline` locally against their `.env`. It discovers tenders published over the last `CRAWL_WINDOW_DAYS` days (Moroccan local dates) and downloads the DCE archive of every `DISCOVERED` tender. Then it indexes every tender that is ready, with no limit unless `INDEX_LIMIT` is set. It ends with one summary line and exits 0. If a stage crashes, it exits non-zero, and indexing still runs after a crashed crawl run. See `.scratch/daily-pipeline/spec.md`.

**Blocked by:** none

**Status:** done

- [x] `Settings` gains `SOURCE_BASE_URL`, `REQUEST_DELAY_SECONDS` (default 1.5), `CRAWL_WINDOW_DAYS` (default 3), `INDEX_LIMIT` (default unset) and `RUN_TIME_BUDGET_MINUTES` (default 360), all optional. `integration_tests/config.py` reads the base URL and delay from `Settings`
- [x] The `pipeline` package is added to the setuptools `include` list. Its run function takes its collaborators (discovery, downloader factory, indexing pipeline, repository, clock) as parameters. `python -m pipeline` wires up the real ones
- [x] Crawl run: discovery over the window, then a download for every `DISCOVERED` tender, not just this run's. A failed download sets `FAILED` with `last_status = DISCOVERED` and doesn't stop the run
- [x] Indexing selection takes an optional limit, with no limit when it isn't given. `python -m indexing --limit N` still works
- [x] Exit code 0 when both stages complete, even if some tenders failed. Non-zero when either stage crashed. Indexing runs after a crashed crawl run
- [x] One summary log line at the end with discovered, downloaded, download failures, indexed and indexing failures
- [x] Unit tests with fakes: a download failure gives exit 0; a crashed crawl run still runs indexing and gives non-zero; the summary counts. Settings tests for the new defaults and overrides
- [x] Manually run against real data with `CRAWL_WINDOW_DAYS=1 INDEX_LIMIT=2`

## Comments
