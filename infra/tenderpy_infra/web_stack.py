"""The stack that serves the dashboard: the API on ECS Fargate, the UI from S3,
both behind one CloudFront distribution.

    browser ── CloudFront ──┬── /*      ──► S3 bucket (the built UI)
                            └── /api/*  ──► load balancer ──► Fargate (python -m api)

The UI calls the API under /api (ui/src/api/client.ts). A CloudFront Function
strips that prefix, so UI and API share one origin and need no CORS.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import jsii
from aws_cdk import (
    BundlingOptions,
    CfnOutput,
    DockerImage,
    Duration,
    ILocalBundling,
    RemovalPolicy,
    Stack,
)
from aws_cdk import aws_cloudfront as cloudfront
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_elasticloadbalancingv2 as elbv2
from aws_cdk import aws_iam as iam
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_deployment as s3_deployment
from aws_cdk import aws_secretsmanager as secretsmanager
from constructs import Construct

REPO_ROOT = Path(__file__).resolve().parents[2]
UI_DIR = REPO_ROOT / "ui"
API_DOCKERFILE = "Dockerfile.api"
FUNCTIONS_DIR = Path(__file__).resolve().parent / "functions"

# AWS-managed prefix list of the addresses CloudFront uses to reach origins.
CLOUDFRONT_ORIGIN_FACING = "com.amazonaws.global.cloudfront.origin-facing"

API_PORT = 8000

# Prefixes of Bedrock's cross-region inference profile ids, e.g.
# "us.anthropic.claude-haiku-4-5-20251001-v1:0"; a model id has none ("anthropic.claude-...").
INFERENCE_PROFILE_PREFIXES = ("us.", "us-gov.", "eu.", "apac.", "ca.", "jp.", "au.", "global.")

# Created by hand once (see infra/README.md); the token never appears in code.
CLOUDFLARE_API_TOKEN_SECRET_NAME = "tenderpy/cloudflare-api-token"


class WebStack(Stack):
    """The dashboard: API service, load balancer, UI bucket and CloudFront.

    Reads its deployment values from CDK context (see infra/README.md):
    apiDbUrlSecretName, s3BucketName, s3Region, cloudflareAccountId and
    bedrockModelId.
    """

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        api_db_url_secret_name = self._require_context("apiDbUrlSecretName")
        bucket_name = self._require_context("s3BucketName")
        bucket_region = self._require_context("s3Region")
        cloudflare_account_id = self._require_context("cloudflareAccountId")
        bedrock_model_id = self._require_context("bedrockModelId")

        vpc = ec2.Vpc.from_lookup(self, "DefaultVpc", is_default=True)
        load_balancer = self._api(
            vpc,
            api_db_url_secret_name,
            bucket_name,
            bucket_region,
            cloudflare_account_id,
            bedrock_model_id,
        )
        distribution = self._distribution(load_balancer)

        CfnOutput(
            self,
            "WebUrl",
            value=f"https://{distribution.distribution_domain_name}",
            description="The dashboard. The API is under /api, e.g. /api/health",
        )

    def _api(
        self,
        vpc: ec2.IVpc,
        api_db_url_secret_name: str,
        bucket_name: str,
        bucket_region: str,
        cloudflare_account_id: str,
        bedrock_model_id: str,
    ) -> elbv2.ApplicationLoadBalancer:
        """The API as one Fargate task behind a load balancer only CloudFront reaches."""
        image = ecr_assets.DockerImageAsset(
            self,
            "ApiImage",
            directory=str(REPO_ROOT),
            file=API_DOCKERFILE,
            # CDK copies the build context itself, applying the root
            # .dockerignore (the pipeline's) first. These patterns come after
            # it and win, so the copy holds exactly what Dockerfile.api uses.
            exclude=_ignore_patterns(REPO_ROOT / f"{API_DOCKERFILE}.dockerignore"),
            platform=ecr_assets.Platform.LINUX_AMD64,
        )

        task_definition = ecs.FargateTaskDefinition(
            self,
            "ApiTask",
            cpu=256,
            memory_limit_mib=512,
            runtime_platform=ecs.RuntimePlatform(
                cpu_architecture=ecs.CpuArchitecture.X86_64,
                operating_system_family=ecs.OperatingSystemFamily.LINUX,
            ),
        )
        log_group = logs.LogGroup(self, "ApiLogs", retention=logs.RetentionDays.ONE_MONTH)
        task_definition.add_container(
            "api",
            image=ecs.ContainerImage.from_docker_image_asset(image),
            command=["--host", "0.0.0.0", "--port", str(API_PORT)],
            port_mappings=[ecs.PortMapping(container_port=API_PORT)],
            # Its own secret, holding a read-only database user: not the
            # pipeline's, which can write.
            secrets={
                "DB_URL": ecs.Secret.from_secrets_manager(
                    secretsmanager.Secret.from_secret_name_v2(
                        self, "ApiDbUrlSecret", api_db_url_secret_name
                    )
                ),
                "CLOUDFLARE_API_TOKEN": ecs.Secret.from_secrets_manager(
                    secretsmanager.Secret.from_secret_name_v2(
                        self, "CloudflareApiTokenSecret", CLOUDFLARE_API_TOKEN_SECRET_NAME
                    )
                ),
            },
            environment={
                "S3_BUCKET_NAME": bucket_name,
                "S3_REGION": bucket_region,
                # Queries are embedded by Cloudflare Workers AI (ADR 0003).
                "CLOUDFLARE_ACCOUNT_ID": cloudflare_account_id,
                # Answers are generated by Bedrock in the stack's own region,
                # with the task role's credentials: no API key.
                "BEDROCK_MODEL_ID": bedrock_model_id,
                "AWS_BEDROCK_REGION": self.region,
            },
            logging=ecs.LogDrivers.aws_logs(stream_prefix="api", log_group=log_group),
        )

        # The API only downloads DCE archives; S3 access comes from the task role.
        s3.Bucket.from_bucket_name(self, "ArchiveBucket", bucket_name).grant_read(
            task_definition.task_role
        )

        task_definition.add_to_task_role_policy(
            iam.PolicyStatement(
                actions=["bedrock:InvokeModel"],
                resources=self._bedrock_resources(bedrock_model_id),
            )
        )

        cluster = ecs.Cluster(self, "Cluster", vpc=vpc)
        service_security_group = ec2.SecurityGroup(
            self,
            "ApiServiceSecurityGroup",
            vpc=vpc,
            description="Web API tasks: requests from the load balancer only",
            allow_all_outbound=True,
        )
        service = ecs.FargateService(
            self,
            "ApiService",
            cluster=cluster,
            task_definition=task_definition,
            desired_count=1,
            # Start the new task before stopping the old one: no downtime.
            min_healthy_percent=100,
            max_healthy_percent=200,
            circuit_breaker=ecs.DeploymentCircuitBreaker(rollback=True),
            # Public subnets with a public IP, like the pipeline: the default
            # VPC has no NAT, and the task must reach the database, S3 and ECR.
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC),
            assign_public_ip=True,
            security_groups=[service_security_group],
        )

        cloudfront_addresses = ec2.PrefixList.from_lookup(
            self, "CloudFrontOriginFacing", prefix_list_name=CLOUDFRONT_ORIGIN_FACING
        )
        load_balancer_security_group = ec2.SecurityGroup(
            self,
            "LoadBalancerSecurityGroup",
            vpc=vpc,
            description="Web API load balancer: requests from CloudFront only",
            allow_all_outbound=False,
        )
        load_balancer_security_group.add_ingress_rule(
            ec2.Peer.prefix_list(cloudfront_addresses.prefix_list_id),
            ec2.Port.tcp(80),
            "CloudFront origin-facing addresses",
        )
        load_balancer = elbv2.ApplicationLoadBalancer(
            self,
            "LoadBalancer",
            vpc=vpc,
            internet_facing=True,
            security_group=load_balancer_security_group,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC),
        )
        listener = load_balancer.add_listener("Http", port=80, open=False)
        listener.add_targets(
            "Api",
            port=API_PORT,
            protocol=elbv2.ApplicationProtocol.HTTP,
            targets=[service],
            deregistration_delay=Duration.seconds(30),
            health_check=elbv2.HealthCheck(
                # /live, not /health: /health answers 503 while the database
                # is unreachable, which a load balancer can't accept as
                # healthy (only 200-499), and replacing a working API
                # wouldn't help. /health still reports the outage.
                path="/live",
                healthy_http_codes="200",
                interval=Duration.seconds(30),
            ),
        )

        CfnOutput(self, "ApiClusterName", value=cluster.cluster_name)
        CfnOutput(self, "ApiServiceName", value=service.service_name)
        CfnOutput(self, "ApiLogGroupName", value=log_group.log_group_name)
        return load_balancer

    def _distribution(
        self, load_balancer: elbv2.ApplicationLoadBalancer
    ) -> cloudfront.Distribution:
        """CloudFront in front of the UI bucket (default) and the API (/api/*)."""
        ui_bucket = s3.Bucket(
            self,
            "UiBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            encryption=s3.BucketEncryption.S3_MANAGED,
            # Only the built UI lives here, and every deploy uploads it again.
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )

        distribution = cloudfront.Distribution(
            self,
            "Distribution",
            comment="TenderPy dashboard",
            default_root_object="index.html",
            price_class=cloudfront.PriceClass.PRICE_CLASS_100,
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(ui_bucket),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                cache_policy=cloudfront.CachePolicy.CACHING_OPTIMIZED,
                function_associations=[
                    self._viewer_request_function("SinglePageApp", "single_page_app.js")
                ],
            ),
            additional_behaviors={
                "/api/*": cloudfront.BehaviorOptions(
                    origin=origins.LoadBalancerV2Origin(
                        load_balancer,
                        # No custom domain, so no certificate on the load balancer.
                        protocol_policy=cloudfront.OriginProtocolPolicy.HTTP_ONLY,
                    ),
                    viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                    # Every method: queries are POSTed to the answers endpoint.
                    allowed_methods=cloudfront.AllowedMethods.ALLOW_ALL,
                    cache_policy=cloudfront.CachePolicy.CACHING_DISABLED,
                    origin_request_policy=cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
                    function_associations=[
                        self._viewer_request_function("StripApiPrefix", "strip_api_prefix.js")
                    ],
                ),
            },
        )

        self._upload_ui(ui_bucket, distribution)
        return distribution

    def _upload_ui(self, ui_bucket: s3.Bucket, distribution: cloudfront.Distribution) -> None:
        """Upload the built UI: its hashed files first, then the page naming them.

        Without a Cache-Control header, browsers may reuse an index.html from
        before a deploy. It names files that deploy replaced, so the visitor
        gets a blank page until they reload. Hence index.html is checked on
        every visit, and earlier files are kept for pages already open.
        """
        ui = _built_ui()
        files = s3_deployment.BucketDeployment(
            self,
            "UiDeployment",
            sources=[ui],
            destination_bucket=ui_bucket,
            exclude=["index.html"],
            # Vite puts a content hash in their names, so they never change.
            cache_control=[
                s3_deployment.CacheControl.from_string("public, max-age=31536000, immutable")
            ],
            prune=False,
            memory_limit=512,
        )
        index = s3_deployment.BucketDeployment(
            self,
            "UiIndexDeployment",
            sources=[ui],
            destination_bucket=ui_bucket,
            exclude=["*"],
            include=["index.html"],
            # "no-cache" allows keeping it, but only after checking it is current.
            cache_control=[s3_deployment.CacheControl.from_string("no-cache")],
            prune=False,
            distribution=distribution,
            distribution_paths=["/*"],
            memory_limit=512,
        )
        index.node.add_dependency(files)

    def _viewer_request_function(
        self, construct_id: str, file_name: str
    ) -> cloudfront.FunctionAssociation:
        function = cloudfront.Function(
            self,
            construct_id,
            code=cloudfront.FunctionCode.from_file(file_path=str(FUNCTIONS_DIR / file_name)),
            runtime=cloudfront.FunctionRuntime.JS_2_0,
        )
        return cloudfront.FunctionAssociation(
            function=function, event_type=cloudfront.FunctionEventType.VIEWER_REQUEST
        )

    def _bedrock_resources(self, model_id: str) -> list[str]:
        """What the API may invoke: the configured model, or inference profile and its model.

        An inference profile routes each call to the model in one of several
        regions, so the model itself is allowed in any region. Nothing else
        (no other model or profile) can be invoked.
        """
        if not model_id.startswith(INFERENCE_PROFILE_PREFIXES):
            return [
                f"arn:{self.partition}:bedrock:{self.region}::foundation-model/{model_id}"
            ]
        foundation_model_id = model_id.split(".", 1)[1]
        return [
            f"arn:{self.partition}:bedrock:{self.region}:{self.account}"
            f":inference-profile/{model_id}",
            f"arn:{self.partition}:bedrock:*::foundation-model/{foundation_model_id}",
        ]

    def _require_context(self, key: str) -> str:
        value = self.node.try_get_context(key)
        if not value:
            raise ValueError(
                f"CDK context value '{key}' is required: set it in infra/cdk.json "
                f"or pass -c {key}=... (see infra/README.md)"
            )
        return str(value)


def _ignore_patterns(ignore_file: Path) -> list[str]:
    """The patterns of a .dockerignore-style file, without comments or blanks."""
    lines = (line.strip() for line in ignore_file.read_text().splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def _built_ui() -> s3_deployment.ISource:
    """The UI, built with `npm ci && npm run build` when the stack is deployed.

    Built on this machine if npm is installed, otherwise in a Node container.
    CDK only builds it for the stacks being deployed, so deploying the
    pipeline stack alone never builds the UI.
    """
    return s3_deployment.Source.asset(
        str(UI_DIR),
        exclude=["node_modules", "dist", "*.tsbuildinfo"],
        bundling=BundlingOptions(
            image=DockerImage.from_registry("node:22-bookworm-slim"),
            # Build in a copy so the container never writes into ui/ (its
            # node_modules would get Linux binaries).
            command=[
                "bash",
                "-c",
                (
                    "mkdir /tmp/ui"
                    " && tar -C /asset-input --exclude=node_modules --exclude=dist -cf - ."
                    " | tar -C /tmp/ui -xf -"
                    " && cd /tmp/ui && npm ci --no-audit --no-fund && npm run build"
                    " && cp -r dist/. /asset-output/"
                ),
            ],
            user="root",
            local=_LocalUiBuild(),
        ),
    )


@jsii.implements(ILocalBundling)
class _LocalUiBuild:
    """Build the UI with the local npm, when there is one."""

    def try_bundle(self, output_dir: str, *args, **kwargs) -> bool:
        npm = shutil.which("npm")
        if npm is None:
            return False
        subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=UI_DIR, check=True)
        subprocess.run([npm, "run", "build"], cwd=UI_DIR, check=True)
        shutil.copytree(UI_DIR / "dist", output_dir, dirs_exist_ok=True)
        return True
