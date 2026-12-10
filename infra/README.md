# Daily pipeline on AWS

AWS CDK (Python) for the daily pipeline: one Fargate task that runs `python -m pipeline` every day at 02:00 Africa/Casablanca, with logs in CloudWatch for 30 days and an email when a run crashes. See `.scratch/daily-pipeline/spec.md` and `docs/adr/0002-scheduled-pipeline-on-fargate.md`.

`cdk deploy` builds the image from the root `Dockerfile` and pushes it to ECR, so Docker must be running. The image is built for x86_64.

## Prerequisites

- An AWS profile for the target account and region (`aws configure`, or `AWS_PROFILE=...`).
- Node.js, for the CDK CLI. The commands below use `npx aws-cdk@2`. If you've installed it globally, `cdk` works too.
- `uv`. The CDK app runs with `uv run --group infra`, which installs `aws-cdk-lib` and `constructs` the first time.

## 1. Create the database secret (once, by hand)

The `DB_URL` value never appears in code or in CloudFormation. Store the plain connection string as the secret's value:

```sh
aws secretsmanager create-secret \
  --name tenderpy/db-url \
  --secret-string 'postgresql://USER:PASSWORD@HOST:PORT/DB?sslmode=require'
```

To change it later, run `aws secretsmanager put-secret-value`. The next run picks up the new value.

## 2. Set the context values

Set these in the `context` block of `infra/cdk.json`, or pass each one as `-c key=value`:

| Key | What |
|---|---|
| `dbUrlSecretName` | Name of the secret from step 1, e.g. `tenderpy/db-url` |
| `s3BucketName` | The DCE archive bucket. The task can read and write this bucket only |
| `s3Region` | The bucket's region |
| `alertEmail` | Address that gets an email when a run crashes |
| `pipelineSettings` | Optional. Extra environment variables for the task, e.g. `{"INDEX_LIMIT": "50", "RUN_TIME_BUDGET_MINUTES": "300"}`. Any `Settings` variable except `DB_URL`. With `-c`, pass it as JSON text: `-c pipelineSettings='{"INDEX_LIMIT": "50"}'` |

## 3. Bootstrap and deploy

From `infra/`:

```sh
npx aws-cdk@2 bootstrap   # once per account and region
npx aws-cdk@2 deploy
```

The first deploy looks up the default VPC and caches it in `cdk.context.json`. Commit that file so later synths give the same result.

After the first deploy, AWS sends a confirmation email to `alertEmail`. No alert arrives until you click the link in it.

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

## When you get an email

An email goes out when a task of this task definition stops with a non-zero exit code (a whole stage crashed), or fails to start (for example, the image or the secret can't be read). Tenders that fail one by one don't send email: they show up in the summary line at the end of the run's log.

If a run can't be started at all (Scheduler's `RunTask` call itself fails), Scheduler retries it for up to an hour and then gives up, so a late start never overlaps the next night's run. That case sends **no** email, because no task ever stops. If the logs show no run for a night, check the schedule's metrics in CloudWatch (`AWS/Scheduler`, `TargetErrorCount`).

## Tests

```sh
uv run --group infra pytest infra/tests
```

These check the synthesized template without contacting AWS.
