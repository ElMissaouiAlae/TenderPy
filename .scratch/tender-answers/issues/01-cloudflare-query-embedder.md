# 01: Embed queries with Cloudflare Workers AI

**What to build:** A `CloudflareEmbedder` that implements `Embedder` using Workers AI `@cf/baai/bge-m3`. It reports `model_name` `BAAI/bge-m3` and returns L2-normalised 1024-dim vectors, configured by `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN`. Also a one-off vector check script, and ADR 0003 (already written) committed with it. See `../spec.md` and `docs/adr/0003-api-embeds-queries-via-cloudflare-workers-ai.md`.

**Blocked by:** none (needs a free Cloudflare account and API token from the operator to run the check).

**Status:** done

- [x] Unit tests with a fake HTTP transport cover the request shape, response parsing, normalisation, `model_name`, and a clear error on non-200 responses and on running out of the free allowance.
- [x] The vector check script embeds about 10 stored chunks through Cloudflare, using exactly the text that was embedded at indexing (contextualized text), and prints each cosine similarity with the stored vector.
- [x] The check has been run, and every similarity is ≥ 0.99. The result is recorded under `## Comments`. If it fails, stop and revisit ADR 0003 with the operator.
- [x] `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` are in `.env.example` and the README env table.

## Comments

**2026-12-14, agent:** Code is done. `CloudflareEmbedder` is in `indexing/embedder.py`, with tests in `tests/test_cloudflare_embedder.py`. The check script is `indexing/check_cloudflare_vectors.py`. It rebuilds each chunk's embedded text with `indexing.models.embedded_text`, and a test pins that against Docling's `contextualize()` on the PDF fixture.

The live check has not been run: `.env` has no Cloudflare credentials. Cloudflare's docs don't document the REST output shape for bge-m3, so the parser assumes `result.data`. If the real shape differs, the script stops with "Unexpected response from Cloudflare Workers AI: …" and never prints wrong similarities. Status is `ready-for-human` until the operator runs:

    uv run python -m indexing.check_cloudflare_vectors --count 10

with `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` set in `.env`, records the output here, and ticks the remaining box. If any similarity is below 0.99, revisit ADR 0003.

**2026-12-14, operator ran the check:** PASS. This also confirms the response shape (`result.data`).

    chunk      453  cosine 1.00000  ok
    chunk     1939  cosine 1.00000  ok
    chunk     1206  cosine 1.00000  ok
    chunk      442  cosine 1.00000  ok
    chunk     1615  cosine 1.00000  ok
    chunk      452  cosine 1.00000  ok
    chunk     1315  cosine 1.00000  ok
    chunk      199  cosine 1.00000  ok
    chunk     1212  cosine 1.00000  ok
    chunk     1219  cosine 1.00000  ok

    10 chunks, lowest cosine 1.00000: PASS (threshold 0.99)
