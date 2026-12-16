"""Tests for pipeline.run: a crawl run then indexing, with in-memory fakes."""

from datetime import UTC, date, datetime, timedelta

from core.exceptions import HttpRequestError
from core.models import Tender
from discovery.parser import SearchCriteria
from indexing.pipeline import IndexingSummary
from persistence.exceptions import RepositoryError
from persistence.models import (
    DOWNLOADABLE_LAST_STATUSES,
    MAX_ATTEMPTS,
    Attempts,
    TenderStatus,
)
from pipeline.run import run

# 23:30 UTC on 2 December is already 3 December in Morocco (UTC+1).
# Already 3 July in Morocco, which was on UTC+1 until 20 September 2026.
NOW = datetime(2026, 7, 2, 23, 30, tzinfo=UTC)


class TickingClock:
    """A clock that moves on a minute each time it is read, starting at NOW."""

    def __init__(self) -> None:
        self.now = NOW - timedelta(minutes=1)

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def tender(tender_id: str) -> Tender:
    return Tender(tender_id=tender_id, organization_acronym="ORG")


def key(tender_id: str) -> tuple[str, str]:
    return tender_id, "ORG"


class InMemoryTenderRepository:
    """Tender statuses in record order, like tender_records."""

    def __init__(
        self, stored: dict[str, TenderStatus] | None = None, clock=lambda: NOW
    ) -> None:
        self._clock = clock
        self.statuses: dict[tuple, TenderStatus] = {}
        self.last_statuses: dict[tuple, TenderStatus | None] = {}
        self.download_attempts: dict[tuple, int] = {}
        # Stored rows were last written by an earlier run unless a test says otherwise.
        self.updated_at: dict[tuple, datetime] = {}
        for tender_id, status in (stored or {}).items():
            self.statuses[key(tender_id)] = status
            self.last_statuses[key(tender_id)] = None
            self.updated_at[key(tender_id)] = NOW - timedelta(days=1)

    def save_many(self, tenders: list[Tender]) -> None:
        # An upsert: a tender found again keeps its status but is written now.
        for found in tenders:
            found_key = (found.tender_id, found.organization_acronym)
            self.statuses.setdefault(found_key, TenderStatus.DISCOVERED)
            self.last_statuses.setdefault(found_key, None)
            self.updated_at[found_key] = self._clock()

    def find_for_download(self, interrupted_before: datetime | None = None) -> list[Tender]:
        return [
            Tender(tender_id=tender_id, organization_acronym=org)
            for (tender_id, org), status in self.statuses.items()
            if self._needs_download((tender_id, org), interrupted_before)
        ]

    def _needs_download(self, tender_key: tuple, interrupted_before: datetime | None) -> bool:
        status = self.statuses[tender_key]
        failed = (
            status == TenderStatus.FAILED
            and self.last_statuses[tender_key] in DOWNLOADABLE_LAST_STATUSES
        )
        interrupted = (
            interrupted_before is not None
            and status == TenderStatus.DOWNLOADING
            and self.updated_at[tender_key] < interrupted_before
        )
        return status == TenderStatus.DISCOVERED or (
            (failed or interrupted)
            and self.download_attempts.get(tender_key, 0) < MAX_ATTEMPTS
        )

    def update_status(self, tender_id, organization_acronym, status, last_status=None):
        tender_key = (tender_id, organization_acronym)
        self.statuses[tender_key] = status
        self.last_statuses[tender_key] = last_status
        self.updated_at[tender_key] = self._clock()
        if status == TenderStatus.DOWNLOADING:
            self.download_attempts[tender_key] = self.download_attempts.get(tender_key, 0) + 1
        return Attempts(download=self.download_attempts.get(tender_key, 0), index=0)


class FakeDiscovery:
    """Finds the given tenders and saves them, like DiscoveryOrchestrator.discover."""

    def __init__(self, repository, found: list[Tender], error: Exception | None = None) -> None:
        self._repository = repository
        self._found = found
        self._error = error
        self.criteria: list[SearchCriteria] = []

    def __call__(self, criteria: SearchCriteria) -> list[Tender]:
        self.criteria.append(criteria)
        if self._error is not None:
            raise self._error
        self._repository.save_many(self._found)
        return self._found


class FakeDownloaders:
    """Downloader factory whose downloads fail for the given tender ids."""

    def __init__(self, failing: set[str] = frozenset(), error: Exception | None = None) -> None:
        self._failing = failing
        self._error = error or HttpRequestError("GET request failed: 500 Server Error")
        self.downloaded: list[str] = []

    def __call__(self, tender: Tender):
        return _FakeDownloader(lambda: self._download(tender.tender_id))

    def _download(self, tender_id: str) -> None:
        if tender_id in self._failing:
            raise self._error
        self.downloaded.append(tender_id)


class _FakeDownloader:
    def __init__(self, download) -> None:
        self.download = download


class FakeIndexing:
    """Indexing pipeline that reports a fixed summary, or crashes."""

    def __init__(
        self, summary: IndexingSummary | None = None, error: Exception | None = None
    ) -> None:
        self._summary = summary or IndexingSummary()
        self._error = error
        self.limits: list[int | None] = []
        self.budget_ends: list[datetime | None] = []

    def run(self, limit: int | None = None, budget_ends_at: datetime | None = None) -> IndexingSummary:
        self.limits.append(limit)
        self.budget_ends.append(budget_ends_at)
        if self._error is not None:
            raise self._error
        return self._summary


def run_pipeline(
    repository,
    discovery,
    downloaders=None,
    indexing=None,
    crawl_window_days=3,
    index_limit=None,
    clock=lambda: NOW,
    run_time_budget=timedelta(hours=6),
):
    return run(
        discover=discovery,
        downloader_factory=downloaders or FakeDownloaders(),
        indexing=indexing or FakeIndexing(),
        repository=repository,
        clock=clock,
        crawl_window_days=crawl_window_days,
        index_limit=index_limit,
        run_time_budget=run_time_budget,
    )


def test_a_failed_download_marks_that_tender_failed_and_the_run_still_exits_0():
    repository = InMemoryTenderRepository()
    discovery = FakeDiscovery(repository, [tender("T1"), tender("T2"), tender("T3")])

    summary = run_pipeline(repository, discovery, FakeDownloaders(failing={"T2"}))

    assert repository.statuses[key("T1")] == TenderStatus.UPLOADED
    assert repository.statuses[key("T2")] == TenderStatus.FAILED
    assert repository.last_statuses[key("T2")] == TenderStatus.DISCOVERED
    assert repository.statuses[key("T3")] == TenderStatus.UPLOADED
    assert summary.exit_code == 0


def test_a_crashed_crawl_run_still_runs_indexing_and_exits_non_zero():
    repository = InMemoryTenderRepository()
    discovery = FakeDiscovery(
        repository, [], error=HttpRequestError("POST request failed: search unavailable")
    )
    indexing = FakeIndexing(IndexingSummary(indexed=2, failed=0))

    summary = run_pipeline(repository, discovery, indexing=indexing)

    assert indexing.limits == [None]
    assert summary.indexed == 2
    assert summary.exit_code != 0


def test_the_summary_line_counts_both_stages_including_tenders_left_by_earlier_runs(caplog):
    # T0 was discovered by an earlier run and never downloaded; T9 is done.
    repository = InMemoryTenderRepository(
        {"T0": TenderStatus.DISCOVERED, "T9": TenderStatus.INDEXED}
    )
    discovery = FakeDiscovery(repository, [tender("T1"), tender("T2"), tender("T9")])
    downloaders = FakeDownloaders(failing={"T2"})
    indexing = FakeIndexing(
        IndexingSummary(indexed=4, failed=1, abandoned=1, not_reached_by_embedding_quota=2)
    )

    with caplog.at_level("INFO", logger="pipeline.run"):
        summary = run_pipeline(repository, discovery, downloaders, indexing)

    assert sorted(downloaders.downloaded) == ["T0", "T1"]
    assert repository.statuses[key("T9")] == TenderStatus.INDEXED
    assert caplog.records[-1].getMessage() == (
        "Pipeline run summary: discovered=3 downloaded=2 download_failures=1 "
        "abandoned_at_download=0 indexed=4 indexing_failures=1 abandoned_at_indexing=1 "
        "not_reached_by_time_budget=0 not_reached_by_embedding_quota=2"
    )
    assert summary.exit_code == 0


def test_the_crawl_run_searches_the_window_in_moroccan_dates_and_indexing_gets_the_limit():
    repository = InMemoryTenderRepository()
    discovery = FakeDiscovery(repository, [])
    indexing = FakeIndexing()

    run_pipeline(repository, discovery, indexing=indexing, crawl_window_days=3, index_limit=2)

    [criteria] = discovery.criteria
    assert criteria.publication_date_from == date(2026, 7, 1)
    assert criteria.publication_date_to == date(2026, 7, 3)
    assert indexing.limits == [2]


def test_a_database_error_during_downloads_crashes_the_crawl_run():
    class BrokenRepository(InMemoryTenderRepository):
        def update_status(self, *args, **kwargs):
            raise RepositoryError("Failed to update tender status: connection lost")

    repository = BrokenRepository()
    discovery = FakeDiscovery(repository, [tender("T1")])

    summary = run_pipeline(repository, discovery)

    assert summary.crawl_run_crashed
    assert summary.exit_code != 0


def test_crashed_indexing_exits_non_zero():
    repository = InMemoryTenderRepository()
    discovery = FakeDiscovery(repository, [tender("T1")])
    indexing = FakeIndexing(error=RepositoryError("Failed to find tenders to index"))

    summary = run_pipeline(repository, discovery, indexing=indexing)

    assert repository.statuses[key("T1")] == TenderStatus.UPLOADED
    assert summary.indexing_crashed
    assert summary.exit_code != 0


def test_a_tender_whose_download_keeps_failing_is_tried_3_times_across_3_runs_then_skipped():
    repository = InMemoryTenderRepository()
    discovery = FakeDiscovery(repository, [tender("T1")])
    downloaders = FakeDownloaders(failing={"T1"})

    summaries = [run_pipeline(repository, discovery, downloaders) for _ in range(4)]

    assert [s.download_failures for s in summaries] == [1, 1, 1, 0]
    assert [s.abandoned_at_download for s in summaries] == [0, 0, 1, 0]
    assert repository.statuses[key("T1")] == TenderStatus.FAILED
    assert repository.download_attempts[key("T1")] == 3
    assert all(s.exit_code == 0 for s in summaries)


def test_tenders_left_at_downloading_by_an_earlier_run_are_downloaded_and_use_an_attempt():
    clock = TickingClock()
    # EARLIER-FOUND-AGAIN is in this run's discovery results too.
    repository = InMemoryTenderRepository(
        {
            "EARLIER": TenderStatus.DOWNLOADING,
            "EARLIER-FOUND-AGAIN": TenderStatus.DOWNLOADING,
            "OTHER-RUN": TenderStatus.DOWNLOADING,
        },
        clock=clock,
    )
    repository.download_attempts[key("EARLIER")] = 1
    # Another run moved this one after this run started: it is not interrupted.
    repository.updated_at[key("OTHER-RUN")] = NOW + timedelta(days=1)
    discovery = FakeDiscovery(repository, [tender("EARLIER-FOUND-AGAIN")])
    downloaders = FakeDownloaders()

    summary = run_pipeline(repository, discovery, downloaders, clock=clock)

    assert sorted(downloaders.downloaded) == ["EARLIER", "EARLIER-FOUND-AGAIN"]
    assert repository.statuses[key("EARLIER")] == TenderStatus.UPLOADED
    assert repository.download_attempts[key("EARLIER")] == 2
    assert repository.statuses[key("OTHER-RUN")] == TenderStatus.DOWNLOADING
    assert summary.downloaded == 2


def test_indexing_stops_at_the_time_budget_counted_from_the_run_start(caplog):
    clock = TickingClock()
    repository = InMemoryTenderRepository(clock=clock)
    discovery = FakeDiscovery(repository, [])
    indexing = FakeIndexing(IndexingSummary(indexed=1, not_reached_by_time_budget=4))

    with caplog.at_level("INFO", logger="pipeline.run"):
        run_pipeline(
            repository,
            discovery,
            indexing=indexing,
            clock=clock,
            run_time_budget=timedelta(minutes=90),
        )

    # The run reads the clock first, when it starts.
    assert indexing.budget_ends == [datetime(2026, 7, 3, 1, 0, tzinfo=UTC)]
    assert " not_reached_by_time_budget=4 " in caplog.records[-1].getMessage()
