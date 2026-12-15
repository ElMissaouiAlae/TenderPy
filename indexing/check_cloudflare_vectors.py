"""Check that Cloudflare's hosted bge-m3 reproduces the stored chunk vectors (ADR 0003).

Re-embeds a random sample of stored chunks through Cloudflare Workers AI, from
exactly the text embedded at indexing (headings, then chunk text), and prints
each one's cosine similarity with its stored vector. Exits 1 if any is below
the threshold: the API must not rely on Cloudflare embeddings until this passes.

Needs DB_URL, CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN.

Run with: python -m indexing.check_cloudflare_vectors --count 10
"""

from __future__ import annotations

import argparse
import math
import sys
from collections.abc import Sequence

from sqlalchemy import func, select

from indexing.embedder import CloudflareEmbedder, EmbeddingError
from indexing.models import embedded_text
from persistence import Database, Settings
from persistence.exceptions import ConfigurationError
from persistence.models import ChunkRecord

THRESHOLD = 0.99


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def main() -> None:
    """Re-embed a sample of stored chunks via Cloudflare and compare with their stored vectors."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--count", type=int, default=10, help="Chunks to check (default: 10).")
    args = parser.parse_args()

    settings = Settings.from_env()
    try:
        account_id, api_token = settings.require_cloudflare()
    except ConfigurationError as exc:
        sys.exit(str(exc))
    embedder = CloudflareEmbedder(account_id, api_token, dimension=settings.embedding_dim)

    database = Database(settings)
    try:
        with database.session() as session:
            rows = session.execute(
                select(
                    ChunkRecord.id,
                    ChunkRecord.heading_path,
                    ChunkRecord.text,
                    ChunkRecord.embedding,
                )
                .where(ChunkRecord.embedding_model == embedder.model_name)
                .order_by(func.random())
                .limit(args.count)
            ).all()
    finally:
        database.close()
    if not rows:
        sys.exit(f"No stored chunks embedded with {embedder.model_name}")

    try:
        vectors = embedder.embed([embedded_text(row.heading_path, row.text) for row in rows])
    except EmbeddingError as exc:
        sys.exit(str(exc))

    similarities = [
        _cosine(vector, list(row.embedding)) for row, vector in zip(rows, vectors, strict=True)
    ]
    for row, similarity in zip(rows, similarities, strict=True):
        flag = "ok" if similarity >= THRESHOLD else "BELOW THRESHOLD"
        print(f"chunk {row.id:>8}  cosine {similarity:.5f}  {flag}")
    lowest = min(similarities)
    passed = lowest >= THRESHOLD
    print(
        f"\n{len(similarities)} chunks, lowest cosine {lowest:.5f}: "
        f"{'PASS' if passed else 'FAIL'} (threshold {THRESHOLD})"
    )
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
