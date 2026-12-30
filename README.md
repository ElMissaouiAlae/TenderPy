# TenderPy

TenderPy discovers Moroccan public tenders, fetches each tender's **DCE archive** (Dossier de Consultation des Entreprises), stores it in S3, indexes its contents for semantic search, and serves everything through a dashboard: a landing page, a tender list you can filter by category, location and publication date, tender details with the archive one click away and a box to **ask questions about the tender's DCE files**, and market-wide **Insights**.

This README is for contributors: it explains how the pieces fit together and how to run each of them locally.

## Screenshots

The app opens on a **landing page** at `/` with live figures, the main features and a FAQ; the dashboard lives under `/tenders` and `/insights`.

**Tenders**: every discovered tender, with its public buyer, deadline and DCE archive download. A filter bar narrows the list by category, location (a nationwide tender matches every location) and publication date range; the filters are kept in the URL, so a filtered list can be shared.

![Tender list](docs/screenshots/tender-list.png)

**Tender detail**: key facts and the DCE archive for one tender, plus a query box: ask a question in French or Arabic and get an answer generated only from that tender's DCE files, citing the search hits it used.

![Tender detail](docs/screenshots/tender-detail.png)

**Insights**: coverage, closing soon, new this week, top public buyers / categories / locations and response windows, over a chosen period.

![Insights](docs/screenshots/insights.png)

## How it works

```
 source platform
       │  crawl run (daily: tenders published in the last 3 days)
       ▼
 discovery ──► TenderRecord in Postgres ──► DCE archive downloaded ──► uploaded to S3
                                                                         │
                                            indexing (Docling + bge-m3) ◄┘
                                                     │
                                                     ▼
                                           chunks + embeddings in pgvector
                                                     │
                     api (FastAPI) ◄─────────────────┘  retrieval (semantic search)
                         │                                 + answers (Claude Haiku 4.5 on Bedrock)
                         ▼
                      ui (React + Vite)
```

1. **Crawl run**: discovers tenders published on the source platform in the last 3 days, records each one as a `TenderRecord`, and fetches every new tender's DCE archive into S3 (status `UPLOADED`). Tenders found again are updated, not duplicated. The daily pipeline (`python -m pipeline`) runs a crawl run and then indexing; on AWS it is scheduled nightly on Fargate (the schedule is currently paused, see [Deploying](#deploying)).
2. **Indexing**: takes `UPLOADED` tenders, extracts and chunks their DCE archives with Docling, embeds the chunks with `BAAI/bge-m3` on Cloudflare Workers AI and stores them in Postgres with pgvector. A tender that fails the same stage three times is *abandoned*: it stays `FAILED` and is no longer retried automatically.
3. **API**: a FastAPI app serving the tender list (with `category`, `location`, `published_from` and `published_to` filters), tender details, DCE archive downloads, Insights figures, answers (`POST /tenders/{organization_acronym}/{tender_id}/answers`, with a daily query cap) and health checks (`/live` for the process, `/health` for the database). An answer embeds the query with Cloudflare Workers AI, retrieves search hits from that tender's chunks and asks Claude Haiku 4.5 on Amazon Bedrock to answer from them only. Nothing about the query or the answer is stored.
4. **UI**: a React single-page app: the landing page, the tender list and detail, and Insights. In development, Vite proxies `/api/*` to the API, so no CORS setup is needed.

### Repository layout

| Path | What lives there |
| --- | --- |
| `core/` | Shared domain models (`Tender`), HTTP session, date helpers, exceptions |
| `discovery/` | Crawling the source platform: client, paginator, HTML parser, orchestrator |
| `downloader.py` | `TenderDownloader`: fetches a tender's DCE archive |
| `persistence/` | Settings, database, `TenderRepository`, S3 storage, Insights and tender lookup queries |
| `alembic/` | Database migrations |
| `indexing/` | Extract → chunk → embed → store pipeline (`python -m indexing`) |
| `retrieval/` | Semantic search over indexed chunks (`python -m retrieval`) |
| `pipeline/` | The daily pipeline: crawl run, then indexing (`python -m pipeline`) |
| `api/` | FastAPI app, including answers (`python -m api`) |
| `ui/` | React + TypeScript dashboard |
| `infra/` | AWS CDK: the daily pipeline, the dashboard and the GitHub deploy role stacks |
| `.github/workflows/` | CI: tests every pull request, deploys from `master` |
| `Dockerfile`, `Dockerfile.api` | Images for the pipeline and for the API |
| `tests/` | Unit tests (pytest, no network or database needed) |
| `integration_tests/` | Scripts that run against the live source platform and a real database |
| `CONTEXT.md` | The project's vocabulary: read this first |
| `docs/adr/` | Architecture decision records |

## Prerequisites

- **Python 3.11+** and [**uv**](https://docs.astral.sh/uv/)
- **Node.js 20.19+** (or 22.12+) and npm, for the UI
- **Access to the shared services.** Ask the maintainer for:
  - a read-only `DB_URL` for the Postgres database (hosted on Aiven, with pgvector), and
  - AWS credentials scoped to the DCE archive bucket, configured as an AWS profile.

  If you will work on migrations, indexing or integration tests, which write to the database, use a [local database](#optional-local-database) instead.

## Running locally

### 1. Install dependencies

```bash
uv sync                    # everything: app, pipeline extra, dev tools (pytest, ruff)
cd ui && npm install && cd ..
```

The Python dependencies come in two layers:

| Install | What you get | Used by |
| --- | --- | --- |
| `uv sync --no-default-groups` | Base: FastAPI, SQLAlchemy, boto3, … | A deployed API (no torch, no Docling) |
| `uv sync --no-default-groups --extra pipeline` | Base + Docling, CPU torch | The pipeline's Docker image |
| `uv sync` | Base + pipeline extra + dev tools | Local development and tests |

Without uv: `python -m venv .venv && source .venv/bin/activate && pip install -e ".[pipeline]" pytest ruff httpx`.

### 2. Configure the environment

```bash
cp .env.example .env
```

Then fill in `.env`:

| Variable | Needed for | Notes |
| --- | --- | --- |
| `DB_URL` | everything | Postgres connection string from the maintainer, or your local one |
| `S3_BUCKET_NAME`, `S3_REGION` | DCE archive download, indexing | The bucket your AWS credentials can access |
| `EMBEDDING_MODEL`, `EMBEDDING_DIM` | indexing, retrieval | Keep `BAAI/bge-m3` / `1024`. `EMBEDDING_MODEL` names the tokenizer that sizes chunks; the vectors always come from Cloudflare's hosted bge-m3, and `EMBEDDING_DIM` must match them and the stored vectors |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | indexing, retrieval, API answers | A free Cloudflare account and an API token with Workers AI access. Chunks and queries are embedded with Cloudflare's hosted bge-m3 (ADR 0003). The free 10,000 neurons a day cover about 300 typical tenders; past that, indexing stops and the next run resumes |
| `DB_POOL_*`, `DB_CONNECT_TIMEOUT` | optional | Connection pool tuning |
| `BEDROCK_MODEL_ID`, `AWS_BEDROCK_REGION` | API answers | The Claude Haiku 4.5 inference profile on Amazon Bedrock, e.g. `eu.anthropic.claude-haiku-4-5-20251001-v1:0` (prefix matching the region) and the region to call it in. Your AWS credentials need Bedrock model access |
| `AWS_BEDROCK_PROFILE` | API answers, optional | A local AWS profile for Bedrock; unset, the standard AWS chain is used (the task role in AWS) |
| `OPENAI_API_KEY`, `GOOGLE_API_KEY`, `AWS_BEDROCK_MODEL_NAME` | retrieval eval only | Not needed to run the app |

AWS credentials are read from the standard AWS chain. Set `AWS_PROFILE` to the profile you were given:

```bash
export AWS_PROFILE=tenderpy
```

### 3. Start the API

```bash
uv run python -m api            # http://127.0.0.1:8000, options: --host, --port
curl http://127.0.0.1:8000/health
```

The API starts even if the database is unreachable; `GET /health` tells you which.

### 4. Start the UI

```bash
cd ui
npm run dev                     # http://localhost:5173
```

The dev server proxies `/api` to `http://127.0.0.1:8000`. Point it elsewhere with `TENDERPY_API_URL=http://host:port npm run dev`.

### 5. Indexing and search (optional)

Indexing downloads Docling's PDF models and the bge-m3 tokenizer on first run, embeds through Cloudflare Workers AI (so `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` must be set), and writes to the database:

```bash
uv run python -m indexing --limit 5
```

Search the indexed chunks:

```bash
uv run python -m retrieval "date limite de remise des offres" --top-k 5
uv run python -m retrieval "caution provisoire" --tender <tender_id> --org <organization_acronym>
```

### Optional: local database

For work that writes to the database, run Postgres with pgvector in Docker:

```bash
docker run -d --name tenderpy-db -p 5432:5432 \
  -e POSTGRES_USER=tenderpy -e POSTGRES_PASSWORD=tenderpy -e POSTGRES_DB=tenderpy \
  pgvector/pgvector:pg16
```

Set `DB_URL=postgresql://tenderpy:tenderpy@localhost:5432/tenderpy` in `.env`, then create the schema (the migrations also enable the `vector` extension):

```bash
uv run alembic upgrade head
```

A fresh local database is empty, so the UI shows empty pages until tenders are added.

## Tests

```bash
uv run pytest                   # unit tests
uv run ruff check .             # lint
cd ui && npm run typecheck      # UI types
```

### Integration tests

```bash
uv run python -m integration_tests
```

These are **not** part of the normal test run: they talk to the live procurement platform and need a reachable, **writable** database (use the local one). Detailed logs go to `integration_test.log`.

## Deploying

Both parts run on AWS and are deployed with CDK from `infra/`, as separate stacks:

- **`TenderPyPipeline`**: the daily pipeline, on Fargate every night at 02:00 Casablanca time. The schedule is **currently paused** (`pipelineScheduleEnabled: false` in `infra/cdk.json`): everything stays deployed, and setting it back to `true` resumes it.
- **`TenderPyWeb`**: the dashboard, with the API on Fargate and the UI in S3, both behind one CloudFront URL. Browsers must check that the UI's `index.html` is current before reusing it (`no-cache`), so they pick up a new deploy straight away instead of showing a blank page.

Deploys are automatic: GitHub Actions (`.github/workflows/deploy.yml`) runs the tests on every pull request, and on every push to `master` (merging a PR is one) it runs them again and deploys both stacks. Pushes that only touch docs, evals or `.scratch/` don't deploy. The workflow assumes an AWS role from a third stack, **`TenderPyGithubDeploy`**, which is deployed once by hand.

See [`infra/README.md`](infra/README.md) for the secrets, settings and commands.

## Evaluation

A retrieval evaluation with [DeepEval](https://github.com/confident-ai/deepeval) is in progress: a golden dataset generated from stored chunks, scored by LLM judges. It needs the eval keys in `.env.example` and is not required to run or develop the app.

## Contributing

- **Vocabulary:** [`CONTEXT.md`](CONTEXT.md) defines the domain terms (tender, DCE archive, crawl run, public buyer, response window, …). Use them in code, issues and PRs.
- **Decisions:** significant architecture choices are recorded in [`docs/adr/`](docs/adr/).
- **Issues and specs:** tracked as Markdown under `.scratch/<feature-slug>/` (a `spec.md` plus an `issues/` folder).
- **Branches:** `feat/<feature-slug>`, `fix/<topic>`, `docs/<topic>`, `chore/<topic>`; open a PR into `master`. CI must pass before it merges, and merging deploys.
- **Before opening a PR**, make sure these pass:

  ```bash
  uv run ruff check . && uv run pytest && (cd ui && npm run typecheck)
  ```
