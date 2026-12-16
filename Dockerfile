# The daily pipeline image: runs `python -m pipeline` once and exits.
#
# The Hugging Face models indexing needs (the embedding model's tokenizer and
# Docling's PDF models) are downloaded at build time, and the container runs
# with HF_HUB_OFFLINE=1, so it never reaches Hugging Face. Chunks are embedded
# by Cloudflare Workers AI (ADR 0003), so no embedding weights are in the image.
#
# Build:  docker build -t tenderpy-pipeline .
# Run:    docker run --env-file .env tenderpy-pipeline
# Locally, S3 credentials come from your AWS profile, for example:
#         -v ~/.aws:/home/app/.aws:ro -e AWS_PROFILE=<profile>

FROM python:3.11-slim-bookworm

# libgl1 and libglib2.0-0 for OpenCV (pulled in by Docling); tzdata for
# Africa/Casablanca dates.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    HF_HOME=/opt/huggingface \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Runtime dependencies only: --no-default-groups leaves out `dev` and any
# other dependency group, and --extra pipeline adds Docling (with CPU-only
# torch). The project itself runs from
# /app, not installed.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-default-groups --extra pipeline --no-install-project

# Models before the rest of the code, so a code change doesn't download them again.
ARG EMBEDDING_MODEL=BAAI/bge-m3
COPY indexing/__init__.py indexing/models.py indexing/chunker.py indexing/prefetch_models.py indexing/
RUN python -m indexing.prefetch_models "$EMBEDDING_MODEL"

COPY core core
COPY discovery discovery
COPY persistence persistence
COPY indexing indexing
COPY pipeline pipeline
COPY downloader.py .

RUN useradd --create-home app
USER app

# Run with the tokenizer that is in the image, and never fetch models.
ENV EMBEDDING_MODEL=$EMBEDDING_MODEL \
    HF_HUB_OFFLINE=1

ENTRYPOINT ["python", "-m", "pipeline"]
