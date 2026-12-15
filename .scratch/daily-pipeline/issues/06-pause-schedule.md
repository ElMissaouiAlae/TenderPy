# 06: Pause the daily schedule without removing it

**What to build:** A `pipelineScheduleEnabled` CDK context value. When it's `false`, `DailySchedule` is deployed in the disabled state, and the task definition, image, secrets, logs and failure alert stay deployed as they are. `infra/cdk.json` sets it to `false` for now: the side project doesn't need new tenders daily, and each run costs Fargate time, S3 storage and database growth. A new section in the infra README, "Pausing and resuming the daily pipeline", explains how to resume (set `true`, `cdk deploy TenderPyPipeline`), how to do one on-demand run with the existing `aws ecs run-task` command, and why not to disable it in the console (the next deploy would silently re-enable it).

**Blocked by:** none. Ships on its own branch, `chore/pause-daily-pipeline`, separate from `tender-answers`.

**Status:** ready-for-human

- [x] CDK infra tests cover the schedule being disabled when the value is `false` and enabled when `true`, and the task definition is present either way.
- [x] A missing value fails synth with the same "CDK context value ... is required" error as the other required values, so the state is always explicit.
- [x] The infra README section is written, and `TenderPyPipeline` in its overview says the schedule can be paused.
- [ ] After `cdk deploy TenderPyPipeline`, the schedule shows as disabled in EventBridge Scheduler.

## Comments

Code, tests and README shipped on `chore/pause-daily-pipeline`. Also handled: `-c pipelineScheduleEnabled=false` arrives as text, so `"true"`/`"false"` are parsed and any other value fails synth. Left for a human: run `npx aws-cdk@2 deploy TenderPyPipeline` and check the schedule shows as disabled in EventBridge Scheduler, then tick the last box and set `Status: done`.
