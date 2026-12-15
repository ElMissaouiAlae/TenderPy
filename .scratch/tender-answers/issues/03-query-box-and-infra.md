# 03: Query box on the tender detail page, and deployment

**What to build:** On `TenderDetailPage`, a query box (500-character limit) shows a spinner while waiting, then the answer with `[n]` linked to the list of 8 search hits below it (DCE file, pages, headings, text), where cited hits are marked. When `searchable` is false, it shows "This tender's DCE files aren't searchable yet". The 429 and 503 errors show plain messages. In `TenderPyWeb`, the API task role gets `bedrock:InvokeModel` on the configured model or inference profile, the Cloudflare token comes from Secrets Manager (`tenderpy/cloudflare-api-token`), and the account ID and Bedrock model ID come from CDK context. See `../spec.md`.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] The UI handles answer, not found, not searchable, 429 and 503, and is checked in the browser against the local API.
- [ ] CDK infra tests cover the Bedrock permission and the Cloudflare secret on the API task.
- [ ] The infra README documents: creating the Cloudflare secret, enabling Haiku 5.5 model access in Bedrock, `GRANT SELECT ON chunks, dce_files TO <read-only user>`, and an AWS Budgets alert.
- [ ] After `cdk deploy TenderPyWeb`, a query on the deployed dashboard returns a cited answer.
