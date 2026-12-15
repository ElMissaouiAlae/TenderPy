# 03: Query box on the tender detail page, and deployment

**What to build:** On `TenderDetailPage`, a query box (500-character limit) shows a spinner while waiting, then the answer with `[n]` linked to the list of 8 search hits below it (DCE file, pages, headings, text), where cited hits are marked. When `searchable` is false, it shows "This tender's DCE files aren't searchable yet". The 429 and 503 errors show plain messages. In `TenderPyWeb`, the API task role gets `bedrock:InvokeModel` on the configured model or inference profile, the Cloudflare token comes from Secrets Manager (`tenderpy/cloudflare-api-token`), and the account ID and Bedrock model ID come from CDK context. See `../spec.md`.

**Blocked by:** 02

**Status:** ready-for-agent

- [x] The UI handles answer, not found, not searchable, 429 and 503, and is checked in the browser against the local API.
- [x] CDK infra tests cover the Bedrock permission and the Cloudflare secret on the API task.
- [x] The infra README documents: creating the Cloudflare secret, enabling Haiku 4.5 model access in Bedrock, `GRANT SELECT ON chunks, dce_files TO <read-only user>`, and an AWS Budgets alert.
- [ ] After `cdk deploy TenderPyWeb`, a query on the deployed dashboard returns a cited answer.

## Comments

**2026-12-14, agent:** Code done; browser check and deploy still open. The query box is `ui/src/components/TenderQuery.tsx`, shown on `TenderDetailPage` under "Ask this tender". It handles answer, the not-found answer, not searchable, 404, 429 and 503. `TenderPyWeb` now gives the API `CLOUDFLARE_API_TOKEN` from `tenderpy/cloudflare-api-token`, `CLOUDFLARE_ACCOUNT_ID` and `BEDROCK_MODEL_ID` from the new `cloudflareAccountId` and `bedrockModelId` context keys, and `AWS_BEDROCK_REGION` set to the stack's region. The task role gets `bedrock:InvokeModel` on the model, or on an inference profile plus its model in any region. That last grant also allows direct calls to that model; no other model or profile can be invoked.

Decision beyond the spec: CloudFront's `/api/*` behaviour now allows every method (`ALLOW_ALL`), because the answers endpoint is a `POST` and CloudFront has no POST-only option. Before this, the deployed dashboard would have refused every query.

Checked against a local API from this branch (Haiku 4.5 profile, as in issue 02), through the Vite proxy: tender 367 (h5r/1040088) answered "700 dhs [1]" with 8 search hits; tender 2583 returned the not-found answer; tender 1 has `searchable: false`. The in-browser check was not done because the Chrome extension wasn't connected.

**2026-12-14, agent:** Answers use Claude Haiku 4.5, not 5.5. Haiku 5.5 isn't available on the operator's account, while Haiku 4.5 is and already gave the cited answers in issue 02's and this issue's local checks. Only configuration and docs changed: `bedrockModelId` is `us.anthropic.claude-haiku-4-5-20251001-v1:0` for the us-east-1 stack (`eu.` locally), and the spec, the READMEs and `.env.example` now say Haiku 4.5.

**2026-12-15, operator:** Checked the query box in the browser against the local API from this branch, and it works.
