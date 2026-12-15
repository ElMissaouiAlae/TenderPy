"""Run the daily pipeline once against the configured database, S3 and source platform.

Run with: python -m pipeline
"""

from __future__ import annotations

import logging
import sys
from datetime import UTC, datetime, timedelta

from core.http import HttpClient
from core.models import Tender
from core.session import SearchSession
from discovery.orchestrator import DiscoveryOrchestrator
from discovery.parser import SearchCriteria
from downloader import TenderDownloader
from indexing.chunker import DoclingChunker
from indexing.embedder import CloudflareEmbedder
from indexing.pipeline import IndexingPipeline
from indexing.vector_store import PgVectorStore
from persistence import Database, Settings, TenderRepository
from persistence.file_storage import S3DocumentStorage
from pipeline.run import run

SEARCH_PAGE = "index.php?page=entreprise.EntrepriseAdvancedSearch"


def main() -> int:
    """Wire up the real collaborators, run the pipeline once and return its exit code."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

    settings = Settings.from_env()
    account_id, api_token = settings.require_cloudflare()

    def clock() -> datetime:
        return datetime.now(UTC)

    database = Database(settings)
    try:
        repository = TenderRepository(database)
        document_storage = S3DocumentStorage(settings)
        with HttpClient(
            base_url=settings.source_base_url,
            timeout=30,
            request_delay=settings.request_delay_seconds,
        ) as http_client:

            def discover(criteria: SearchCriteria) -> list[Tender]:
                session = SearchSession(http_client)
                session.initialize(f"{settings.source_base_url}/{SEARCH_PAGE}")
                return DiscoveryOrchestrator(session, repository).discover(criteria)

            def downloader_factory(tender: Tender) -> TenderDownloader:
                assert tender.tender_id and tender.organization_acronym  # see _download
                return TenderDownloader(
                    http_client, tender.tender_id, tender.organization_acronym, document_storage
                )

            indexing = IndexingPipeline(
                repository=repository,
                document_storage=document_storage,
                chunker=DoclingChunker(tokenizer_model=settings.embedding_model),
                embedder=CloudflareEmbedder(account_id, api_token, dimension=settings.embedding_dim),
                vector_store=PgVectorStore(database),
                clock=clock,
            )
            summary = run(
                discover=discover,
                downloader_factory=downloader_factory,
                indexing=indexing,
                repository=repository,
                clock=clock,
                crawl_window_days=settings.crawl_window_days,
                index_limit=settings.index_limit,
                run_time_budget=timedelta(minutes=settings.run_time_budget_minutes),
            )
    finally:
        database.close()
    return summary.exit_code


if __name__ == "__main__":
    sys.exit(main())
