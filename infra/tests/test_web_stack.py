"""The web stack (API on Fargate behind CloudFront, UI from S3), checked on its
synthesized CloudFormation template."""

from pathlib import Path

import pytest

pytest.importorskip("aws_cdk", reason="needs the infra dependency group")

from aws_cdk import App, Environment
from aws_cdk.assertions import Match, Template
from tenderpy_infra.web_stack import WebStack

CONTEXT = {
    "apiDbUrlSecretName": "tenderpy/api-db-url",
    "dbUrlSecretName": "tenderpy/db-url",
    "s3BucketName": "tenderpy-dce-archives",
    "s3Region": "us-east-1",
    "cloudflareAccountId": "cf-account-123",
    "bedrockModelId": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
    # Don't build the UI while synthesizing in tests: no npm or Docker run.
    "aws:cdk:bundling-stacks": [],
}


def _app(outdir, **context_overrides) -> App:
    return App(context={**CONTEXT, **context_overrides}, outdir=str(outdir))


def _stack(app: App) -> WebStack:
    return WebStack(
        app, "TenderPyWeb", env=Environment(account="123456789012", region="us-east-1")
    )


@pytest.fixture(scope="module")
def synthesized(tmp_path_factory):
    outdir = tmp_path_factory.mktemp("cdk.out")
    app = _app(outdir)
    stack = _stack(app)
    template = Template.from_stack(stack)  # synthesizes the app into outdir
    return template, outdir


@pytest.fixture(scope="module")
def template(synthesized) -> Template:
    return synthesized[0]


# --- The API service -------------------------------------------------------


def _api_task_definition(template: Template) -> dict:
    (task_definition,) = template.find_resources("AWS::ECS::TaskDefinition").values()
    return task_definition["Properties"]


def _api_container(template: Template) -> dict:
    (container,) = _api_task_definition(template)["ContainerDefinitions"]
    return container


def test_api_runs_as_one_small_x86_fargate_task(template):
    template.has_resource_properties(
        "AWS::ECS::TaskDefinition",
        {
            "Cpu": "256",
            "Memory": "512",
            "RuntimePlatform": {
                "CpuArchitecture": "X86_64",
                "OperatingSystemFamily": "LINUX",
            },
        },
    )
    template.has_resource_properties(
        "AWS::ECS::Service", {"DesiredCount": 1, "LaunchType": "FARGATE"}
    )


def test_a_failed_deployment_rolls_back_to_the_last_working_api(template):
    template.has_resource_properties(
        "AWS::ECS::Service",
        {
            "DeploymentConfiguration": Match.object_like(
                {"DeploymentCircuitBreaker": {"Enable": True, "Rollback": True}}
            )
        },
    )


def test_api_listens_on_all_interfaces_on_port_8000(template):
    container = _api_container(template)
    assert [mapping["ContainerPort"] for mapping in container["PortMappings"]] == [8000]
    assert container["Command"] == ["--host", "0.0.0.0", "--port", "8000"]


def _api_secrets(template: Template) -> dict[str, str]:
    return {
        secret["Name"]: str(secret["ValueFrom"])
        for secret in _api_container(template)["Secrets"]
    }


def test_api_reads_its_database_url_from_the_api_secret_not_the_pipelines(template):
    secret_arn = _api_secrets(template)["DB_URL"]
    assert "tenderpy/api-db-url" in secret_arn
    assert "tenderpy/db-url" not in secret_arn.replace("tenderpy/api-db-url", "")


def test_api_reads_the_cloudflare_token_from_its_secret(template):
    secrets = _api_secrets(template)
    assert set(secrets) == {"DB_URL", "CLOUDFLARE_API_TOKEN"}
    assert "tenderpy/cloudflare-api-token" in secrets["CLOUDFLARE_API_TOKEN"]


def test_api_gets_its_settings_and_no_secret_in_plain_text(template):
    environment = {
        variable["Name"]: variable["Value"]
        for variable in _api_container(template)["Environment"]
    }
    assert environment == {
        "S3_BUCKET_NAME": "tenderpy-dce-archives",
        "S3_REGION": "us-east-1",
        "CLOUDFLARE_ACCOUNT_ID": "cf-account-123",
        "BEDROCK_MODEL_ID": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
        # Bedrock is called in the stack's own region.
        "AWS_BEDROCK_REGION": "us-east-1",
    }


def _task_role_actions(template: Template) -> set[str]:
    role_ref = _api_task_definition(template)["TaskRoleArn"]["Fn::GetAtt"][0]
    actions: set[str] = set()
    for policy in template.find_resources("AWS::IAM::Policy").values():
        roles = policy["Properties"]["Roles"]
        if {"Ref": role_ref} not in roles:
            continue
        for statement in policy["Properties"]["PolicyDocument"]["Statement"]:
            action = statement["Action"]
            actions.update([action] if isinstance(action, str) else action)
    return actions


def test_api_can_only_read_dce_archives_and_invoke_bedrock(template):
    actions = _task_role_actions(template)
    assert actions, "the API task role should be allowed to read the bucket"
    assert all(
        action.startswith(("s3:Get", "s3:List")) or action == "bedrock:InvokeModel"
        for action in actions
    ), actions
    assert "bedrock:InvokeModel" in actions


def _arn(value) -> str:
    """An ARN from the template, with the partition and account filled in."""
    if isinstance(value, str):
        return value
    parts = value["Fn::Join"][1]
    names = {"AWS::Partition": "aws", "AWS::AccountId": "123456789012"}
    return "".join(part if isinstance(part, str) else names[part["Ref"]] for part in parts)


def _bedrock_resources(template: Template) -> set[str]:
    resources: set[str] = set()
    for policy in template.find_resources("AWS::IAM::Policy").values():
        for statement in policy["Properties"]["PolicyDocument"]["Statement"]:
            if statement["Action"] == "bedrock:InvokeModel":
                resource = statement["Resource"]
                resources.update(
                    _arn(r) for r in (resource if isinstance(resource, list) else [resource])
                )
    return resources


def test_api_can_invoke_only_the_configured_inference_profile_and_its_model(template):
    # A cross-region inference profile routes to the model in several regions,
    # so the model is allowed in any region; no other model or profile is.
    assert _bedrock_resources(template) == {
        "arn:aws:bedrock:us-east-1:123456789012:inference-profile/us.anthropic.claude-haiku-4-5-20251001-v1:0",
        "arn:aws:bedrock:*::foundation-model/anthropic.claude-haiku-4-5-20251001-v1:0",
    }


def test_api_can_invoke_only_the_configured_model_in_its_region(tmp_path):
    app = _app(tmp_path, bedrockModelId="anthropic.claude-haiku-4-5-20251001-v1:0")
    template = Template.from_stack(_stack(app))
    assert _bedrock_resources(template) == {
        "arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-haiku-4-5-20251001-v1:0",
    }


def test_load_balancer_checks_the_api_is_up_even_while_the_database_is_down(template):
    # /health answers 503 when the database is unreachable, and a load
    # balancer only accepts 200-499 as healthy codes. /live answers 200
    # whenever the API is up, so ECS never replaces a working API during a
    # database outage.
    template.has_resource_properties(
        "AWS::ElasticLoadBalancingV2::TargetGroup",
        {
            "HealthCheckPath": "/live",
            "Matcher": {"HttpCode": "200"},
            "Port": 8000,
        },
    )


def _ingress_rules(template: Template, group_description_prefix: str) -> list[dict]:
    """A security group's ingress rules, whether inline or separate resources."""
    ((group_id, group),) = [
        (group_id, group["Properties"])
        for group_id, group in template.find_resources("AWS::EC2::SecurityGroup").items()
        if group["Properties"]["GroupDescription"].startswith(group_description_prefix)
    ]
    separate = [
        rule["Properties"]
        for rule in template.find_resources("AWS::EC2::SecurityGroupIngress").values()
        if rule["Properties"]["GroupId"] == {"Fn::GetAtt": [group_id, "GroupId"]}
    ]
    return group.get("SecurityGroupIngress", []) + separate


def test_load_balancer_only_accepts_traffic_from_cloudfront(template):
    ingress = _ingress_rules(template, "Web API load balancer")
    assert ingress, "the load balancer must accept CloudFront's requests"
    for rule in ingress:
        assert "CidrIp" not in rule and "CidrIpv6" not in rule, rule
        assert "SourcePrefixListId" in rule, rule
        assert rule["FromPort"] == rule["ToPort"] == 80


def test_api_tasks_only_accept_traffic_from_the_load_balancer(template):
    ingress = _ingress_rules(template, "Web API tasks")
    assert ingress
    for rule in ingress:
        assert "CidrIp" not in rule and "CidrIpv6" not in rule, rule
        assert rule["SourceSecurityGroupId"]["Fn::GetAtt"][0].startswith(
            "LoadBalancerSecurityGroup"
        ), rule
        assert rule["FromPort"] == rule["ToPort"] == 8000


# --- The UI and CloudFront -------------------------------------------------


def test_ui_bucket_is_private_and_only_reachable_over_tls(template):
    template.has_resource_properties(
        "AWS::S3::Bucket",
        {
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "BlockPublicPolicy": True,
                "IgnorePublicAcls": True,
                "RestrictPublicBuckets": True,
            }
        },
    )
    template.has_resource_properties(
        "AWS::S3::BucketPolicy",
        {
            "PolicyDocument": {
                "Statement": Match.array_with(
                    [
                        Match.object_like(
                            {
                                "Effect": "Deny",
                                "Condition": {"Bool": {"aws:SecureTransport": "false"}},
                            }
                        )
                    ]
                )
            }
        },
    )


def _distribution(template: Template) -> dict:
    (distribution,) = template.find_resources("AWS::CloudFront::Distribution").values()
    return distribution["Properties"]["DistributionConfig"]


def test_cloudfront_reads_the_ui_bucket_through_origin_access_control(template):
    template.resource_count_is("AWS::CloudFront::OriginAccessControl", 1)
    s3_origins = [
        origin for origin in _distribution(template)["Origins"] if "S3OriginConfig" in origin
    ]
    (s3_origin,) = s3_origins
    assert "OriginAccessControlId" in s3_origin


def test_default_behavior_serves_the_single_page_app_over_https(template):
    default = _distribution(template)["DefaultCacheBehavior"]
    assert default["ViewerProtocolPolicy"] == "redirect-to-https"
    (association,) = default["FunctionAssociations"]
    assert association["EventType"] == "viewer-request"


def _api_behavior(template: Template) -> dict:
    (behavior,) = [
        behavior
        for behavior in _distribution(template)["CacheBehaviors"]
        if behavior["PathPattern"] == "/api/*"
    ]
    return behavior


# Managed policy ids, from the CloudFront documentation.
CACHING_DISABLED = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
ALL_VIEWER_EXCEPT_HOST_HEADER = "b689b0a8-53d0-40ab-baf2-68738e2966ac"


def test_api_behavior_is_never_cached_and_forwards_query_strings(template):
    behavior = _api_behavior(template)
    assert behavior["CachePolicyId"] == CACHING_DISABLED
    assert behavior["OriginRequestPolicyId"] == ALL_VIEWER_EXCEPT_HOST_HEADER
    assert behavior["ViewerProtocolPolicy"] == "redirect-to-https"


def test_api_behavior_passes_queries_posted_to_the_answers_endpoint(template):
    # CloudFront only offers GET/HEAD(/OPTIONS) or every method; the API
    # itself answers 405 to methods it has no route for.
    assert "POST" in _api_behavior(template)["AllowedMethods"]


def test_api_behavior_strips_the_api_prefix_before_the_load_balancer(template):
    (association,) = _api_behavior(template)["FunctionAssociations"]
    assert association["EventType"] == "viewer-request"
    functions = template.find_resources("AWS::CloudFront::Function")
    function_id = association["FunctionARN"]["Fn::GetAtt"][0]
    assert "/^\\/api" in functions[function_id]["Properties"]["FunctionCode"]


def test_cloudfront_talks_to_the_load_balancer_over_http(template):
    # There's no custom domain, so the load balancer has no certificate.
    (alb_origin,) = [
        origin
        for origin in _distribution(template)["Origins"]
        if "CustomOriginConfig" in origin
    ]
    assert alb_origin["CustomOriginConfig"]["OriginProtocolPolicy"] == "http-only"


def test_no_spa_fallback_hides_api_errors(template):
    # A distribution-wide 404 -> index.html rule would turn the API's
    # "Tender not found" into an HTML page. Routing is done by the function.
    assert "CustomErrorResponses" not in _distribution(template)


def test_outputs_the_web_url(template):
    outputs = template.find_outputs("WebUrl")
    assert outputs, "deploy should print the CloudFront URL"


# --- Images and context ----------------------------------------------------


def _staged_api_image(outdir: Path) -> Path:
    staged = [
        dockerfile.parent
        for dockerfile in Path(outdir).glob("asset.*/Dockerfile.api")
    ]
    (directory,) = staged
    return directory


def test_api_image_builds_from_dockerfile_api_with_the_api_code_in_its_context(synthesized):
    _, outdir = synthesized
    image_context = _staged_api_image(outdir)
    for needed in ("api/__main__.py", "persistence/config.py", "core/dates.py",
                   "downloader.py", "pyproject.toml", "uv.lock"):
        assert (image_context / needed).exists(), needed


def test_api_image_context_leaves_out_secrets_and_the_pipeline(synthesized):
    _, outdir = synthesized
    image_context = _staged_api_image(outdir)
    for left_out in (".env", "ui", "infra", "pipeline", "tests"):
        assert not (image_context / left_out).exists(), left_out
    # The answers endpoint needs the light indexing modules, never the chunker.
    for left_out in ("chunker.py", "extractor.py", "pipeline.py", "__main__.py"):
        assert not (image_context / "indexing" / left_out).exists(), left_out
    assert (image_context / "indexing" / "embedder.py").exists()
    assert (image_context / "retrieval" / "generator.py").exists()


@pytest.mark.parametrize("key", ["cloudflareAccountId", "bedrockModelId"])
def test_missing_answer_settings_are_reported(tmp_path, key):
    app = _app(tmp_path, **{key: ""})
    with pytest.raises(ValueError, match=key):
        _stack(app)


def test_missing_api_secret_name_is_reported(tmp_path):
    app = _app(tmp_path, apiDbUrlSecretName="")
    with pytest.raises(ValueError, match="apiDbUrlSecretName"):
        _stack(app)


def test_browsers_never_keep_a_page_whose_files_a_deploy_replaced(template):
    # index.html names the current hashed files. A browser must check for a new
    # one on every visit, and the files an already open page names must stay.
    uploads = [
        (resource["Properties"], resource.get("DependsOn", []), logical_id)
        for logical_id, resource in template.find_resources("Custom::CDKBucketDeployment").items()
    ]
    [(index, index_depends_on, _)] = [u for u in uploads if u[0].get("Include") == ["index.html"]]
    [(files, _, files_id)] = [u for u in uploads if u[0].get("Exclude") == ["index.html"]]
    assert len(uploads) == 2

    assert index["SystemMetadata"]["cache-control"] == "no-cache"
    assert files["SystemMetadata"]["cache-control"] == "public, max-age=31536000, immutable"
    assert index["Prune"] is False
    assert files["Prune"] is False
    # The new page goes live only once the files it names are there.
    assert files_id in index_depends_on
    assert index["DistributionPaths"] == ["/*"]
