"""The stack that runs `python -m pipeline` once a day on ECS Fargate (ADR 0002)."""

from __future__ import annotations

import json
from pathlib import Path

from aws_cdk import CfnOutput, Duration, Stack, TimeZone
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_events as events
from aws_cdk import aws_events_targets as events_targets
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_scheduler as scheduler
from aws_cdk import aws_scheduler_targets as scheduler_targets
from aws_cdk import aws_secretsmanager as secretsmanager
from aws_cdk import aws_sns as sns
from aws_cdk import aws_sns_subscriptions as sns_subscriptions
from constructs import Construct

from tenderpy_infra.web_stack import CLOUDFLARE_API_TOKEN_SECRET_NAME

# The repo root, where the pipeline's Dockerfile is.
REPO_ROOT = Path(__file__).resolve().parents[2]

# What a true/false context value may be: JSON booleans from cdk.json, or text
# from `-c`.
_FLAG_VALUES = {True: True, False: False, "true": True, "false": False}


class PipelineStack(Stack):
    """The daily pipeline: image, Fargate task, schedule, logs and failure email.

    Reads its deployment values from CDK context (see infra/README.md):
    dbUrlSecretName, s3BucketName, s3Region, alertEmail, cloudflareAccountId,
    pipelineScheduleEnabled and, optionally, pipelineSettings.
    With pipelineScheduleEnabled false the schedule is deployed disabled and
    everything else stays, so a run can still be started on demand.
    """

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        db_url_secret_name = self._require_context("dbUrlSecretName")
        bucket_name = self._require_context("s3BucketName")
        bucket_region = self._require_context("s3Region")
        alert_email = self._require_context("alertEmail")
        cloudflare_account_id = self._require_context("cloudflareAccountId")
        pipeline_settings = self._pipeline_settings()
        schedule_enabled = self._require_flag_context("pipelineScheduleEnabled")

        vpc = ec2.Vpc.from_lookup(self, "DefaultVpc", is_default=True)
        cluster = ecs.Cluster(self, "Cluster", vpc=vpc)

        image = ecr_assets.DockerImageAsset(
            self,
            "PipelineImage",
            directory=str(REPO_ROOT),
            platform=ecr_assets.Platform.LINUX_AMD64,
        )

        task_definition = ecs.FargateTaskDefinition(
            self,
            "PipelineTask",
            cpu=4096,
            memory_limit_mib=16384,
            ephemeral_storage_gib=50,
            runtime_platform=ecs.RuntimePlatform(
                cpu_architecture=ecs.CpuArchitecture.X86_64,
                operating_system_family=ecs.OperatingSystemFamily.LINUX,
            ),
        )
        log_group = logs.LogGroup(
            self, "PipelineLogs", retention=logs.RetentionDays.ONE_MONTH
        )
        task_definition.add_container(
            "pipeline",
            image=ecs.ContainerImage.from_docker_image_asset(image),
            secrets={
                "DB_URL": ecs.Secret.from_secrets_manager(
                    secretsmanager.Secret.from_secret_name_v2(
                        self, "DbUrlSecret", db_url_secret_name
                    )
                ),
                # Chunks are embedded by Cloudflare Workers AI (ADR 0003).
                "CLOUDFLARE_API_TOKEN": ecs.Secret.from_secrets_manager(
                    secretsmanager.Secret.from_secret_name_v2(
                        self, "CloudflareApiTokenSecret", CLOUDFLARE_API_TOKEN_SECRET_NAME
                    )
                ),
            },
            environment={
                **pipeline_settings,
                "S3_BUCKET_NAME": bucket_name,
                "S3_REGION": bucket_region,
                "CLOUDFLARE_ACCOUNT_ID": cloudflare_account_id,
            },
            logging=ecs.LogDrivers.aws_logs(
                stream_prefix="pipeline", log_group=log_group
            ),
        )

        # S3 access comes from the task role, never from keys in the task.
        s3.Bucket.from_bucket_name(self, "ArchiveBucket", bucket_name).grant_read_write(
            task_definition.task_role
        )

        security_group = ec2.SecurityGroup(
            self,
            "PipelineSecurityGroup",
            vpc=vpc,
            description="Daily pipeline task: outbound only",
            allow_all_outbound=True,
        )

        scheduler.Schedule(
            self,
            "DailySchedule",
            description="Runs the daily pipeline at 02:00 Moroccan time",
            enabled=schedule_enabled,
            schedule=scheduler.ScheduleExpression.cron(
                minute="0",
                hour="2",
                time_zone=TimeZone.AFRICA_CASABLANCA,
            ),
            target=scheduler_targets.EcsRunFargateTask(
                cluster,
                task_definition=task_definition,
                vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC),
                assign_public_ip=True,
                security_groups=[security_group],
                # Give up on a run that can't start rather than start it late
                # enough to overlap the next one.
                max_event_age=Duration.hours(1),
            ),
        )

        self._alert_on_failure(task_definition, log_group, alert_email)

        # What `aws ecs run-task` needs to start a run on demand (see README.md).
        public_subnets = vpc.select_subnets(
            subnet_type=ec2.SubnetType.PUBLIC
        ).subnet_ids
        CfnOutput(self, "ClusterName", value=cluster.cluster_name)
        CfnOutput(self, "TaskDefinitionArn", value=task_definition.task_definition_arn)
        CfnOutput(self, "PublicSubnetIds", value=",".join(public_subnets))
        CfnOutput(self, "SecurityGroupId", value=security_group.security_group_id)
        CfnOutput(self, "LogGroupName", value=log_group.log_group_name)

    def _alert_on_failure(
        self,
        task_definition: ecs.FargateTaskDefinition,
        log_group: logs.LogGroup,
        alert_email: str,
    ) -> None:
        """Email when a run crashes: a non-zero exit, or a task that never started.

        Tenders failing one by one don't change the exit code, so they send nothing.
        """
        topic = sns.Topic(
            self, "PipelineFailures", display_name="TenderPy pipeline failures"
        )
        topic.add_subscription(sns_subscriptions.EmailSubscription(alert_email))

        event_field = events.EventField.from_path
        events.Rule(
            self,
            "PipelineFailedRule",
            description="A daily pipeline task stopped with a non-zero exit code or failed to start",
            event_pattern=events.EventPattern(
                source=["aws.ecs"],
                detail_type=["ECS Task State Change"],
                detail={
                    "lastStatus": ["STOPPED"],
                    "taskDefinitionArn": [task_definition.task_definition_arn],
                    "$or": [
                        {"containers": {"exitCode": [{"anything-but": 0}]}},
                        {"stopCode": ["TaskFailedToStart"]},
                    ],
                },
            ),
            targets=[
                events_targets.SnsTopic(
                    topic,
                    message=events.RuleTargetInput.from_multiline_text(
                        "The TenderPy daily pipeline task failed.\n"
                        f"Stop code: {event_field('$.detail.stopCode')}\n"
                        f"Reason: {event_field('$.detail.stoppedReason')}\n"
                        f"Task: {event_field('$.detail.taskArn')}\n"
                        f"Logs: CloudWatch log group {log_group.log_group_name}"
                    ),
                )
            ],
        )

    def _pipeline_settings(self) -> dict[str, str]:
        """Optional `pipelineSettings` context: env var name to value, for example
        {"INDEX_LIMIT": "50"}. They become plain environment variables, so the
        database URL may never be one of them.
        """
        settings = self.node.try_get_context("pipelineSettings") or {}
        if isinstance(settings, str):  # `-c pipelineSettings='{...}'` arrives as text
            settings = json.loads(settings)
        if "DB_URL" in settings:
            raise ValueError(
                "pipelineSettings must not contain DB_URL: it comes from the "
                "Secrets Manager secret named by dbUrlSecretName"
            )
        return {name: str(value) for name, value in settings.items()}

    def _require_context(self, key: str) -> str:
        value = self.node.try_get_context(key)
        if not value:
            raise _missing_context(key)
        return str(value)

    def _require_flag_context(self, key: str) -> bool:
        value = self.node.try_get_context(key)
        if value is None or value == "":
            raise _missing_context(key)
        # `-c key=false` arrives as text, and "false" is truthy.
        normalized = value.lower() if isinstance(value, str) else value
        if normalized not in _FLAG_VALUES:
            raise ValueError(f"{key} must be true or false, got {value!r}")
        return _FLAG_VALUES[normalized]


def _missing_context(key: str) -> ValueError:
    return ValueError(
        f"CDK context value '{key}' is required: set it in infra/cdk.json "
        f"or pass -c {key}=... (see infra/README.md)"
    )
