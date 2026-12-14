# 04: Embed chunks with Cloudflare during indexing too

**What to build:** The indexing pipeline and the `retrieval` CLI use `CloudflareEmbedder` (in batches) instead of local sentence-transformers. Then `sentence-transformers` and `SentenceTransformerEmbedder` are removed, so the bge-m3 weights (about 2.2 GB) no longer need downloading locally or in the pipeline image. Docling still needs torch, so torch stays. Existing chunks are kept, not re-embedded, because `embedding_model` stays `BAAI/bge-m3`. ADR 0001 is marked superseded by ADR 0003 on the "embed locally" point only; pgvector on Aiven stays.

**Blocked by:** 01 (the vector check must have passed)

**Status:** needs-triage

- [ ] Before any code: confirm Workers AI's neuron cost for bge-m3 and estimate a typical indexing run (chunks × tokens) against 10,000 free neurons a day. Record it under `## Comments` and decide with the operator whether to go ahead.
- [ ] Indexing embeds in batches within Workers AI's request limits. Running out of the daily allowance fails the tender at `CHUNKED`, and the next run resumes it (existing `last_status` behaviour). This is covered by tests with a fake embedder.
- [ ] `sentence-transformers` is removed from the `pipeline` extra, and no code or test imports it.
- [ ] `EMBEDDING_MODEL` and `EMBEDDING_DIM` docs updated. ADR 0001 gets a status line pointing at ADR 0003, and ADR 0003's Consequences are updated.
