"""The GitHub deploy role, checked on its synthesized CloudFormation template."""

import pytest

pytest.importorskip("aws_cdk", reason="needs the infra dependency group")

from aws_cdk import App, Environment
from aws_cdk.assertions import Match, Template
from tenderpy_infra.github_deploy_stack import GithubDeployStack


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> Template:
    app = App(outdir=str(tmp_path_factory.mktemp("cdk.out")))
    stack = GithubDeployStack(
        app,
        "TenderPyGithubDeploy",
        env=Environment(account="123456789012", region="eu-west-3"),
    )
    return Template.from_stack(stack)


def test_only_this_repos_master_branch_can_assume_the_role(template):
    template.resource_count_is("AWS::IAM::Role", 1)
    template.has_resource_properties(
        "AWS::IAM::Role",
        {
            "AssumeRolePolicyDocument": {
                "Statement": [
                    {
                        "Action": "sts:AssumeRoleWithWebIdentity",
                        "Effect": "Allow",
                        "Principal": {"Federated": Match.any_value()},
                        "Condition": {
                            "StringEquals": {
                                "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                                "token.actions.githubusercontent.com:sub": (
                                    "repo:ElMissaouiAlae@178392031/TenderPy@1323981054"
                                    ":ref:refs/heads/master"
                                ),
                            }
                        },
                    }
                ]
            }
        },
    )


def test_the_role_can_only_assume_the_cdk_bootstrap_roles(template):
    [policy] = template.find_resources("AWS::IAM::Policy").values()
    [statement] = policy["Properties"]["PolicyDocument"]["Statement"]

    assert statement["Action"] == "sts:AssumeRole"
    assert len(statement["Resource"]) == 4
    assert all(":role/cdk-hnb659fds-" in str(arn) for arn in statement["Resource"])
