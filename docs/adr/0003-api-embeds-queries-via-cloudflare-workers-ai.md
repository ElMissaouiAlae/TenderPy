# The API embeds queries through Cloudflare Workers AI, not a local model

Answers need each query embedded with the same model as the stored chunks (`BAAI/bge-m3`, ADR 0001). The dashboard API runs on a 0.25 vCPU / 512 MB Fargate task, and its image has no torch, while bge-m3 needs about 2.5 GB of RAM. So the API calls Cloudflare Workers AI's hosted `@cf/baai/bge-m3` behind the existing `Embedder` interface and still reports `BAAI/bge-m3` as its model name, so stored chunks keep matching. Indexing still embeds locally for now.

## Considered Options

- **Grow the API task and put torch and bge-m3 in its image**: about $30–40 a month more, all the time, plus slow cold starts. Too much for a side project.
- **A Lambda container just for embedding**: cheap when idle, but cold starts take 10–30 s per query.
- **DeepInfra or Hugging Face Inference Providers**: both host bge-m3. DeepInfra costs very little but needs a paid account. Hugging Face's free credits are small and its free hosting can be throttled. Cloudflare's free daily allowance of 10,000 neurons covers query volume at $0.
- **A Bedrock embedding model (Titan, Cohere)**: no bge-m3, so every chunk would need re-embedding.

## Consequences

- The hosted vectors are only assumed to be in the same space as the locally embedded chunks. A one-off check (cosine similarity ≥ 0.99 against stored vectors) must pass before the API relies on them. If it fails, this decision is revisited.
- When the free daily limit runs out, queries fail until the next day. The API's daily query cap keeps usage far below that limit.
- Indexing may move to the same embedder later (`.scratch/tender-answers/issues/04`). That would supersede ADR 0001's "embed locally" point, but not its choice of pgvector on Aiven.
