"""CDK app for the daily pipeline. Run through the CDK CLI from infra/: see README.md."""

import os

from aws_cdk import App, Environment
from tenderpy_infra.pipeline_stack import PipelineStack

account = os.environ.get("CDK_DEFAULT_ACCOUNT")
region = os.environ.get("CDK_DEFAULT_REGION")
if not account or not region:
    raise SystemExit(
        "No AWS account or region: the CDK CLI sets these from your AWS profile. "
        "Run through `npx aws-cdk@2 ...` with credentials configured (see README.md)."
    )

app = App()
PipelineStack(
    app,
    "TenderPyPipeline",
    # The default VPC is looked up, which needs a concrete account and region:
    # the CDK CLI sets these from your AWS profile.
    env=Environment(account=account, region=region),
)
app.synth()
