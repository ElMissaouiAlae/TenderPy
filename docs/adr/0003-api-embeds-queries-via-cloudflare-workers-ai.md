# The API embeds queries through Cloudflare Workers AI, not a local model

Answers need each query embedded with the same model as the stored chunks (`BAAI/bge-m3`, ADR 0001). The dashboard API runs on a 0.25 vCPU / 512 MB Fargate task, and its image has no torch, while bge-m3 needs about 2.5 GB of RAM. So the API calls Cloudflare Workers AI's hosted `@cf/baai/bge-m3` behind the existing `Embedder` interface and still reports `BAAI/bge-m3` as its model name, so stored chunks keep matching. Indexing embedded locally at first and has since moved to the same embedder (see Consequences).

## Considered Options

- **Grow the API task and put torch and bge-m3 in its image**: about $30–40 a month more, all the time, plus slow cold starts. Too much for a side project.
- **A Lambda container just for embedding**: cheap when idle, but cold starts take 10–30 s per query.
- **DeepInfra or Hugging Face Inference Providers**: both host bge-m3. DeepInfra costs very little but needs a paid account. Hugging Face's free credits are small and its free hosting can be throttled. Cloudflare's free daily allowance of 10,000 neurons covers query volume at $0.
- **A Bedrock embedding model (Titan, Cohere)**: no bge-m3, so every chunk would need re-embedding.

## Consequences

- The hosted vectors are only assumed to be in the same space as the locally embedded chunks. A one-off check (cosine similarity ≥ 0.99 against stored vectors) must pass before the API relies on them. If it fails, this decision is revisited.
- When the free daily limit runs out, queries fail until the next day. The API's daily query cap keeps usage far below that limit.
- Indexing moved to the same embedder (`.scratch/tender-answers/issues/04`), which supersedes ADR 0001's "embed locally" point but not its choice of pgvector on Aiven. `sentence-transformers` is gone, so neither a dev machine nor the pipeline image downloads bge-m3's weights (about 2.2 GB); Docling still needs torch, and the bge-m3 tokenizer still sizes chunks. Existing chunks were kept: they carry the same `embedding_model`, and the check above found cosine similarity 1.000 with them.
- Indexing shares the free daily 10,000 neurons with queries. bge-m3 costs 1,075 neurons per million tokens, so a typical tender (about 100 chunks of about 300 tokens) uses about 31 neurons, and a day's allowance covers about 300 such tenders. Chunks are sent 50 per request, within the 60,000-token request window. When the allowance runs out, the tender in progress fails at `CHUNKED`, the run starts no more tenders, and the next run resumes them. That failure uses up one of the tender's index attempts like any other, but a run starts with a fresh allowance, so a tender is only abandoned if three runs in a row exhaust it before reaching that tender. Queries fail too until the next day, so a large backlog is best indexed in runs spread over several days (`INDEX_LIMIT`).
- The indexing pipeline's task needs the Cloudflare account ID and token, like the API's.
