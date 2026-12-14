"""The CloudFront Functions in front of the web stack, run under Node.

CloudFront runs them on every viewer request, so a wrong rewrite breaks either
the API (`/api/*`) or the UI's client-side routes. Each test loads the real
function file and calls its `handler` the way CloudFront does.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

FUNCTIONS_DIR = Path(__file__).resolve().parents[1] / "tenderpy_infra" / "functions"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def _rewrite(function_file: str, uri: str) -> str:
    """Run the function on a request for `uri` and return the URI it forwards."""
    source = (FUNCTIONS_DIR / function_file).read_text()
    harness = (
        f"{source}\n"
        f"const event = {{request: {{uri: {json.dumps(uri)}, method: 'GET', headers: {{}}}}}};\n"
        "process.stdout.write(handler(event).uri);\n"
    )
    result = subprocess.run(
        ["node", "-e", harness], capture_output=True, text=True, check=True
    )
    return result.stdout


@pytest.mark.parametrize(
    ("viewer_uri", "api_uri"),
    [
        ("/api/health", "/health"),
        ("/api/tenders", "/tenders"),
        ("/api/tenders/11361/dce-archive", "/tenders/11361/dce-archive"),
        ("/api/insights/top", "/insights/top"),
        ("/api", "/"),
        ("/api/", "/"),
    ],
)
def test_api_requests_reach_the_api_without_the_api_prefix(viewer_uri, api_uri):
    assert _rewrite("strip_api_prefix.js", viewer_uri) == api_uri


def test_only_a_leading_api_segment_is_stripped():
    # /api is the routing prefix; a later "api" in the path is the API's own.
    assert _rewrite("strip_api_prefix.js", "/api/tenders/api") == "/tenders/api"


@pytest.mark.parametrize(
    "client_route",
    ["/", "/tenders", "/tenders/11361", "/insights"],
)
def test_client_side_routes_serve_the_single_page_app(client_route):
    assert _rewrite("single_page_app.js", client_route) == "/index.html"


@pytest.mark.parametrize(
    "static_file",
    ["/index.html", "/assets/index-3f9a1c.js", "/assets/index-77b2.css", "/favicon.svg"],
)
def test_static_files_are_served_as_they_are(static_file):
    assert _rewrite("single_page_app.js", static_file) == static_file
