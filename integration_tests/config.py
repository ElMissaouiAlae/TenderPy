"""Shared logging setup and configuration for the integration test scripts."""

import logging
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('integration_test.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# The source platform's base URL and the delay between requests come from
# Settings (SOURCE_BASE_URL, REQUEST_DELAY_SECONDS).

# Local directory where downloaded DCE archives are saved during integration tests
DOWNLOAD_DIR = Path("integration_test_downloads")
