# 04: Embed chunks with Cloudflare during indexing too

**What to build:** The indexing pipeline and the `retrieval` CLI use `CloudflareEmbedder` (in batches) instead of local sentence-transformers. Then `sentence-transformers` and `SentenceTransformerEmbedder` are removed, so the bge-m3 weights (about 2.2 GB) no longer need downloading locally or in the pipeline image. Docling still needs torch, so torch stays. Existing chunks are kept, not re-embedded, because `embedding_model` stays `BAAI/bge-m3`. ADR 0001 is marked superseded by ADR 0003 on the "embed locally" point only; pgvector on Aiven stays.

**Blocked by:** 01 (the vector check must have passed)

**Status:** done

- [x] Before any code: confirm Workers AI's neuron cost for bge-m3 and estimate a typical indexing run (chunks × tokens) against 10,000 free neurons a day. Record it under `## Comments` and decide with the operator whether to go ahead.
- [x] Indexing embeds in batches within Workers AI's request limits. Running out of the daily allowance fails the tender at `CHUNKED`, and the next run resumes it (existing `last_status` behaviour). This is covered by tests with a fake embedder.
- [x] `sentence-transformers` is removed from the `pipeline` extra, and no code or test imports it.
- [x] `EMBEDDING_MODEL` and `EMBEDDING_DIM` docs updated. ADR 0001 gets a status line pointing at ADR 0003, and ADR 0003's Consequences are updated.

## Comments

**2026-12-15, agent: cost estimate (before any code)**

Workers AI prices `@cf/baai/bge-m3` at 1,075 neurons per million input tokens ($0.0118 per M tokens). The model's context window is 60,000 tokens per request. Its schema sets no item limit, but sibling bge models cap a batch at 100 texts. The vector check in issue 01 already sent several texts in one `{"text": [...]}` request.

The store currently holds 1,581 chunks across 7 indexed tenders. A chunk's embedded text (headings, then text) averages about 1,070 characters, so about 300 tokens. The chunker caps each chunk at 512 tokens.

| | Chunks | Tokens | Neurons |
|---|---|---|---|
| Median tender (96 chunks, ~300 tokens each) | 96 | ~29k | ~31 |
| Largest tender (523 chunks, all at 512 tokens) | 523 | ≤ 268k | ≤ 288 |
| Re-embedding the whole current store | 1,581 | ~475k | ~510 |
| Free allowance per day | | ~9.3M | 10,000 |

So one day's free allowance covers about 300 median tenders, or at least 34 of the largest. Queries (≤ 200 a day, ~20 tokens each) use almost none of it. Past the free tier, the largest tender costs about $0.003.

Plan: embed in batches of 50 chunks (≤ 25.6k tokens, under both the 60k-token window and a 100-text cap). If the allowance runs out mid-run, the tender fails at `CHUNKED` and the next run resumes it.

**2026-12-15, operator:** Go ahead.

**2026-12-15, agent: done**

- `CloudflareEmbedder` sends 50 texts per request. `python -m indexing`, `python -m pipeline` and `python -m retrieval` all use it and need `CLOUDFLARE_ACCOUNT_ID` / `CLOUDFLARE_API_TOKEN`.
- When the daily allowance runs out, the tender in progress fails at `CHUNKED`, and the run starts no more tenders. The summary line counts them as `not_reached_by_embedding_quota`. The next run resumes them. Tests in `tests/test_indexing_pipeline.py` and `tests/test_cloudflare_embedder.py` use fakes. A quota failure uses up an index attempt like any other failure (see ADR 0003).
- `sentence-transformers`, `SentenceTransformerEmbedder`, `tests/test_embedder.py` and the slow real-model pipeline test are removed. The pipeline image now prefetches only the bge-m3 tokenizer and Docling's models.
- `TenderPyPipeline`'s task gets `CLOUDFLARE_ACCOUNT_ID` from the `cloudflareAccountId` context and `CLOUDFLARE_API_TOKEN` from `tenderpy/cloudflare-api-token`, covered by infra tests. Not deployed yet: `cdk deploy TenderPyPipeline` is needed before the next scheduled or on-demand run.
- Full suite: 267 passed, 4 failed. The 4 failures (`test_api` list/detail fields, `test_parser` typed dates, `test_pipeline` Moroccan window) fail the same way on the base commit 9725e88, so they are not caused by this change.
