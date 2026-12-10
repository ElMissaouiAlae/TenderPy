"""Test TenderRepository's download and indexing selection against a real Postgres database."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, update

from core.models import Tender
from persistence import Database, Settings, TenderRecord, TenderRepository, TenderStatus
from persistence.models import MAX_ATTEMPTS

from .config import logger

ORGANIZATION_ACRONYM = "TENDER-SELECTION-TEST-ORG"

# The stage each failing transition belongs to: (started, last status on failure).
_DOWNLOAD = (TenderStatus.DOWNLOADING, TenderStatus.DISCOVERED)
_INDEXING = (TenderStatus.CHUNKING, TenderStatus.UPLOADED)


def test_tender_selection():
    """Test which tenders find_for_download and find_for_indexing pick.

    Tenders reach their state through update_status, so a failed attempt
    really is a move to DOWNLOADING or CHUNKING followed by FAILED. The
    returned attempt counts are checked along the way. Covers tenders that
    failed before upload below and at the cap, the legacy last status
    DOWNLOADING, and tenders that failed after upload below and at the cap, and after CHUNKED.
    Also covers interrupted tenders (left at DOWNLOADING, CHUNKING, CHUNKED or
    EMBEDDING) last written before and after the run start, and with and
    without a limit.

    Raises on any failure instead of swallowing it - callers must not treat
    a caught exception here as a passing run.
    """
    logger.info("\n" + "=" * 60)
    logger.info("TEST: Tender Selection (persists to Postgres)")
    logger.info("=" * 60)

    run_id = datetime.now(UTC).strftime("%Y%m%d%H%M%S%f")
    prefix = f"SELECT-{run_id}-"

    database = None
    try:
        database = Database(Settings.from_env())
        repository = TenderRepository(database)

        def fail(tender_id: str, stage: tuple[TenderStatus, TenderStatus], times: int) -> None:
            started, last_status = stage
            for attempt in range(1, times + 1):
                attempts = repository.update_status(tender_id, ORGANIZATION_ACRONYM, started)
                counted = attempts.download if stage is _DOWNLOAD else attempts.index
                if counted != attempt:
                    raise AssertionError(
                        f"{tender_id}: expected {attempt} attempt(s) after {started.value}, "
                        f"got {attempts}"
                    )
                repository.update_status(
                    tender_id, ORGANIZATION_ACRONYM, TenderStatus.FAILED, last_status=last_status
                )

        def save(suffix: str) -> str:
            tender_id = prefix + suffix
            repository.save(Tender(tender_id=tender_id, organization_acronym=ORGANIZATION_ACRONYM))
            return tender_id

        # In record order.
        save("DISCOVERED")
        fail(save("DOWNLOAD-BELOW-CAP"), _DOWNLOAD, MAX_ATTEMPTS - 1)
        fail(save("DOWNLOAD-AT-CAP"), _DOWNLOAD, MAX_ATTEMPTS)
        legacy = save("LEGACY-DOWNLOADING")
        repository.update_status(
            legacy, ORGANIZATION_ACRONYM, TenderStatus.FAILED, last_status=TenderStatus.DOWNLOADING
        )
        uploaded = save("UPLOADED")
        repository.update_status(uploaded, ORGANIZATION_ACRONYM, TenderStatus.UPLOADED)
        for suffix, times in (
            ("INDEXING-BELOW-CAP", MAX_ATTEMPTS - 1),
            ("INDEXING-AT-CAP", MAX_ATTEMPTS),
        ):
            tender_id = save(suffix)
            repository.update_status(tender_id, ORGANIZATION_ACRONYM, TenderStatus.UPLOADED)
            fail(tender_id, _INDEXING, times)
        # A failure later in indexing is retried from the DCE archive too.
        chunked = save("INDEXING-CHUNKED")
        repository.update_status(chunked, ORGANIZATION_ACRONYM, TenderStatus.UPLOADED)
        repository.update_status(chunked, ORGANIZATION_ACRONYM, TenderStatus.CHUNKING)
        repository.update_status(
            chunked, ORGANIZATION_ACRONYM, TenderStatus.FAILED, last_status=TenderStatus.CHUNKED
        )

        # A run that started an hour ago; rows are backdated or postdated around it.
        run_start = datetime.now(UTC) - timedelta(hours=1)

        def set_updated_at(tender_id: str, at: datetime) -> None:
            with database.session() as session:
                session.execute(
                    update(TenderRecord)
                    .where(
                        TenderRecord.tender_id == tender_id,
                        TenderRecord.organization_acronym == ORGANIZATION_ACRONYM,
                    )
                    .values(updated_at=at)
                )

        def interrupt(suffix: str, path: list[TenderStatus]) -> None:
            """Save two tenders that went along `path`: one before, one after the run start."""
            for when, at in (("OLD", run_start - timedelta(hours=1)), ("NEW", run_start + timedelta(minutes=30))):
                tender_id = save(f"INT-{suffix}-{when}")
                for status in path:
                    repository.update_status(tender_id, ORGANIZATION_ACRONYM, status)
                set_updated_at(tender_id, at)

        indexing_path = [TenderStatus.UPLOADED, TenderStatus.CHUNKING]
        interrupt("DOWNLOADING", [TenderStatus.DOWNLOADING])
        interrupt("CHUNKING", indexing_path)
        interrupt("CHUNKED", [*indexing_path, TenderStatus.CHUNKED])
        interrupt("EMBEDDING", [*indexing_path, TenderStatus.CHUNKED, TenderStatus.EMBEDDING])
        # An interrupted tender that has used up its index attempts is not retried.
        at_cap = save("INT-CHUNKING-AT-CAP")
        repository.update_status(at_cap, ORGANIZATION_ACRONYM, TenderStatus.UPLOADED)
        fail(at_cap, _INDEXING, MAX_ATTEMPTS - 1)
        repository.update_status(at_cap, ORGANIZATION_ACRONYM, TenderStatus.CHUNKING)
        set_updated_at(at_cap, run_start - timedelta(hours=1))

        def ours(tenders: list[Tender]) -> list[str]:
            return [
                tender.tender_id.removeprefix(prefix)
                for tender in tenders
                if tender.organization_acronym == ORGANIZATION_ACRONYM
                and tender.tender_id.startswith(prefix)
            ]

        checks = [
            (
                "download",
                ours(repository.find_for_download(interrupted_before=run_start)),
                [
                    "DISCOVERED",
                    "DOWNLOAD-BELOW-CAP",
                    "LEGACY-DOWNLOADING",
                    "INT-DOWNLOADING-OLD",
                ],
            ),
            (
                # Without a limit, every ready tender is selected.
                "indexing",
                ours(repository.find_for_indexing(interrupted_before=run_start)),
                [
                    "UPLOADED",
                    "INDEXING-BELOW-CAP",
                    "INDEXING-CHUNKED",
                    "INT-CHUNKING-OLD",
                    "INT-CHUNKED-OLD",
                    "INT-EMBEDDING-OLD",
                ],
            ),
            (
                # Without a run start, no tender counts as interrupted.
                "download without a run start",
                ours(repository.find_for_download()),
                ["DISCOVERED", "DOWNLOAD-BELOW-CAP", "LEGACY-DOWNLOADING"],
            ),
        ]
        for stage, selected, expected in checks:
            logger.info(f"Selected for {stage}: {selected}")
            if selected != expected:
                raise AssertionError(f"Expected {expected} for {stage}, got {selected}")

        # Other tenders in the table may come first, so a limit is checked
        # with a filter on ours: they are a prefix of the unlimited selection.
        everything = repository.find_for_indexing(interrupted_before=run_start)
        first_of_ours = next(
            index for index, tender in enumerate(everything)
            if tender.organization_acronym == ORGANIZATION_ACRONYM
            and (tender.tender_id or "").startswith(prefix)
        )
        limited = ours(repository.find_for_indexing(first_of_ours + 2, interrupted_before=run_start))
        logger.info(f"Selected for indexing with a limit: {limited}")
        if limited != ["UPLOADED", "INDEXING-BELOW-CAP"]:
            raise AssertionError(f"Expected the first 2 with a limit, got {limited}")

        logger.info("Tender selection verified successfully")
    finally:
        if database is not None:
            with database.session() as session:
                session.execute(
                    delete(TenderRecord).where(
                        TenderRecord.organization_acronym == ORGANIZATION_ACRONYM
                    )
                )
            database.close()
