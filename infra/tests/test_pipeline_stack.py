"""The daily pipeline stack, checked on its synthesized CloudFormation template."""

import pytest

pytest.importorskip("aws_cdk", reason="needs the infra dependency group")

from aws_cdk import App, Environment
from aws_cdk.assertions import Template
from tenderpy_infra.pipeline_stack import PipelineStack

CONTEXT = {
    "dbUrlSecretName": "tenderpy/db-url",
    "s3BucketName": "tenderpy-dce-archives",
    "s3Region": "eu-west-3",
    "alertEmail": "ops@example.com",
    "cloudflareAccountId": "cf-account-123",
    "pipelineScheduleEnabled": True,
}


def _synth(outdir, *, without=(), **extra_context) -> Template:
    context = {k: v for k, v in CONTEXT.items() if k not in without}
    app = App(context={**context, **extra_context}, outdir=str(outdir))
    stack = PipelineStack(
        app,
        "TenderPyPipeline",
        env=Environment(account="123456789012", region="eu-west-3"),
    )
    return Template.from_stack(stack)


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> Template:
    return _synth(tmp_path_factory.mktemp("cdk.out"))


def test_runs_daily_at_two_in_the_morning_casablanca_time(template):
    template.has_resource_properties(
        "AWS::Scheduler::Schedule",
        {
            "ScheduleExpression": "cron(0 2 * * ? *)",
            "ScheduleExpressionTimezone": "Africa/Casablanca",
            "FlexibleTimeWindow": {"Mode": "OFF"},
        },
    )


def test_schedule_is_deployed_disabled_when_paused(tmp_path):
    template = _synth(tmp_path, pipelineScheduleEnabled=False)

    template.has_resource_properties("AWS::Scheduler::Schedule", {"State": "DISABLED"})
    template.resource_count_is("AWS::ECS::TaskDefinition", 1)


def test_schedule_is_enabled_when_not_paused(template):
    template.has_resource_properties("AWS::Scheduler::Schedule", {"State": "ENABLED"})
    template.resource_count_is("AWS::ECS::TaskDefinition", 1)


def test_a_schedule_that_cannot_start_the_task_gives_up_within_the_hour(template):
    # Retrying for longer could start a run that overlaps the next night's.
    template.has_resource_properties(
        "AWS::Scheduler::Schedule",
        {"Target": {"RetryPolicy": {"MaximumEventAgeInSeconds": 3600}}},
    )


def test_task_has_4_vcpu_16_gb_memory_and_50_gb_disk_on_x86(template):
    template.has_resource_properties(
        "AWS::ECS::TaskDefinition",
        {
            "Cpu": "4096",
            "Memory": "16384",
            "EphemeralStorage": {"SizeInGiB": 50},
            "RuntimePlatform": {
                "CpuArchitecture": "X86_64",
                "OperatingSystemFamily": "LINUX",
            },
            "RequiresCompatibilities": ["FARGATE"],
        },
    )


def _task_definition(template: Template) -> dict:
    (task_definition,) = template.find_resources("AWS::ECS::TaskDefinition").values()
    return task_definition["Properties"]


def _pipeline_container(template: Template) -> dict:
    (container,) = _task_definition(template)["ContainerDefinitions"]
    return container


def _environment(template: Template) -> dict[str, str]:
    return {
        var["Name"]: var["Value"]
        for var in _pipeline_container(template)["Environment"]
    }


def _secrets(template: Template) -> dict[str, str]:
    return {
        secret["Name"]: str(secret["ValueFrom"])
        for secret in _pipeline_container(template)["Secrets"]
    }


def test_db_url_comes_from_the_secret_and_never_a_plain_env_var(template):
    assert "tenderpy/db-url" in _secrets(template)["DB_URL"]
    assert "DB_URL" not in _environment(template)


def test_chunks_are_embedded_with_the_cloudflare_account_and_token_secret(template):
    # Indexing embeds through Cloudflare Workers AI (ADR 0003).
    secrets = _secrets(template)
    assert set(secrets) == {"DB_URL", "CLOUDFLARE_API_TOKEN"}
    assert "tenderpy/cloudflare-api-token" in secrets["CLOUDFLARE_API_TOKEN"]
    environment = _environment(template)
    assert environment["CLOUDFLARE_ACCOUNT_ID"] == "cf-account-123"
    assert "CLOUDFLARE_API_TOKEN" not in environment


def test_missing_cloudflare_account_is_reported(tmp_path):
    with pytest.raises(ValueError, match="cloudflareAccountId"):
        _synth(tmp_path, without=("cloudflareAccountId",))


def test_bucket_and_region_are_plain_env_vars(template):
    environment = _environment(template)

    assert environment["S3_BUCKET_NAME"] == "tenderpy-dce-archives"
    assert environment["S3_REGION"] == "eu-west-3"


def _task_role_statements(template: Template) -> list[dict]:
    task_role_id = _task_definition(template)["TaskRoleArn"]["Fn::GetAtt"][0]
    return [
        statement
        for policy in template.find_resources("AWS::IAM::Policy").values()
        if {"Ref": task_role_id} in policy["Properties"]["Roles"]
        for statement in policy["Properties"]["PolicyDocument"]["Statement"]
    ]


def _arn_text(value) -> str:
    """A resource ARN as text, with CloudFormation joins written out."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and "Fn::Join" in value:
        separator, parts = value["Fn::Join"]
        return separator.join(_arn_text(part) for part in parts)
    if isinstance(value, dict) and "Ref" in value:
        return "${" + value["Ref"] + "}"
    raise AssertionError(f"unexpected resource expression: {value!r}")


def test_task_role_reads_and_writes_the_archive_bucket_only(template):
    statements = _task_role_statements(template)
    actions = set()
    resources = set()
    for statement in statements:
        assert statement["Effect"] == "Allow"
        actions.update(
            statement["Action"]
            if isinstance(statement["Action"], list)
            else [statement["Action"]]
        )
        resource = statement["Resource"]
        resources.update(
            _arn_text(r)
            for r in (resource if isinstance(resource, list) else [resource])
        )

    assert {"s3:GetObject*", "s3:PutObject", "s3:List*"} <= actions
    assert all(action.startswith("s3:") for action in actions)
    assert resources == {
        "arn:${AWS::Partition}:s3:::tenderpy-dce-archives",
        "arn:${AWS::Partition}:s3:::tenderpy-dce-archives/*",
    }


def test_container_logs_to_a_group_kept_for_30_days(template):
    (log_group_id,) = template.find_resources(
        "AWS::Logs::LogGroup", {"Properties": {"RetentionInDays": 30}}
    )

    log_options = _pipeline_container(template)["LogConfiguration"]
    assert log_options["LogDriver"] == "awslogs"
    assert log_options["Options"]["awslogs-group"] == {"Ref": log_group_id}


def _failure_rule(template: Template) -> dict:
    (rule,) = template.find_resources(
        "AWS::Events::Rule",
        {"Properties": {"EventPattern": {"detail-type": ["ECS Task State Change"]}}},
    ).values()
    return rule["Properties"]


def test_alert_email_is_subscribed_to_the_failure_topic(template):
    template.has_resource_properties(
        "AWS::SNS::Subscription", {"Protocol": "email", "Endpoint": "ops@example.com"}
    )


def test_failure_rule_matches_stopped_tasks_of_this_task_definition(template):
    (task_definition_id,) = template.find_resources("AWS::ECS::TaskDefinition")
    pattern = _failure_rule(template)["EventPattern"]

    assert pattern["source"] == ["aws.ecs"]
    assert pattern["detail"]["lastStatus"] == ["STOPPED"]
    assert pattern["detail"]["taskDefinitionArn"] == [{"Ref": task_definition_id}]


def test_failure_rule_matches_a_non_zero_exit_or_a_task_that_never_started(template):
    alternatives = _failure_rule(template)["EventPattern"]["detail"]["$or"]

    assert {"containers": {"exitCode": [{"anything-but": 0}]}} in alternatives
    assert {"stopCode": ["TaskFailedToStart"]} in alternatives


def test_failure_rule_publishes_to_the_topic(template):
    (topic_id,) = template.find_resources("AWS::SNS::Topic")
    (target,) = _failure_rule(template)["Targets"]

    assert target["Arn"] == {"Ref": topic_id}


def test_pipeline_settings_from_context_become_plain_env_vars(tmp_path):
    template = _synth(
        tmp_path,
        pipelineSettings={"REQUEST_DELAY_SECONDS": "2", "INDEX_LIMIT": "50"},
    )

    environment = _environment(template)
    assert environment["REQUEST_DELAY_SECONDS"] == "2"
    assert environment["INDEX_LIMIT"] == "50"


def test_db_url_cannot_be_set_as_a_pipeline_setting(tmp_path):
    with pytest.raises(ValueError, match="DB_URL"):
        _synth(tmp_path, pipelineSettings={"DB_URL": "postgresql://user:pw@host/db"})


def test_pipeline_settings_passed_with_dash_c_as_json_text_are_read(tmp_path):
    # `cdk deploy -c pipelineSettings='{"INDEX_LIMIT": "50"}'` passes a string.
    template = _synth(tmp_path, pipelineSettings='{"INDEX_LIMIT": "50"}')

    assert _environment(template)["INDEX_LIMIT"] == "50"


def test_schedule_state_must_be_set_explicitly(tmp_path):
    with pytest.raises(
        ValueError, match="CDK context value 'pipelineScheduleEnabled' is required"
    ):
        _synth(tmp_path, without={"pipelineScheduleEnabled"})


@pytest.mark.parametrize(
    ("text", "state"), [("false", "DISABLED"), ("true", "ENABLED")]
)
def test_schedule_state_passed_with_dash_c_as_text_is_read(tmp_path, text, state):
    # `cdk deploy -c pipelineScheduleEnabled=false` passes a string.
    template = _synth(tmp_path, pipelineScheduleEnabled=text)

    template.has_resource_properties("AWS::Scheduler::Schedule", {"State": state})


def test_schedule_state_that_is_not_true_or_false_fails_synth(tmp_path):
    with pytest.raises(
        ValueError, match="pipelineScheduleEnabled must be true or false"
    ):
        _synth(tmp_path, pipelineScheduleEnabled="no")
