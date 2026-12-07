# 04: Docker image for the pipeline

**What to build:** A `Dockerfile` at the repo root builds an image that runs `python -m pipeline`. The bge-m3 weights are built into the image, so it never needs to reach Hugging Face. An operator can run it locally with `docker run --env-file .env`. See `.scratch/daily-pipeline/spec.md`.

**Blocked by:** 01

**Status:** ready-for-human

- [x] Python 3.11 base image with runtime dependencies only (no `dev` or `infra` groups), installed from `uv.lock`
- [x] The bge-m3 weights are downloaded at build time into the image's Hugging Face cache. The model name comes from a build argument that defaults to the `EMBEDDING_MODEL` default
- [x] Entry point is `python -m pipeline`
- [x] `.dockerignore` keeps out `.env`, `.venv`, `.scratch`, `.claude`, `ui/`, the test folders and download folders
- [ ] Manually verified: `docker run --env-file .env -e CRAWL_WINDOW_DAYS=1 -e INDEX_LIMIT=1` completes with network access to Hugging Face blocked

## Comments

- Agent: `Dockerfile` and `.dockerignore` added. Docling fetches its layout and tableformer models from Hugging Face when its PDF pipeline starts, so the build runs `python -m indexing.prefetch_models` to load those models as well as bge-m3. The image then runs with `HF_HUB_OFFLINE=1`. `uv.lock` is no longer gitignored, because the image installs from it. Docker is not installed on the agent's machine, so the image has not been built. Verified locally instead: with `HF_HUB_OFFLINE=1` and all HTTP sent to a dead proxy, a fixture PDF is chunked and embedded. The last box needs a human: build the image and run it. Locally S3 needs credentials, for example `-v ~/.aws:/home/app/.aws:ro -e AWS_PROFILE=<profile>`. Possible follow-up: on Linux x86_64 the locked torch is the CUDA build, which makes the image several GB larger than a CPU-only torch would.
- Agent (2026-12-07): Image built (`docker build -t tenderpy-pipeline .`, 28.6 GB, mostly the CUDA torch wheels). Model check passed: in the container with `--network none`, bge-m3 and Docling's PDF models load from the image's cache and a fixture PDF is chunked and embedded (1024 dims), as the non-root user. Full `docker run` started with Hugging Face hosts blocked: the database, S3 and the source platform all worked from the container, but the run was stopped by hand after about 1 hour while the crawl run was still working through the backlog of DISCOVERED tenders, so it never reached indexing. Note: `docker run --env-file` keeps quotes in `.env` values (`DB_URL='...'` breaks), so values must be unquoted or passed through the shell. The last box stays open until a full run completes.
