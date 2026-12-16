"""The stack that lets GitHub Actions deploy the other two, without stored AWS keys.

.github/workflows/deploy.yml swaps a short-lived GitHub OIDC token for this
role. Deployed by hand, once: the workflow never deploys this stack.
"""

from __future__ import annotations

from aws_cdk import CfnOutput, Stack
from aws_cdk import aws_iam as iam
from constructs import Construct

GITHUB_OIDC_HOST = "token.actions.githubusercontent.com"

# Only workflow runs on this repo's master branch. The numbers are GitHub's ids
# for the owner and the repo: this repo's tokens carry them
# (`gh api repos/ElMissaouiAlae/TenderPy/actions/oidc/customization/sub`), so a
# subject without them never matches.
MASTER_SUBJECT = (
    "repo:ElMissaouiAlae@178392031/TenderPy@1323981054:ref:refs/heads/master"
)

# The roles `cdk bootstrap` creates, with its default qualifier.
BOOTSTRAP_ROLES = ("deploy", "file-publishing", "image-publishing", "lookup")


class GithubDeployStack(Stack):
    """GitHub's OIDC provider and the role the deploy workflow assumes."""

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        provider = iam.OidcProviderNative(
            self,
            "GithubOidc",
            url=f"https://{GITHUB_OIDC_HOST}",
            client_ids=["sts.amazonaws.com"],
        )
        role = iam.Role(
            self,
            "DeployRole",
            description="Assumed by the GitHub Actions deploy workflow on master",
            assumed_by=iam.WebIdentityPrincipal(
                provider.oidc_provider_arn,
                {
                    "StringEquals": {
                        f"{GITHUB_OIDC_HOST}:aud": "sts.amazonaws.com",
                        f"{GITHUB_OIDC_HOST}:sub": MASTER_SUBJECT,
                    }
                },
            ),
        )
        # No permissions of its own: `cdk deploy` does everything through the
        # bootstrap roles.
        role.add_to_policy(
            iam.PolicyStatement(
                actions=["sts:AssumeRole"],
                resources=[
                    f"arn:{self.partition}:iam::{self.account}:role/"
                    f"cdk-hnb659fds-{name}-role-{self.account}-{self.region}"
                    for name in BOOTSTRAP_ROLES
                ],
            )
        )

        CfnOutput(
            self,
            "DeployRoleArn",
            value=role.role_arn,
            description="The AWS_DEPLOY_ROLE_ARN secret of the GitHub repo",
        )
