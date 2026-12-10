# Spec: Daily pipeline on AWS

Status: ready-for-agent

## Problem Statement

TenderPy only gets new tenders when someone runs it by hand. The only code that discovers tenders and downloads their DCE archives is an integration test (`integration_tests/date_range_search.py`), which downloads just 5 tenders and searches only the last 2 days. Indexing is a separate manual command (`python -m indexing --limit N`). As a result:

- **The data goes stale.** The Insights figures, closing-soon lists and search are only as recent as the last manual run.
- **Failures are permanent.** If a tender's download fails, nothing ever picks it up again. If a tender fails indexing, it is retried on every run with no limit, so a DCE archive that can never be read is retried forever.
- **Interrupted work is lost.** If the process dies partway through, tenders are left at `DOWNLOADING`, `CHUNKING`, `CHUNKED` or `EMBEDDING`, and no step ever selects them again.
- **Nobody hears about a broken run.**

## Solution

A new command, `python -m pipeline`, runs the full daily pipeline once:

1. **Crawl run**: discover tenders published in the last 3 days (Moroccan local dates), then fetch the DCE archive for every tender that needs one, taking each as far as `UPLOADED`.
2. **Indexing**: index every tender that is ready.

Failed and interrupted tenders are retried on later runs, up to 3 attempts per stage. After that, a tender is an **abandoned tender**. The run has a time budget, writes a one-line summary at the end, and exits non-zero only when a whole stage crashes.

On AWS, EventBridge Scheduler starts the command every day at 02:00 Africa/Casablanca as one ECS Fargate task. The task's Docker image already contains the bge-m3 weights. `DB_URL` comes from Secrets Manager, and S3 access comes from the task's IAM role. A crashed run sends an email through SNS. All of the infrastructure is AWS CDK (Python) in `infra/`, and you deploy it with `cdk deploy`. See ADR 0002.

## User Stories

1. As a business user, I want tenders published yesterday to be in TenderPy the next morning, so that Insights and search reflect the current market.
2. As a business user, I want new tenders' DCE archives to be searchable the next morning, so that I can search their content without asking anyone to run anything.
3. As an operator, I want the pipeline to run every day without me, so that I don't have to remember to run it.
4. As an operator, I want each run to search the last 3 days, so that one missed or failed run loses nothing.
5. As an operator, I want a tender found again by a later run to be updated rather than duplicated, so that overlapping windows are safe.
6. As an operator, I want a tender whose download failed to be retried on later runs, so that a temporary error on the source platform doesn't lose the tender.
7. As an operator, I want retries to stop after 3 failed attempts at the same stage, so that a broken archive isn't fetched or indexed every night forever.
8. As an operator, I want download attempts and indexing attempts counted separately, so that one stage's failures don't use up the other stage's attempts.
9. As an operator, I want tenders left mid-step by a killed run to be picked up again, so that a crash never strands a tender.
10. As an operator, I want a run to stop starting new indexing work once its time budget is used up, so that a slow night can't run into the next one.
11. As an operator, I want an email when a run crashes, so that I know when the pipeline is broken.
12. As an operator, I want no email when only some tenders fail, so that one bad archive doesn't email me every night.
13. As an operator, I want a summary line at the end of every run (tenders discovered, downloaded, indexed, failed, abandoned, left for the next run), so that I can see what a run did from its logs.
14. As an operator, I want logs kept in CloudWatch for 30 days, so that I can look into a bad run after the fact.
15. As an operator, I want the database password kept in Secrets Manager and no AWS keys in the task, so that no credentials end up in the image or the task definition.
16. As an operator, I want to be able to change the request delay, the index limit and the time budget without a code change, so that I can tune a run from configuration.
17. As an operator, I want the infrastructure defined in code in this repo, so that I can rebuild it or change it with a reviewed diff.
18. As a developer, I want to be able to run the same command locally against my `.env`, so that I can debug a run without AWS.

## Implementation Decisions

**The command**
- A new package `pipeline` (added to the setuptools `include` list) with `python -m pipeline`. It runs the crawl run and then indexing, both in the same process.
- Indexing runs even if the crawl run crashed, on whatever is already ready.
- Exit code: 0 when both stages completed, even if some tenders failed. Non-zero when either stage crashed as a whole, for example when the search request fails, the database is unreachable or S3 is unreachable.
- At the end, one summary log line with counts: discovered, downloaded, download failures, newly abandoned at download, indexed, indexing failures, newly abandoned at indexing, and tenders not reached because of the time budget.
- `python -m indexing --limit N` stays as it is for manual use.

**Settings** (all optional env vars on `Settings`, read by `Settings.from_env()`)
- `SOURCE_BASE_URL`: the source platform's base URL. Defaults to the current value in `integration_tests/config.py`.
- `REQUEST_DELAY_SECONDS`: delay between requests to the source platform. Defaults to 1.5, the current value.
- `CRAWL_WINDOW_DAYS`: defaults to 3.
- `INDEX_LIMIT`: unset by default, which means no limit.
- `RUN_TIME_BUDGET_MINUTES`: defaults to 360.
- `integration_tests/config.py` reads the base URL and delay from `Settings` instead of defining its own constants.

**Crawl run**
- Discovery searches publication dates from today − (`CRAWL_WINDOW_DAYS` − 1) to today, where today is the Moroccan local date. With the default of 3, that is today plus the two days before it. `DiscoveryOrchestrator.discover` already updates tenders it finds again (`save_many` upsert), and it doesn't change their status.
- After discovery, the crawl run downloads every tender that needs a DCE archive, not just the ones found in this run:
  - `DISCOVERED`;
  - `FAILED` before upload (`last_status` is `DISCOVERED`, or `DOWNLOADING` for rows written by the old integration test) with `download_attempts < 3`;
  - interrupted at `DOWNLOADING` (see below).
- Moving a tender to `DOWNLOADING` adds 1 to `download_attempts` and clears `last_status`. A failed download sets `FAILED` with `last_status = DISCOVERED`, the last step that succeeded, as the `CONTEXT.md` definition of last status requires.
- One tender's download failing never stops the crawl run.

**Indexing**
- The selection changes from `find_for_indexing(limit)` to a version that takes an optional limit (no limit when not given) and also selects interrupted tenders. It excludes tenders with `index_attempts >= 3`.
- Moving a tender to `CHUNKING` adds 1 to `index_attempts`. The existing pipeline already clears `last_status` at that point.
- Time budget: before starting each tender, the pipeline checks the time since the run started. Once that is past `RUN_TIME_BUDGET_MINUTES`, it starts no more tenders. A tender that has already started is finished. The crawl run is not budgeted.

**Attempt counters**
- One Alembic migration adds `download_attempts` and `index_attempts` to `tender_records`: non-null integers, default 0. Existing rows start at 0.
- An **abandoned tender** is `FAILED` with the attempt count for its failed stage at 3 or more. There is no new status. The cap of 3 is a constant in the code, not a setting.

**Interrupted tenders**
- At the start of each stage, the run records its start time. A tender at `DOWNLOADING` whose `updated_at` is before that time is treated as if it had failed at `DISCOVERED`. A tender at `CHUNKING`, `CHUNKED` or `EMBEDDING` from before that time is treated as if it had failed at `UPLOADED`. It is retried, and the retry uses up one attempt for that stage, as above.
- This is safe because only one run happens at a time. If a manual run overlaps the scheduled one, it can retry the same tenders, and that's acceptable.

**Docker image**
- A `Dockerfile` at the repo root builds a Python 3.11 image with the runtime dependencies only (no `dev` or `infra` groups). It downloads the bge-m3 weights at build time into the image's Hugging Face cache, so the container never needs to reach Hugging Face. Its entry point is `python -m pipeline`.
- A `.dockerignore` keeps `.env`, `.venv`, `.scratch`, `.claude`, `ui/`, the test folders and download folders out of the build context.

**AWS infrastructure (`infra/`, AWS CDK in Python)**
- `aws-cdk-lib` and `constructs` go in a new `infra` dependency group, separate from runtime and `dev`.
- One stack with:
  - the image built from the `Dockerfile` as a `DockerImageAsset`, pushed to ECR by `cdk deploy`;
  - an ECS cluster in the default VPC;
  - a Fargate task definition: 4 vCPU, 16 GB memory, 50 GB ephemeral storage, x86_64;
  - a container that gets `DB_URL` from an existing Secrets Manager secret (its name is passed in as CDK context) and the other settings as plain environment variables;
  - a task role with read/write on the DCE archive bucket only (the bucket name is passed in as CDK context);
  - a CloudWatch log group with 30-day retention;
  - an EventBridge Scheduler schedule, `cron(0 2 * * ? *)` in time zone `Africa/Casablanca`, with no flexible window, that runs the task in the default VPC's public subnets with a public IP;
  - an SNS topic with an email subscription (the address is passed in as CDK context) and an EventBridge rule that publishes to it when one of this task definition's tasks stops with a non-zero exit code.
- The secret is created by hand once, outside CDK, so its value never appears in code or in CloudFormation.

**Glossary**
- `CONTEXT.md` defines **Crawl run** and **Abandoned tender**. Code, logs and docs use those terms.

## Testing Decisions

- Good tests exercise external behaviour: given stored tender rows and a source platform that behaves a certain way, assert the statuses, counters and exit code that result. They don't assert internal calls.
- **Seam 1: Tender selection against real Postgres (integration, existing pattern).** Insert rows with a unique test organisation, call the repository's selection methods with a fixed run start time, assert which tenders come back, and clean up. Cover: `DISCOVERED`; failed before upload below and at the cap; the legacy `last_status = DOWNLOADING`; interrupted `DOWNLOADING` older and newer than the run start; ready to index; failed after upload below and at the cap; interrupted `CHUNKING`/`CHUNKED`/`EMBEDDING`; with and without a limit. Prior art: `integration_tests/indexing_selection.py`, `integration_tests/status_transitions.py`.
- **Seam 2: The pipeline with fakes (unit, existing pattern).** The `pipeline` module takes its collaborators (discovery, downloader factory, indexing pipeline, repository, clock) as parameters. Tests use in-memory fakes to cover: a download failure doesn't stop the run, and the exit code is 0; a crashed crawl run still runs indexing, and the exit code is non-zero; the time budget stops new indexing work but finishes the tender already started; attempt counters go up and the cap is respected; the summary line's counts. Prior art: `tests/test_orchestrator.py`, `tests/test_indexing_pipeline.py`.
- **Seam 3: Settings (unit, existing).** Defaults and overrides for the new env vars. Prior art: `tests/test_config.py`.
- **Seam 4: CDK stack (unit).** A `aws_cdk.assertions.Template` test on the synthesized stack: the schedule expression and time zone, the task size, `DB_URL` coming from a secret and not a plain env var, the bucket-only role policy, the log retention, and the failure rule targeting SNS.
- **Manual:** build the image and run it locally with `docker run --env-file .env`, then run a deployed task once on demand (`aws ecs run-task`), and confirm the logs and a failure email.

## Out of Scope

- CI that builds and deploys on merge to `master`. Deploys are manual with `cdk deploy` for now.
- Locking the database down to known IPs (NAT gateway with an Elastic IP plus an Aiven allow-list). ADR 0002 describes how to do it later.
- A way to retry abandoned tenders other than editing their rows by hand.
- Skipping downloads for tenders whose deadline has already passed.
- Running the evals on a schedule.
- Running the API or UI on AWS.

## Further Notes

- ADR 0002 records why this is one scheduled Fargate task rather than Lambda, Step Functions or an EC2 cron.
- EventBridge Scheduler applies time-zone changes itself, so 02:00 stays 02:00 Moroccan time all year round, including during Ramadan when Morocco changes its UTC offset.
