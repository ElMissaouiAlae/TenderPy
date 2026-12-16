# TenderPy on AWS

AWS CDK (Python) for two stacks, deployed by GitHub Actions on every push to `master` (see [Automatic deploys](#automatic-deploys)) or by hand, plus a small one that gives GitHub the role to do it:

- **`TenderPyPipeline`**: the daily pipeline. One Fargate task that runs `python -m pipeline` every day at 02:00 Africa/Casablanca, with logs in CloudWatch for 30 days and an email when a run crashes. The schedule can be paused while everything else stays deployed: see [Pausing and resuming the daily pipeline](#pausing-and-resuming-the-daily-pipeline). See `.scratch/daily-pipeline/spec.md` and `docs/adr/0002-scheduled-pipeline-on-fargate.md`.
- **`TenderPyWeb`**: the dashboard. The API on Fargate behind a load balancer, the UI in S3, both behind one CloudFront URL. See [The dashboard](#the-dashboard-tenderpyweb) below.
- **`TenderPyGithubDeploy`**: the IAM role the deploy workflow assumes. Deployed once, by hand.

`cdk deploy` builds each stack's image (the root `Dockerfile` for the pipeline, `Dockerfile.api` for the API) and pushes it to ECR, so Docker must be running. Images are built for x86_64.

## Prerequisites

- An AWS profile for the target account and region (`aws configure`, or `AWS_PROFILE=...`).
- Node.js, for the CDK CLI. The commands below use `npx aws-cdk@2`. If you've installed it globally, `cdk` works too.
- `uv`. The CDK app runs with `uv run --group infra`, which installs `aws-cdk-lib` and `constructs` the first time.

## 1. Create the database secrets (once, by hand)

The `DB_URL` value never appears in code or in CloudFormation. Store the plain connection string as the secret's value:

```sh
aws secretsmanager create-secret \
  --name tenderpy/db-url \
  --secret-string 'postgresql://USER:PASSWORD@HOST:PORT/DB?sslmode=require'
```

To change it later, run `aws secretsmanager put-secret-value`. The next run picks up the new value.

The dashboard's API gets its own secret, holding a database user that can only read (`SELECT` on the tables, nothing else). Never reuse the pipeline's, which can write:

```sh
aws secretsmanager create-secret \
  --name tenderpy/api-db-url \
  --secret-string 'postgresql://READ_ONLY_USER:PASSWORD@HOST:PORT/DB?sslmode=require'
```

After changing it, restart the API so it reads the new value: `aws ecs update-service --cluster <ApiClusterName> --service <ApiServiceName> --force-new-deployment`.

The API also answers queries about a tender from its chunks, so its read-only user needs `SELECT` on the two tables they live in. Run this once in the database, as the database owner:

```sql
GRANT SELECT ON chunks, dce_files TO <read-only user>;
```

## 1b. Set up answering (once, by hand)

The dashboard's query box embeds queries with Cloudflare Workers AI (ADR 0003) and writes answers with Claude Haiku 4.5 on Amazon Bedrock. `python -m api` refuses to start without both, so do this before deploying `TenderPyWeb`. The pipeline embeds chunks through the same Cloudflare account and token, so do the Cloudflare part before deploying `TenderPyPipeline` too.

**Cloudflare token.** In the Cloudflare dashboard, create an API token from the *Workers AI* template (the same kind as `CLOUDFLARE_API_TOKEN` in a local `.env`), then store it as plain text. The secret's name is fixed:

```sh
aws secretsmanager create-secret \
  --name tenderpy/cloudflare-api-token \
  --secret-string 'CLOUDFLARE_API_TOKEN_VALUE'
```

**Bedrock model access.** In the Bedrock console, in the stack's region, check that Anthropic's Claude Haiku 4.5 is enabled under *Model access*. The API calls Bedrock in the stack's own region with its task role, so there's no key to store. Haiku 4.5 is called through a cross-region inference profile whose prefix matches the stack's region: set `bedrockModelId` (step 2) to `us.anthropic.claude-haiku-4-5-20251001-v1:0` for a US region, `eu.anthropic.claude-haiku-4-5-20251001-v1:0` for an EU one. Any model that accepts a system prompt in Bedrock's Converse API works the same way. The task role can invoke that model or profile and nothing else.

**Budget alert.** Answers are paid per token on the AWS bill. The API caps them at 200 queries a day, but set an alert anyway, e.g. $10 a month:

```sh
aws budgets create-budget --account-id <ACCOUNT_ID> \
  --budget '{"BudgetName":"tenderpy-monthly","BudgetLimit":{"Amount":"10","Unit":"USD"},"TimeUnit":"MONTHLY","BudgetType":"COST"}' \
  --notifications-with-subscribers '[{"Notification":{"NotificationType":"ACTUAL","ComparisonOperator":"GREATER_THAN","Threshold":80,"ThresholdType":"PERCENTAGE"},"Subscribers":[{"SubscriptionType":"EMAIL","Address":"<alert email>"}]}]'
```

It emails when actual spend passes 80% of the month's budget. Cloudflare Workers AI's free daily allocation (10,000 neurons) covers 200 queries a day and the chunks of about 300 typical tenders. When it runs out during indexing, the tender in progress fails at `CHUNKED`, the run starts no more tenders (`not_reached_by_embedding_quota` in the summary line), and the next run resumes them.

## 2. Set the context values

Set these in the `context` block of `infra/cdk.json`, or pass each one as `-c key=value`:

| Key | What |
|---|---|
| `dbUrlSecretName` | Name of the pipeline's secret from step 1, e.g. `tenderpy/db-url` |
| `apiDbUrlSecretName` | Name of the API's read-only secret from step 1, e.g. `tenderpy/api-db-url` |
| `s3BucketName` | The DCE archive bucket. The pipeline can read and write this bucket only; the API can only read it |
| `s3Region` | The bucket's region |
| `alertEmail` | Address that gets an email when a run crashes |
| `cloudflareAccountId` | The Cloudflare account that embeds chunks (pipeline) and queries (web) with Workers AI. Not a secret: the token is (step 1b) |
| `bedrockModelId` | Web only. The Bedrock model or inference profile that writes answers, e.g. `us.anthropic.claude-haiku-4-5-20251001-v1:0` (step 1b) |
| `pipelineScheduleEnabled` | Pipeline only. `true` to run the pipeline every night, `false` to deploy the schedule paused. Required, so the state is always explicit. `cdk.json` sets it to `false`: see [Pausing and resuming the daily pipeline](#pausing-and-resuming-the-daily-pipeline) |
| `pipelineSettings` | Optional, pipeline only. Extra environment variables for the task, e.g. `{"INDEX_LIMIT": "50", "RUN_TIME_BUDGET_MINUTES": "300"}`. Any `Settings` variable except `DB_URL`. With `-c`, pass it as JSON text: `-c pipelineSettings='{"INDEX_LIMIT": "50"}'` |

## 3. Bootstrap and deploy

From `infra/`:

```sh
npx aws-cdk@2 bootstrap                  # once per account and region
npx aws-cdk@2 deploy TenderPyPipeline
```

Always name the stack: `deploy` on its own refuses to pick one now that there are several.

Every stack in the app is synthesized on each deploy, so all the context values above must be set even when you deploy only one of them.

The first deploy looks up the default VPC and caches it in `cdk.context.json`. Commit that file so later synths give the same result.

After the first deploy, AWS sends a confirmation email to `alertEmail`. No alert arrives until you click the link in it.

## Automatic deploys

`.github/workflows/deploy.yml` runs on every push to `master`, unless only docs, evals or `.scratch/` changed. It runs the tests, then deploys `TenderPyPipeline` and `TenderPyWeb`. On a pull request it only runs the tests. Images and UI builds that are already published are skipped. Start it by hand from `master` with `gh workflow run deploy.yml`.

**Set up once**, before the workflow first reaches `master`. From `infra/`:

```sh
npx aws-cdk@2 deploy TenderPyGithubDeploy   # prints DeployRoleArn
gh secret set AWS_DEPLOY_ROLE_ARN           # each one prompts for the value
gh secret set S3_BUCKET_NAME
gh secret set ALERT_EMAIL
gh secret set CLOUDFLARE_ACCOUNT_ID
```

- **No AWS keys in GitHub.** The workflow assumes a role with a short-lived OIDC token. The role trusts only this repo's `master` branch, so anyone who can push to `master` can deploy.
- **Context values.** The repo is public, so the identifying values in step 2 come from the GitHub secrets above. The others are in the workflow file. `pipelineScheduleEnabled` and `pipelineSettings` come from the committed `cdk.json`. If you change any other value in your local `cdk.json`, change it in the workflow or the secret too, or the next push undoes it.
- **No approval prompt.** A deploy from your machine asks before widening IAM permissions; the workflow doesn't. Review those changes in the pull request.
- **Migrations are not run.** If a change needs one, run `uv run alembic upgrade head` yourself, before merging when the new code depends on it.

## Run a task on demand

The stack outputs (printed by `deploy`, or listed by `aws cloudformation describe-stacks --stack-name TenderPyPipeline`) give everything `run-task` needs:

```sh
aws ecs run-task \
  --cluster <ClusterName> \
  --task-definition <TaskDefinitionArn> \
  --launch-type FARGATE \
  --network-configuration 'awsvpcConfiguration={subnets=[<PublicSubnetIds>],securityGroups=[<SecurityGroupId>],assignPublicIp=ENABLED}'
```

To change settings for one run, add `--overrides '{"containerOverrides":[{"name":"pipeline","environment":[{"name":"INDEX_LIMIT","value":"1"}]}]}'`.

Follow the logs with `aws logs tail <LogGroupName> --follow`.

## Pausing and resuming the daily pipeline

The schedule is paused for now (`pipelineScheduleEnabled` is `false` in `cdk.json`): the project doesn't need new tenders every day, and each run costs Fargate time, S3 storage and database growth. Paused, `DailySchedule` is deployed in the disabled state. The task definition, image, secrets, logs and failure email all stay deployed, so a run can still be started at any time.

- **Resume:** set `"pipelineScheduleEnabled": true` in `cdk.json`, then push it to `master` or run `npx aws-cdk@2 deploy TenderPyPipeline`. The next run is at 02:00 Africa/Casablanca.
- **Pause again:** set it back to `false` and deploy again.
- **One run while paused:** use the `aws ecs run-task` command in [Run a task on demand](#run-a-task-on-demand). The failure email still applies to that run.

Don't pause or resume the schedule in the EventBridge Scheduler console. The stack doesn't know about that change, and the next `cdk deploy TenderPyPipeline` silently sets the schedule back to whatever `cdk.json` says. Change `cdk.json` and deploy, so the repo always says what's deployed.

## When you get an email

An email goes out when a task of this task definition stops with a non-zero exit code (a whole stage crashed), or fails to start (for example, the image or the secret can't be read). Tenders that fail one by one don't send email: they show up in the summary line at the end of the run's log.

If a run can't be started at all (Scheduler's `RunTask` call itself fails), Scheduler retries it for up to an hour and then gives up, so a late start never overlaps the next night's run. That case sends **no** email, because no task ever stops. If the logs show no run for a night, check the schedule's metrics in CloudWatch (`AWS/Scheduler`, `TargetErrorCount`).

## The dashboard (`TenderPyWeb`)

```
browser ── CloudFront ──┬── /*      ──► S3 bucket (the built UI)
                        └── /api/*  ──► load balancer ──► Fargate (python -m api)
```

- **One URL.** The UI calls the API under `/api` (as the Vite dev server does locally). A CloudFront Function strips that prefix before the request reaches the API, so there is no CORS. Another sends client-side routes (`/tenders/42`) to `index.html`.
- **API:** one 0.25 vCPU / 512 MB Fargate task from `Dockerfile.api`, with base dependencies only (no torch or Docling). It reads `DB_URL` from the read-only secret and `CLOUDFLARE_API_TOKEN` from `tenderpy/cloudflare-api-token`. Its role can only *read* the DCE archive bucket and invoke the configured Bedrock model. A deploy starts the new task before stopping the old one, and rolls back if the new one never becomes healthy.
- **Load balancer:** accepts requests only from CloudFront's addresses (the AWS-managed `com.amazonaws.global.cloudfront.origin-facing` prefix list). Its health check calls `/live`, which answers 200 whenever the API is up, without touching the database. `/health` answers 503 while the database is unreachable, which a load balancer can't count as healthy (it accepts only 200–499), and replacing a working API wouldn't fix that anyway.
- **UI:** `cdk deploy` builds it (`npm ci && npm run build` in `ui/`, with your npm, or in a Node container if npm isn't installed), uploads it to a private bucket that only CloudFront can read, and clears CloudFront's cache.
- **Methods:** CloudFront passes every method under `/api/*`, because queries are `POST`ed to the answers endpoint. The API answers 405 to anything it has no route for.
- **No login.** Anyone with the URL can browse tenders, download DCE archives and ask queries. Queries are capped at 200 a day across all users and 500 characters each.
- **Cost:** roughly $25–30 a month, mostly the load balancer and the task. CloudFront and S3 are a few cents at this traffic. Answers add Bedrock tokens, at most 200 queries a day: see the budget alert in step 1b.

### Deploy

After steps 1 and 2 above, from `infra/`:

```sh
npx aws-cdk@2 deploy TenderPyWeb
```

The first deploy takes 10–15 minutes, mostly CloudFront. It prints `WebUrl`, the dashboard's address. `WebUrl/api/health` should answer `{"database":"ok"}`.

The first deploy also looks up CloudFront's prefix list and caches it in `cdk.context.json`. Commit that file.

A push to `master` ships a new version of the API or the UI (see [Automatic deploys](#automatic-deploys)). To do it by hand, deploy `TenderPyWeb` again from an up-to-date `master`. Deploying it never changes the pipeline stack, and the other way round.

### When something's wrong

- `WebUrl/api/health` answers `{"database":"unreachable", ...}`: the API is up but can't reach the database. Check the secret's value and that the database accepts connections from the task's public IP.
- The query box says "Search is unavailable right now": Cloudflare or Bedrock failed. The API logs say which (`Answering failed: ...`). Check the Cloudflare token, and that Haiku 4.5 access is enabled in Bedrock.
- `WebUrl/api/...` answers 502 or 504: the load balancer has no healthy task. Look at the service's events in the ECS console and at the logs: `aws logs tail <ApiLogGroupName> --follow`.

## Tests

```sh
uv run --group infra pytest infra/tests
```

These check the synthesized template without contacting AWS.
