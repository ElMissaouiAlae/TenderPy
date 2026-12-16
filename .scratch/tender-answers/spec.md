# Spec: Answers to queries about one tender

Status: ready-for-agent

## Problem Statement

Retrieval returns search hits from the CLI, but nobody using the dashboard can ask anything about a tender's DCE files. Reading a whole DCE archive to find a deadline, a guarantee amount or a required document takes a long time. The operator wants the RAG system visible on the dashboard: ask a query about one tender and get an answer, with citations, generated from that tender's chunks. The retrieval eval is parked (`.scratch/retrieval-eval/spec.md`), so answer quality is checked by eye. Everything must cost close to nothing.

## Solution

On the tender detail page, a query box asks about that tender only. The API embeds the query with Cloudflare Workers AI's hosted bge-m3 (ADR 0003), retrieves the tender's 8 most similar chunks, and has Claude Haiku 4.5 on Amazon Bedrock write an answer that uses only those search hits, cites them as `[n]`, and replies in the query's language. The page shows the answer and the 8 search hits, with the cited ones marked. A global daily cap and a length limit protect the free and paid quotas.

## User Stories

1. As a dashboard user, I want to ask a query about the tender I'm viewing, so that I don't have to read its whole DCE archive.
2. As a dashboard user, I want the answer to use only that tender's DCE files, so that answers never mix unrelated tenders.
3. As a dashboard user, I want each claim in the answer cited as `[n]`, linked to search hit n, so that I can check it against the source.
4. As a dashboard user, I want to see all the search hits the answer was generated from (DCE file, pages, headings, text), with the cited ones marked, so that I can judge the answer myself.
5. As a dashboard user, I want "Not found in this tender's DCE files" when the search hits don't contain the answer, so that a missing fact is never made up.
6. As a dashboard user, I want the answer in the language of my query (French or Arabic), so that I can read it easily. Quoted DCE text stays in its original language.
7. As a dashboard user, I want the query box only on tenders that have chunks, and a clear "This tender's DCE files aren't searchable yet" otherwise, so that an empty answer is never confused with "nothing relevant".
8. As a dashboard user, I want a clear message when the daily limit is reached or search is unavailable, so that I know to come back later.
9. As the operator, I want at most 200 queries a day across all users, and queries limited to 500 characters, so that a stranger who finds the public URL cannot run up costs.
10. As the operator, I want queries embedded by a free hosted bge-m3, so that the API stays on its small Fargate task.
11. As the operator, I want answers generated through Bedrock using the API task's IAM role, so that there is no LLM API key to store or rotate, and the cost appears on the AWS bill under a Budgets alert.
12. As the operator, I want nothing about queries or answers stored, so that the API's database user stays read-only.
13. As a developer, I want generation behind a `Generator` interface, so that the model or provider can be swapped by configuration and the API can be tested with a fake.

## Implementation Decisions

- **Embedding queries** (ADR 0003): a `CloudflareEmbedder` implements the existing `Embedder` interface, calling Workers AI `@cf/baai/bge-m3` over REST. Its `model_name` is `BAAI/bge-m3` and its vectors are L2-normalised like the stored ones. Configured by `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN`. Cloudflare only; no other provider is configured. The API uses it locally and in prod. Indexing and the `retrieval` CLI moved to it too in issue 04.
- **Vector check**: a one-off script (not a test, not an eval) embeds about 10 stored chunks' texts through Cloudflare and checks cosine similarity ≥ 0.99 with their stored vectors. The API doesn't ship on Cloudflare embeddings until it passes. The chunks were embedded from contextualized text, so the script must embed exactly the text that was embedded at indexing.
- **Retrieval**: the existing `Retriever.retrieve(query, top_k=8, tender)`, always scoped to one tender. Unscoped queries aren't exposed.
- **Generator**: a `Generator` interface, `generate(query, search_hits) -> Answer`. The Bedrock implementation calls Claude Haiku 4.5 with a model ID from config (`BEDROCK_MODEL_ID`, which may need to be a cross-region inference profile) and region from config. The prompt numbers the search hits 1..n (heading path, then chunk text), allows only facts from them, requires `[n]` citations, requires the query's language, and requires the not-found reply when they don't contain the answer. Answers aren't streamed.
- **Answer**: answer text plus the cited search hit numbers, parsed from the `[n]` markers and limited to 1..n.
- **Endpoint**: `POST /api/tenders/{organization_acronym}/{tender_id}/answers` with `{"query": "..."}`. It returns the answer, cited numbers and the 8 search hits (rank, similarity, DCE file path, pages, headings, text). A query that is blank or over 500 characters gets 422. An unknown tender gets 404. Past the daily cap it returns 429. If Cloudflare or Bedrock fails, it returns 503 with a short message. Single-turn: no history, nothing persisted.
- **Daily cap**: an in-process counter of 200 queries a day (Moroccan local date), reset at midnight. This is enough because the API runs as one task (`desired_count=1`). A restart resets the counter, which is acceptable.
- **`searchable`**: the tender detail response gains `searchable: bool`, true when the tender has at least one chunk, whatever its status.
- **UI**: on `TenderDetailPage`, a query box (500-character limit), a spinner while waiting, then the answer with `[n]` linked to the search hit list below it, where cited search hits are marked. When `searchable` is false, the box is replaced by the "not searchable yet" message.
- **Infra**: the API task role gets `bedrock:InvokeModel` on the configured model or inference profile. The Cloudflare API token lives in Secrets Manager (`tenderpy/cloudflare-api-token`), and the account ID and Bedrock model ID come from CDK context. The infra README documents a one-time `GRANT SELECT ON chunks, dce_files` for the read-only API user, enabling Haiku 4.5 model access in Bedrock, and an AWS Budgets alert.
- **Config docs**: `.env.example` and the README env table gain `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` and `BEDROCK_MODEL_ID`. `AWS_BEDROCK_*` moves from "retrieval eval only" to "API". The API image gains no torch.

## Testing Decisions

- Test behaviour at seams with fakes; no unit test calls Cloudflare or Bedrock, connects to the database or loads a model.
- `CloudflareEmbedder`: request shape and response parsing against a fake HTTP transport, plus normalisation and the error raised on non-200 responses.
- Bedrock `Generator`: prompt contains numbered search hits and the rules, plus `[n]` parsing (valid, out of range, repeated, none). Uses a fake Bedrock client.
- Endpoint: answer path with fake retriever and generator, plus 404, 422 (blank, too long), 429 after the cap, the cap resetting on a new date (via the existing injectable clock), and 503 when embedding or generation fails.
- `searchable`: a tender with chunks, one without, and a `FAILED` tender that still has chunks.
- Prior art: `tests/test_retriever.py`, the existing API tests and `create_app`'s injected dependencies.

## Out of Scope

- Evaluating retrieval or answers (parked).
- Unscoped (cross-tender) queries.
- Chat history, follow-ups and storing queries or answers.
- Streaming.
- Per-user or per-IP rate limits and authentication.
- Moving indexing to Cloudflare (issue 04, a separate decision gate, since done).
