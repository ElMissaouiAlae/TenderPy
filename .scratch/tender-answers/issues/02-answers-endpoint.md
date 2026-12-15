# 02: Generate answers behind the API

**What to build:** A `Generator` interface and a Bedrock implementation (Claude Haiku 5.5, `BEDROCK_MODEL_ID`). `POST /api/tenders/{organization_acronym}/{tender_id}/answers` embeds the query with `CloudflareEmbedder`, retrieves 8 search hits scoped to the tender, and returns the answer, cited numbers and search hits. It has a 500-character limit and an in-process cap of 200 queries a day. The tender detail response gains `searchable`. See `../spec.md` for the prompt rules, error codes and tests.

**Blocked by:** 01

**Status:** done

- [x] The prompt numbers the search hits, allows only facts from them, requires `[n]` citations and the query's language, and requires "Not found in this tender's DCE files" when the hits don't answer. Unit tests use a fake Bedrock client.
- [x] `[n]` parsing is tested: valid, out of range (dropped), repeated, none.
- [x] Endpoint tests with a fake retriever and generator cover: an answer, unknown tender (404), blank or over-500-character query (422), the 201st query of a day (429), the cap resetting on a new Moroccan date, and embedding or generation failure (503).
- [x] `searchable` is tested for a tender with chunks, one without, and a `FAILED` tender that still has chunks.
- [x] Nothing about queries or answers is written to the database.
- [x] `BEDROCK_MODEL_ID` is in `.env.example`, and the README env table moves `AWS_BEDROCK_*` to "API".
- [x] Manual check: `python -m api` locally answers a real query on an indexed tender.

## Comments

**2026-12-14, agent:** Done. `Generator` and `BedrockGenerator` are in `retrieval/generator.py` (Converse API, temperature 0). The endpoint, `DailyQueryCap` and `searchable` are in `api/app.py`, and `searchable` is computed in `PostgresTenderLookup.get_tender`. Settings: `BEDROCK_MODEL_ID`, `AWS_BEDROCK_REGION` and an optional `AWS_BEDROCK_PROFILE` (`require_bedrock()`). `python -m api` now refuses to start without the Cloudflare and Bedrock settings, so issue 03 must set them on the task before the next API deploy. `Dockerfile.api` now copies `retrieval/` and the light `indexing` modules (embedder, models, vector_store). The image builds, and the API imports in it without torch.

Decisions beyond the spec:
- Every query that passes validation counts toward the daily cap, even one that ends in 404 or 503, because its embedding is paid for either way.
- A database search failure (`RepositoryError`) also returns 503 "search unavailable".
- With no search hits, the not-found answer is returned without calling Bedrock.

Manual check: done with `BEDROCK_MODEL_ID=eu.anthropic.claude-haiku-4-5-20251001-v1:0` against tender d4q/1039341. "Quel est le montant du cautionnement provisoire ?" was answered in about 2 s: "89 800,00 DH … [1]", cited [1], 8 search hits. An off-topic query returned "Not found in this tender's DCE files", and an unknown tender returned 404. Haiku 5.5 (`eu.anthropic.claude-haiku-5-5`, which Bedrock accepts as an ID) was not tried: the local `tenderpy-eval` IAM user is denied it. The operator needs to grant model access before setting `BEDROCK_MODEL_ID` to it.

The `searchable` cases are in `integration_tests/tender_lookup.py`.

**2026-12-14, integration test run:** PASS against the configured database. `searchable` was true only for INDEXED and FAILED-EMBEDDING, the two tenders given chunks. It was false for UPLOADED, whose only DCE file was skipped, and for every tender without chunks. The test rows and chunks were removed afterwards (0 left).
