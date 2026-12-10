"""Test search with date range parameters, persisting directly to Postgres."""

from datetime import date, timedelta

from core.exceptions import HttpRequestError
from core.http import HttpClient
from core.session import SearchSession
from discovery.orchestrator import DiscoveryOrchestrator
from discovery.parser import SearchCriteria
from downloader import TenderDownloader
from persistence import Database, Settings, TenderRepository, TenderStatus
from persistence.file_storage import S3DocumentStorage

from .config import logger
from .helpers import log_http_error

BATCH_SIZE = 5


def test_date_range_search():
    """Test search with date range parameters (last 2 days), persisting directly to Postgres.

    Unlike the other test_* functions here, this one doesn't dump results to a
    JSON file - discover() persists to the 'tender_records' table as a side
    effect, and this then reads back from the database to confirm it landed.

    Raises on any failure (connection errors, write failures, missing
    persisted records) instead of swallowing them - callers must not treat
    a caught exception here as a passing run.
    """
    logger.info("\n" + "="*60)
    logger.info("TEST: Date Range Search (persists to Postgres)")
    logger.info("="*60)

    database = None
    try:
        settings = Settings.from_env()
        database = Database(settings)
        repository = TenderRepository(database)
        document_storage = S3DocumentStorage(settings)

        base_url = settings.source_base_url
        with HttpClient(
            base_url=base_url, timeout=30, request_delay=settings.request_delay_seconds
        ) as http_client:
            session = SearchSession(http_client)

            # Initialize session
            init_url = f"{base_url}/index.php?page=entreprise.EntrepriseAdvancedSearch"
            logger.info(f"Initializing session with: {init_url}")
            session.initialize(init_url)
            logger.info(f"Session initialized successfully. PRADO state: {session.state.prado_page_state[:50] if session.state.prado_page_state else 'None'}...")

            orchestrator = DiscoveryOrchestrator(session, repository)

            # Search with date range (last 2 days)
            end_date = date.today()  # noqa: DTZ011 - the portal filters by local date
            start_date = end_date - timedelta(days=2)

            criteria = SearchCriteria(
                publication_date_from=start_date,
                publication_date_to=end_date
            )
            logger.info(f"Searching with date range: {start_date} to {end_date}")

            tenders = orchestrator.discover(criteria)
            logger.info(f"Discovered {len(tenders)} tenders - persisted to 'tender_records' as a side effect of discover()")

            verified = 0
            downloaded = 0
            tender_index = 0
            while tender_index < len(tenders) and verified < BATCH_SIZE:
                tender = tenders[tender_index]
                tender_index += 1
                if not tender.tender_id or not tender.organization_acronym:
                    continue
                if repository.exists(tender.tender_id, tender.organization_acronym):
                    verified += 1
                else:
                    logger.warning(
                        f"Tender {tender.tender_id}/{tender.organization_acronym} "
                        "was not found in the database after discover()"
                    )
                    continue

                downloader = TenderDownloader(
                    http_client,
                    tender.tender_id,
                    tender.organization_acronym,
                    document_storage,
                )
                repository.update_status(
                    tender.tender_id, tender.organization_acronym, TenderStatus.DOWNLOADING
                )
                try:
                    downloader.download()
                    downloaded += 1
                    logger.info(f"Downloaded DCE for {tender.tender_id}/{tender.organization_acronym}")
                except HttpRequestError as exc:
                    log_http_error(
                        exc, f"download DCE for {tender.tender_id}/{tender.organization_acronym}"
                    )
                    repository.update_status(
                        tender.tender_id,
                        tender.organization_acronym,
                        TenderStatus.FAILED,
                        last_status=TenderStatus.DOWNLOADING,
                    )
                    continue
                # download() also saves the archive to S3, so the DCE is uploaded here.
                repository.update_status(
                    tender.tender_id, tender.organization_acronym, TenderStatus.UPLOADED
                )
            expected_verified = min(BATCH_SIZE, len(tenders))
            logger.info(
                f"Verified {verified}/{expected_verified} tenders in the test batch"
            )
            logger.info(
                f"Downloaded {downloaded}/{expected_verified} DCE archives to S3"
            )
            if verified != expected_verified:
                raise AssertionError(
                    f"Persistence verification failed: {verified}/{expected_verified} "
                    "records found in the test batch"
                )

            for i, tender in enumerate(tenders[:5], 1):
                logger.info(f"Tender {i}:")
                logger.info(f"  ID: {tender.tender_id}")
                logger.info(f"  Organization: {tender.organization_acronym}")
                logger.info(f"  Object: {tender.tender_object}")
                logger.info(f"  Buyer: {tender.public_buyer}")
                logger.info(f"  Publication Date: {tender.publication_date}")

            if len(tenders) > 5:
                logger.info(f"... and {len(tenders) - 5} more tenders")

            return tenders
    except Exception as exc:
        log_http_error(exc, "date_range_search")
        raise
    finally:
        if database is not None:
            database.close()
