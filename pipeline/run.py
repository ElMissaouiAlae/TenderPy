"""Run the daily pipeline once: a crawl run, then indexing."""

from __future__ import annotations

import enum
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from core.dates import MOROCCO
from core.exceptions import HttpRequestError
from core.models import Tender
from discovery.parser import SearchCriteria
from indexing.pipeline import IndexingSummary
from persistence.models import Attempts, TenderStatus

logger = logging.getLogger(__name__)


class Downloader(Protocol):
    """Fetches one tender's DCE archive into document storage."""

    def download(self) -> None: ...


class CrawlTenderRepository(Protocol):
    """The tender repository operations the crawl run needs."""

    def find_for_download(self, interrupted_before: datetime | None = None) -> list[Tender]: ...

    def update_status(
        self,
        tender_id: str,
        organization_acronym: str,
        status: TenderStatus,
        last_status: TenderStatus | None = None,
    ) -> Attempts: ...


class Indexing(Protocol):
    """The indexing pipeline, as the run uses it."""

    def run(
        self, limit: int | None = None, budget_ends_at: datetime | None = None
    ) -> IndexingSummary: ...


@dataclass
class PipelineSummary:
    """What one pipeline run did, and whether either stage crashed."""

    discovered: int = 0
    downloaded: int = 0
    download_failures: int = 0
    abandoned_at_download: int = 0
    indexed: int = 0
    indexing_failures: int = 0
    abandoned_at_indexing: int = 0
    not_reached_by_time_budget: int = 0
    not_reached_by_embedding_quota: int = 0
    crawl_run_crashed: bool = False
    indexing_crashed: bool = False

    def counts(self) -> str:
        """The run's counts as ``name=value`` pairs, for the summary line."""
        return (
            f"discovered={self.discovered} downloaded={self.downloaded} "
            f"download_failures={self.download_failures} "
            f"abandoned_at_download={self.abandoned_at_download} "
            f"indexed={self.indexed} indexing_failures={self.indexing_failures} "
            f"abandoned_at_indexing={self.abandoned_at_indexing} "
            f"not_reached_by_time_budget={self.not_reached_by_time_budget} "
            f"not_reached_by_embedding_quota={self.not_reached_by_embedding_quota}"
        )

    @property
    def exit_code(self) -> int:
        """0 when both stages completed, even if some tenders failed; 1 otherwise."""
        return 1 if self.crawl_run_crashed or self.indexing_crashed else 0


def run(
    *,
    discover: Callable[[SearchCriteria], list[Tender]],
    downloader_factory: Callable[[Tender], Downloader],
    indexing: Indexing,
    repository: CrawlTenderRepository,
    clock: Callable[[], datetime],
    crawl_window_days: int,
    index_limit: int | None,
    run_time_budget: timedelta,
) -> PipelineSummary:
    """Run a crawl run, then indexing, and log one summary line.

    The crawl run discovers tenders published over the last
    `crawl_window_days` Moroccan local dates, then downloads the DCE archive
    of every tender that needs one, not only this run's: DISCOVERED tenders
    and tenders with fewer than MAX_ATTEMPTS download attempts that failed
    before upload or that a killed run left at DOWNLOADING. A download that fails at the source platform marks
    that tender FAILED (last status DISCOVERED) and the run moves on; at its
    MAX_ATTEMPTS-th failure the tender is abandoned. Indexing then runs even
    if the crawl run crashed, and starts no new tender once `run_time_budget`
    has passed since the run started. The crawl run is not budgeted.

    Args:
        discover: Searches the source platform and saves what it finds.
        downloader_factory: Builds the downloader for one tender.
        indexing: The indexing pipeline.
        repository: Source of tenders to download and sink for statuses.
        clock: Returns the current time (timezone-aware).
        crawl_window_days: How many publication dates to search, ending today.
        index_limit: Maximum number of tenders to index; None for no limit.
        run_time_budget: How long after the run starts indexing may start
            new tenders.

    Returns:
        The run's counts and whether either stage crashed.
    """
    budget_ends_at = clock() + run_time_budget
    summary = PipelineSummary()
    try:
        _crawl_run(summary, discover, downloader_factory, repository, clock, crawl_window_days)
    except Exception:
        # Indexing still runs on whatever is already ready.
        logger.exception("Crawl run crashed")
        summary.crawl_run_crashed = True
    try:
        indexing_summary = indexing.run(limit=index_limit, budget_ends_at=budget_ends_at)
        summary.indexed = indexing_summary.indexed
        summary.indexing_failures = indexing_summary.failed
        summary.abandoned_at_indexing = indexing_summary.abandoned
        summary.not_reached_by_time_budget = indexing_summary.not_reached_by_time_budget
        summary.not_reached_by_embedding_quota = (
            indexing_summary.not_reached_by_embedding_quota
        )
    except Exception:
        logger.exception("Indexing crashed")
        summary.indexing_crashed = True
    logger.info("Pipeline run summary: %s", summary.counts())
    return summary


def _crawl_run(
    summary: PipelineSummary,
    discover: Callable[[SearchCriteria], list[Tender]],
    downloader_factory: Callable[[Tender], Downloader],
    repository: CrawlTenderRepository,
    clock: Callable[[], datetime],
    crawl_window_days: int,
) -> None:
    """Discover tenders over the window, then download every tender that needs it."""
    today = clock().astimezone(MOROCCO).date()
    criteria = SearchCriteria(
        publication_date_from=today - timedelta(days=crawl_window_days - 1),
        publication_date_to=today,
    )
    summary.discovered = len(discover(criteria))
    # Downloads start now, after discovery: discovery rewrites the tenders it
    # finds again, interrupted ones included, so an earlier cutoff would miss them.
    downloads_started = clock()
    for tender in repository.find_for_download(interrupted_before=downloads_started):
        outcome = _download(tender, downloader_factory, repository)
        if outcome == _DownloadOutcome.UPLOADED:
            summary.downloaded += 1
            continue
        summary.download_failures += 1
        if outcome == _DownloadOutcome.ABANDONED:
            summary.abandoned_at_download += 1


class _DownloadOutcome(enum.Enum):
    """How downloading one tender's DCE archive ended."""

    UPLOADED = "uploaded"
    FAILED = "failed"
    ABANDONED = "abandoned"


def _download(
    tender: Tender,
    downloader_factory: Callable[[Tender], Downloader],
    repository: CrawlTenderRepository,
) -> _DownloadOutcome:
    """Take one tender from DOWNLOADING to UPLOADED.

    A request to the source platform that fails marks the tender FAILED with
    last status DISCOVERED. Any other error (database, S3) is raised and
    crashes the crawl run. A failure that uses up the tender's last
    download attempt abandons it.

    Returns:
        UPLOADED, FAILED, or ABANDONED for a failure on the last attempt.
    """
    # Tenders read back from the repository always carry their identity.
    assert tender.tender_id and tender.organization_acronym
    key = (tender.tender_id, tender.organization_acronym)
    repository.update_status(*key, TenderStatus.DOWNLOADING)
    try:
        downloader_factory(tender).download()
    except HttpRequestError:
        logger.exception("Download failed for tender %s/%s", *key)
        attempts = repository.update_status(
            *key, TenderStatus.FAILED, last_status=TenderStatus.DISCOVERED
        )
        if attempts.download_exhausted:
            logger.warning("Tender %s/%s abandoned after %d download attempts", *key, attempts.download)
            return _DownloadOutcome.ABANDONED
        return _DownloadOutcome.FAILED
    repository.update_status(*key, TenderStatus.UPLOADED)
    return _DownloadOutcome.UPLOADED
