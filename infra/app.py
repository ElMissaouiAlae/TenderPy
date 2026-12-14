"""CDK app: the daily pipeline and the dashboard. Run through the CDK CLI from infra/: see README.md."""

import os

from aws_cdk import App, Environment
from tenderpy_infra.pipeline_stack import PipelineStack
from tenderpy_infra.web_stack import WebStack

account = os.environ.get("CDK_DEFAULT_ACCOUNT")
region = os.environ.get("CDK_DEFAULT_REGION")
if not account or not region:
    raise SystemExit(
        "No AWS account or region: the CDK CLI sets these from your AWS profile. "
        "Run through `npx aws-cdk@2 ...` with credentials configured (see README.md)."
    )

app = App()
# Both stacks look up the default VPC, which needs a concrete account and
# region: the CDK CLI sets these from your AWS profile.
env = Environment(account=account, region=region)
PipelineStack(app, "TenderPyPipeline", env=env)
WebStack(app, "TenderPyWeb", env=env)
app.synth()
