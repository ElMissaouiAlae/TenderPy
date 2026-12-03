# 05: AWS infrastructure in CDK, runs daily at 02:00 Casablanca

**What to build:** `cdk deploy` from `infra/` creates everything that runs the pipeline daily on AWS: the image in ECR, a Fargate task, the schedule, logs and the failure email. See `.scratch/daily-pipeline/spec.md` and `docs/adr/0002-scheduled-pipeline-on-fargate.md`.

**Blocked by:** 04

**Status:** ready-for-agent

- [ ] `aws-cdk-lib` and `constructs` in a new `infra` dependency group. CDK app in `infra/`, with its own `cdk.json`
- [ ] CDK context supplies: the Secrets Manager secret name for `DB_URL`, the S3 bucket name and region, and the alert email address
- [ ] The image is a `DockerImageAsset` built from the root `Dockerfile`
- [ ] ECS cluster in the default VPC. Fargate task definition: 4 vCPU, 16 GB memory, 50 GB ephemeral storage, x86_64
- [ ] `DB_URL` is injected from the secret. The other settings are plain environment variables
- [ ] The task role can read and write the DCE archive bucket only
- [ ] CloudWatch log group with 30-day retention
- [ ] EventBridge Scheduler: `cron(0 2 * * ? *)`, time zone `Africa/Casablanca`, flexible window off, runs the task in the default VPC's public subnets with a public IP
- [ ] SNS topic with an email subscription, plus an EventBridge rule that publishes to it when a task of this task definition stops with a non-zero exit code
- [ ] `aws_cdk.assertions` test on the synthesized template covering the schedule, task size, secret injection, role policy, log retention and failure rule
- [ ] A short `infra/README.md`: create the secret by hand once, set the context values, run `cdk bootstrap` and `cdk deploy`, run a task on demand with `aws ecs run-task`
- [ ] Manual (human): deployed, one on-demand task completes, and a forced failure sends the email

## Comments
