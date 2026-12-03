# 04: Docker image for the pipeline

**What to build:** A `Dockerfile` at the repo root builds an image that runs `python -m pipeline`. The bge-m3 weights are built into the image, so it never needs to reach Hugging Face. An operator can run it locally with `docker run --env-file .env`. See `.scratch/daily-pipeline/spec.md`.

**Blocked by:** 01

**Status:** ready-for-agent

- [ ] Python 3.11 base image with runtime dependencies only (no `dev` or `infra` groups), installed from `uv.lock`
- [ ] The bge-m3 weights are downloaded at build time into the image's Hugging Face cache. The model name comes from a build argument that defaults to the `EMBEDDING_MODEL` default
- [ ] Entry point is `python -m pipeline`
- [ ] `.dockerignore` keeps out `.env`, `.venv`, `.scratch`, `.claude`, `ui/`, the test folders and download folders
- [ ] Manually verified: `docker run --env-file .env -e CRAWL_WINDOW_DAYS=1 -e INDEX_LIMIT=1` completes with network access to Hugging Face blocked

## Comments
