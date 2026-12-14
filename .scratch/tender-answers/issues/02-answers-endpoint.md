# 02: Generate answers behind the API

**What to build:** A `Generator` interface and a Bedrock implementation (Claude Haiku 5.5, `BEDROCK_MODEL_ID`). `POST /api/tenders/{organization_acronym}/{tender_id}/answers` embeds the query with `CloudflareEmbedder`, retrieves 8 search hits scoped to the tender, and returns the answer, cited numbers and search hits. It has a 500-character limit and an in-process cap of 200 queries a day. The tender detail response gains `searchable`. See `../spec.md` for the prompt rules, error codes and tests.

**Blocked by:** 01

**Status:** ready-for-agent

- [ ] The prompt numbers the search hits, allows only facts from them, requires `[n]` citations and the query's language, and requires "Not found in this tender's DCE files" when the hits don't answer. Unit tests use a fake Bedrock client.
- [ ] `[n]` parsing is tested: valid, out of range (dropped), repeated, none.
- [ ] Endpoint tests with a fake retriever and generator cover: an answer, unknown tender (404), blank or over-500-character query (422), the 201st query of a day (429), the cap resetting on a new Moroccan date, and embedding or generation failure (503).
- [ ] `searchable` is tested for a tender with chunks, one without, and a `FAILED` tender that still has chunks.
- [ ] Nothing about queries or answers is written to the database.
- [ ] `BEDROCK_MODEL_ID` is in `.env.example`, and the README env table moves `AWS_BEDROCK_*` to "API".
- [ ] Manual check: `python -m api` locally answers a real query on an indexed tender.
