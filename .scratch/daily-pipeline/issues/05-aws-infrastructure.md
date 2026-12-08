# 05: AWS infrastructure in CDK, runs daily at 02:00 Casablanca

**What to build:** `cdk deploy` from `infra/` creates everything that runs the pipeline daily on AWS: the image in ECR, a Fargate task, the schedule, logs and the failure email. See `.scratch/daily-pipeline/spec.md` and `docs/adr/0002-scheduled-pipeline-on-fargate.md`.

**Blocked by:** 04

**Status:** ready-for-human

- [x] `aws-cdk-lib` and `constructs` in a new `infra` dependency group. CDK app in `infra/`, with its own `cdk.json`
- [x] CDK context supplies: the Secrets Manager secret name for `DB_URL`, the S3 bucket name and region, and the alert email address
- [x] The image is a `DockerImageAsset` built from the root `Dockerfile`
- [x] ECS cluster in the default VPC. Fargate task definition: 4 vCPU, 16 GB memory, 50 GB ephemeral storage, x86_64
- [x] `DB_URL` is injected from the secret. The other settings are plain environment variables
- [x] The task role can read and write the DCE archive bucket only
- [x] CloudWatch log group with 30-day retention
- [x] EventBridge Scheduler: `cron(0 2 * * ? *)`, time zone `Africa/Casablanca`, flexible window off, runs the task in the default VPC's public subnets with a public IP
- [x] SNS topic with an email subscription, plus an EventBridge rule that publishes to it when a task of this task definition stops with a non-zero exit code
- [x] `aws_cdk.assertions` test on the synthesized template covering the schedule, task size, secret injection, role policy, log retention and failure rule
- [x] A short `infra/README.md`: create the secret by hand once, set the context values, run `cdk bootstrap` and `cdk deploy`, run a task on demand with `aws ecs run-task`
- [ ] Manual (human): deployed, one on-demand task completes, and a forced failure sends the email

## Comments

- Agent (2026-12-08): Stack in `infra/tenderpy_infra/pipeline_stack.py`, app in `infra/app.py`, context keys in `infra/cdk.json` (left empty, so deploy fails with a clear message until they're set). 14 `aws_cdk.assertions` tests in `infra/tests/` (`uv run --group infra pytest infra/tests`). Additions beyond the boxes:
  - The failure rule also fires when a task fails to start (`stopCode` `TaskFailedToStart`, for example an unreadable secret or image). Such tasks have no exit code and would otherwise fail silently.
  - Scheduler gives up on a run it can't start after 1 hour, so it never overlaps the next night's run. That case sends no email (README says where to look).
  - An optional `pipelineSettings` context value (JSON) becomes plain env vars, for user story 16. `DB_URL` is refused there.
  - An outbound-only security group, and stack outputs for `aws ecs run-task`.
  - `.dockerignore` also keeps out `api/`, `retrieval/`, `alembic/` and root `*.md`, so editing docs doesn't give the task a new revision.

  Synth checked locally without AWS. Nothing deployed: the CDK CLI isn't installed and there are no credentials here. The last box needs a human: set the context values, `cdk bootstrap`, `cdk deploy`, confirm the SNS subscription email, run one task on demand, and force a failure (for example `--overrides` with `RUN_TIME_BUDGET_MINUTES=abc`, which makes `Settings.from_env()` raise).

