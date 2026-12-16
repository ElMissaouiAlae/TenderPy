"""Entry point for running the integration test scripts against the real website.

Run with: python -m integration_tests.main
"""

import sys

from persistence import Settings

from .closing_soon import test_closing_soon
from .config import logger
from .coverage_and_new_this_week import test_coverage_and_new_this_week
from .database_probe import test_database_probe
from .date_range_search import test_date_range_search
from .status_transitions import test_status_transitions
from .tender_lookup import (
    test_tender_list_filters,
    test_tender_location_filter,
    test_tender_lookup,
)
from .tender_selection import test_tender_selection
from .top_and_response_window import test_top_and_response_window
from .vector_store_replace import test_vector_store_replace
from .vector_store_roundtrip import test_vector_store_roundtrip
from .vector_store_scoped_search import test_vector_store_scoped_search


def main():
    """Run integration tests for the crawler."""
    logger.info("Starting integration tests for crawler")

    try:
        logger.info(f"Base URL: {Settings.from_env().source_base_url}")
        test_date_range_search()   
        test_status_transitions()
        test_tender_selection()
        test_tender_lookup()
        test_tender_list_filters()
        test_tender_location_filter()
        test_closing_soon()
        test_coverage_and_new_this_week()
        test_top_and_response_window()
        test_database_probe()
        test_vector_store_roundtrip()
        test_vector_store_replace()
        test_vector_store_scoped_search()
    except Exception:  # noqa: BLE001 - any failure ends the run with exit code 1
        logger.error("Integration test failed - see above for details")
        sys.exit(1)

    logger.info("\n" + "="*60)
    logger.info("Integration tests completed successfully")
    logger.info("Check integration_test.log for detailed logs")
    logger.info("="*60)


if __name__ == "__main__":
    main()
