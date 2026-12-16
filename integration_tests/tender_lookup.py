"""Test PostgresTenderLookup against a real Postgres database."""

from datetime import UTC, date, datetime, timedelta
from functools import partial

from sqlalchemy import delete, select, update

from core.dates import MOROCCO
from core.models import Tender
from indexing.models import Chunk, DceFile, DceFileStatus
from indexing.vector_store import PgVectorStore
from persistence import Database, Settings, TenderRecord, TenderRepository, TenderStatus
from persistence.tender_lookup import (
    Category,
    Location,
    PostgresTenderLookup,
    TenderFilter,
)

from .config import logger

ORGANIZATION_ACRONYM = "TENDER-LOOKUP-TEST-ORG"
EMBEDDING_MODEL = "integration-test-tender-lookup-model"


def _dce_file_with_one_chunk(dim: int) -> DceFile:
    return DceFile(
        path="CPS.pdf",
        file_type="pdf",
        status=DceFileStatus.CHUNKED,
        chunks=[
            Chunk(
                index=0,
                text="Le délai d'exécution est de 6 mois.",
                page_numbers=(1,),
                headings=("Article 1",),
                embedding_model=EMBEDDING_MODEL,
                embedding=[1.0] + [0.0] * (dim - 1),
            )
        ],
    )


def test_tender_lookup():
    """Test what list_tenders and get_tender return.

    Saves tenders in every relevant state, then checks that all of them are
    listed and can be fetched by id, and that has_dce_archive is true exactly
    for those that reached UPLOADED (including FAILED after upload). Then
    checks that searchable is true exactly for tenders with chunks, whatever
    their status, including a FAILED tender that kept its chunks.

    Raises on any failure instead of swallowing it - callers must not treat
    a caught exception here as a passing run.
    """
    logger.info("\n" + "=" * 60)
    logger.info("TEST: Tender Lookup (persists to Postgres)")
    logger.info("=" * 60)

    run_id = datetime.now(UTC).strftime("%Y%m%d%H%M%S%f")

    database = None
    try:
        settings = Settings.from_env()
        database = Database(settings)
        repository = TenderRepository(database)
        lookup = PostgresTenderLookup(database)

        # (suffix, status, last_status, has_dce_archive)
        cases = [
            ("DISCOVERED", TenderStatus.DISCOVERED, None, False),
            ("DOWNLOADING", TenderStatus.DOWNLOADING, None, False),
            ("FAILED-DOWNLOADING", TenderStatus.FAILED, TenderStatus.DOWNLOADING, False),
            ("UPLOADED", TenderStatus.UPLOADED, None, True),
            ("INDEXED", TenderStatus.INDEXED, None, True),
            ("FAILED-UPLOADED", TenderStatus.FAILED, TenderStatus.UPLOADED, True),
            ("FAILED-EMBEDDING", TenderStatus.FAILED, TenderStatus.EMBEDDING, True),
            # Rows from before last_status existed; the repository no longer
            # writes this state, so it is set directly below.
            ("FAILED-NO-LAST-STATUS", TenderStatus.FAILED, None, False),
        ]
        expected = {
            f"LOOKUP-{run_id}-{suffix}": has_archive for suffix, _, _, has_archive in cases
        }
        for suffix, status, last_status, _ in cases:
            reference_number = f"LOOKUP-{run_id}-{suffix}"
            repository.save(
                Tender(
                    tender_id=reference_number,
                    organization_acronym=ORGANIZATION_ACRONYM,
                    reference_number=reference_number,
                )
            )
            if status == TenderStatus.FAILED and last_status is None:
                with database.session() as session:
                    session.execute(
                        update(TenderRecord)
                        .where(
                            TenderRecord.tender_id == reference_number,
                            TenderRecord.organization_acronym == ORGANIZATION_ACRONYM,
                        )
                        .values(status=TenderStatus.FAILED.value, last_status=None)
                    )
            elif status != TenderStatus.DISCOVERED:
                repository.update_status(
                    reference_number, ORGANIZATION_ACRONYM, status, last_status=last_status
                )

        # The test tenders have no publication date, so they sort last; a limit
        # larger than the table reaches them whatever else the database holds.
        listed = {
            summary.reference_number: summary.has_dce_archive
            for summary in lookup.list_tenders(limit=1_000_000, offset=0)
            if (summary.reference_number or "").startswith(f"LOOKUP-{run_id}-")
        }
        logger.info(f"Listed (reference -> has_dce_archive): {listed}")
        if listed != expected:
            raise AssertionError(f"Expected {expected}, got {listed}")

        with database.session() as session:
            ids = dict(
                session.execute(
                    select(TenderRecord.reference_number, TenderRecord.id).where(
                        TenderRecord.organization_acronym == ORGANIZATION_ACRONYM,
                        TenderRecord.reference_number.startswith(f"LOOKUP-{run_id}-"),
                    )
                ).all()
            )
        fetched = {}
        for reference_number, id in ids.items():
            fetched_detail = lookup.get_tender(id)
            if fetched_detail is not None:
                fetched[reference_number] = fetched_detail.has_dce_archive
        logger.info(f"Fetched by id (reference -> has_dce_archive): {fetched}")
        if fetched != expected:
            raise AssertionError(f"Expected {expected} by id, got {fetched}")

        # Typed dates survive a save and a lookup, the deadline as the same instant.
        dated_reference = f"LOOKUP-{run_id}-DATED"
        publication_date = date(2026, 10, 3)
        deadline = datetime(2026, 11, 4, 10, 0, tzinfo=MOROCCO)
        repository.save(
            Tender(
                tender_id=dated_reference,
                organization_acronym=ORGANIZATION_ACRONYM,
                reference_number=dated_reference,
                publication_date=publication_date,
                deadline=deadline,
            )
        )
        repository.update_status(dated_reference, ORGANIZATION_ACRONYM, TenderStatus.UPLOADED)
        with database.session() as session:
            dated_id = session.scalars(
                select(TenderRecord.id).where(
                    TenderRecord.organization_acronym == ORGANIZATION_ACRONYM,
                    TenderRecord.reference_number == dated_reference,
                )
            ).one()
        dated = lookup.get_tender(dated_id)
        if dated is None or (dated.publication_date, dated.deadline) != (publication_date, deadline):
            raise AssertionError(f"Typed dates did not round-trip: {dated}")
        logger.info(f"Typed dates round-tripped: {dated.publication_date}, {dated.deadline.isoformat()}")

        detail = lookup.get_tender(ids[f"LOOKUP-{run_id}-DISCOVERED"])
        if detail is None or (detail.tender_id, detail.organization_acronym) != (
            f"LOOKUP-{run_id}-DISCOVERED",
            ORGANIZATION_ACRONYM,
        ):
            raise AssertionError(f"Unexpected detail for the DISCOVERED tender: {detail}")

        # searchable: chunks, not status, decide. The FAILED tender kept the
        # chunks of an earlier index; the UPLOADED one has a DCE file with none.
        store = PgVectorStore(database)
        with_chunks = [f"LOOKUP-{run_id}-INDEXED", f"LOOKUP-{run_id}-FAILED-EMBEDDING"]
        for reference_number in with_chunks:
            store.replace_tender_files(
                Tender(tender_id=reference_number, organization_acronym=ORGANIZATION_ACRONYM),
                [_dce_file_with_one_chunk(settings.embedding_dim)],
            )
        store.replace_tender_files(
            Tender(
                tender_id=f"LOOKUP-{run_id}-UPLOADED", organization_acronym=ORGANIZATION_ACRONYM
            ),
            [DceFile(path="plans.dwg", file_type="dwg", status=DceFileStatus.SKIPPED)],
        )
        searchable = {}
        for reference_number, id in ids.items():
            fetched_detail = lookup.get_tender(id)
            if fetched_detail is not None:
                searchable[reference_number] = fetched_detail.searchable
        expected_searchable = {reference: reference in with_chunks for reference in ids}
        logger.info(f"Searchable by id (reference -> searchable): {searchable}")
        if searchable != expected_searchable:
            raise AssertionError(f"Expected searchable {expected_searchable}, got {searchable}")

        logger.info("Tender lookup verified successfully")
    finally:
        if database is not None:
            with database.session() as session:
                session.execute(
                    delete(TenderRecord).where(
                        TenderRecord.organization_acronym == ORGANIZATION_ACRONYM
                    )
                )
            database.close()


# Far enough in the future that no real tender closes near it.
FILTER_NOW = datetime(2040, 3, 10, 12, 0, tzinfo=UTC)

# (suffix, stored category, publication date, deadline), saved in this order so
# ids follow neither publication dates nor deadlines.
FILTER_CASES = [
    ("NO-DATE", "Travaux", None, FILTER_NOW + timedelta(days=4)),
    ("SERVICES", "Services", date(2040, 3, 1), FILTER_NOW + timedelta(days=9)),
    ("TRAVAUX-LATE", "Travaux", date(2040, 3, 4), FILTER_NOW + timedelta(days=30)),
    ("TRAVAUX-UPPER", "TRAVAUX", date(2040, 3, 2), FILTER_NOW + timedelta(days=5)),
    ("TRAVAUX-SPACED", "  travaux ", date(2040, 3, 3), FILTER_NOW + timedelta(days=7)),
    ("FOURNITURES", "Fournitures", date(2040, 3, 5), FILTER_NOW + timedelta(days=2)),
    ("OTHER", "Travaux divers", date(2040, 3, 6), FILTER_NOW + timedelta(days=1)),
    ("NO-CATEGORY", None, date(2040, 3, 7), FILTER_NOW + timedelta(days=3)),
]


def _check_listing(
    lookup, prefix, description, tender_filter, expected, closing_soon_at=None
):
    """Check which of a test's tenders, named by suffix, a filter lists and in what order."""
    summaries = lookup.list_tenders(
        limit=1_000_000,
        offset=0,
        closing_soon_at=closing_soon_at,
        tender_filter=tender_filter,
    )
    listed = [
        (summary.reference_number or "").removeprefix(prefix)
        for summary in summaries
        if (summary.reference_number or "").startswith(prefix)
    ]
    logger.info(f"{description}: {listed}")
    if listed != expected:
        raise AssertionError(f"{description}: expected {expected}, got {listed}")


def test_tender_list_filters():
    """Test which tenders list_tenders returns for a filter, and in what order.

    Raises on any failure instead of swallowing it - callers must not treat
    a caught exception here as a passing run.
    """
    logger.info("\n" + "=" * 60)
    logger.info("TEST: Tender list filters (persists to Postgres)")
    logger.info("=" * 60)

    prefix = f"FILTER-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}-"

    database = None
    try:
        database = Database(Settings.from_env())
        repository = TenderRepository(database)
        lookup = PostgresTenderLookup(database)
        for suffix, category, publication_date, deadline in FILTER_CASES:
            repository.save(
                Tender(
                    tender_id=prefix + suffix,
                    organization_acronym=ORGANIZATION_ACRONYM,
                    reference_number=prefix + suffix,
                    category=category,
                    publication_date=publication_date,
                    deadline=deadline,
                )
            )

        check = partial(_check_listing, lookup, prefix)

        travaux = TenderFilter(categories=(Category.TRAVAUX,))
        check(
            "No filter returns every tender, newest first",
            TenderFilter(),
            [
                "NO-CATEGORY",
                "OTHER",
                "FOURNITURES",
                "TRAVAUX-LATE",
                "TRAVAUX-SPACED",
                "TRAVAUX-UPPER",
                "SERVICES",
                "NO-DATE",
            ],
        )
        check(
            "One category, ignoring case and surrounding spacing",
            travaux,
            ["TRAVAUX-LATE", "TRAVAUX-SPACED", "TRAVAUX-UPPER", "NO-DATE"],
        )
        check(
            "Several categories combine with OR",
            TenderFilter(categories=(Category.SERVICES, Category.FOURNITURES)),
            ["FOURNITURES", "SERVICES"],
        )
        check(
            "Category combines with closing soon, nearest deadline first",
            travaux,
            ["NO-DATE", "TRAVAUX-UPPER", "TRAVAUX-SPACED"],
            closing_soon_at=FILTER_NOW,
        )
        check(
            "A publication date range includes both days",
            TenderFilter(published_from=date(2040, 3, 2), published_to=date(2040, 3, 4)),
            ["TRAVAUX-LATE", "TRAVAUX-SPACED", "TRAVAUX-UPPER"],
        )
        check(
            "From alone has no end, and leaves out a tender without a publication date",
            TenderFilter(published_from=date(2040, 3, 6)),
            ["NO-CATEGORY", "OTHER"],
        )
        check(
            "To alone has no start, and leaves out a tender without a publication date",
            TenderFilter(published_to=date(2040, 3, 2)),
            ["TRAVAUX-UPPER", "SERVICES"],
        )
        check(
            "The range combines with category",
            TenderFilter(categories=(Category.TRAVAUX,), published_from=date(2040, 3, 3)),
            ["TRAVAUX-LATE", "TRAVAUX-SPACED"],
        )
        check(
            "The range combines with category and closing soon, nearest deadline first",
            TenderFilter(
                categories=(Category.TRAVAUX, Category.SERVICES),
                published_from=date(2040, 3, 1),
                published_to=date(2040, 3, 3),
            ),
            ["TRAVAUX-UPPER", "TRAVAUX-SPACED", "SERVICES"],
            closing_soon_at=FILTER_NOW,
        )

        logger.info("Tender list filters verified successfully")
    finally:
        if database is not None:
            with database.session() as session:
                session.execute(
                    delete(TenderRecord).where(
                        TenderRecord.organization_acronym == ORGANIZATION_ACRONYM
                    )
                )
            database.close()


# (suffix, stored location, category, publication date, deadline)
LOCATION_CASES = [
    ("FES-UPPER", "FES", "Travaux", date(2040, 3, 1), FILTER_NOW + timedelta(days=9)),
    ("FES-ACCENT", "Fès", "Services", date(2040, 3, 2), FILTER_NOW + timedelta(days=5)),
    ("FES-UPPER-ACCENT", " FÈS ", "Travaux", date(2040, 3, 3), FILTER_NOW + timedelta(days=30)),
    ("MEKNES", "MEKNES", "Travaux", date(2040, 3, 4), FILTER_NOW + timedelta(days=2)),
    ("LAAYOUNE", "laayoune", "Travaux", date(2040, 3, 5), FILTER_NOW + timedelta(days=3)),
    ("BENI-MELLAL", "BENI MELLAL", "Travaux", date(2040, 3, 6), FILTER_NOW + timedelta(days=4)),
    ("PROVINCE", "Province de Fès", "Travaux", date(2040, 3, 7), FILTER_NOW + timedelta(days=1)),
    ("NATIONWIDE", "MAROC", "Travaux", date(2040, 3, 8), FILTER_NOW + timedelta(days=1)),
    ("NO-LOCATION", None, "Travaux", date(2040, 3, 9), FILTER_NOW + timedelta(days=1)),
]


def test_tender_location_filter():
    """Test which tenders list_tenders returns for a location filter.

    Raises on any failure instead of swallowing it - callers must not treat
    a caught exception here as a passing run.
    """
    logger.info("\n" + "=" * 60)
    logger.info("TEST: Tender location filter (persists to Postgres)")
    logger.info("=" * 60)

    prefix = f"LOCATION-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}-"

    database = None
    try:
        database = Database(Settings.from_env())
        repository = TenderRepository(database)
        lookup = PostgresTenderLookup(database)
        for suffix, location, category, publication_date, deadline in LOCATION_CASES:
            repository.save(
                Tender(
                    tender_id=prefix + suffix,
                    organization_acronym=ORGANIZATION_ACRONYM,
                    reference_number=prefix + suffix,
                    location=location,
                    category=category,
                    publication_date=publication_date,
                    deadline=deadline,
                )
            )

        check = partial(_check_listing, lookup, prefix)

        check(
            "No location returns every tender, nationwide ones included",
            TenderFilter(),
            [
                "NO-LOCATION",
                "NATIONWIDE",
                "PROVINCE",
                "BENI-MELLAL",
                "LAAYOUNE",
                "MEKNES",
                "FES-UPPER-ACCENT",
                "FES-ACCENT",
                "FES-UPPER",
            ],
        )
        check(
            "Fès, ignoring case, accents and surrounding spacing",
            TenderFilter(locations=(Location.FES,)),
            ["FES-UPPER-ACCENT", "FES-ACCENT", "FES-UPPER"],
        )
        check("Meknès", TenderFilter(locations=(Location.MEKNES,)), ["MEKNES"])
        check(
            "Several cities combine with OR",
            TenderFilter(locations=(Location.MEKNES, Location.LAAYOUNE, Location.BENI_MELLAL)),
            ["BENI-MELLAL", "LAAYOUNE", "MEKNES"],
        )
        check(
            "Every city leaves out nationwide tenders and other places",
            TenderFilter(locations=tuple(Location)),
            [
                "BENI-MELLAL",
                "LAAYOUNE",
                "MEKNES",
                "FES-UPPER-ACCENT",
                "FES-ACCENT",
                "FES-UPPER",
            ],
        )
        fes_travaux = TenderFilter(categories=(Category.TRAVAUX,), locations=(Location.FES,))
        check("Location combines with category", fes_travaux, ["FES-UPPER-ACCENT", "FES-UPPER"])
        check(
            "Location combines with closing soon, nearest deadline first",
            TenderFilter(locations=(Location.FES,)),
            ["FES-ACCENT", "FES-UPPER"],
            closing_soon_at=FILTER_NOW,
        )
        check(
            "Location combines with category and closing soon",
            fes_travaux,
            ["FES-UPPER"],
            closing_soon_at=FILTER_NOW,
        )
        check(
            "Location combines with the publication date range",
            TenderFilter(
                locations=(Location.FES,),
                published_from=date(2040, 3, 2),
                published_to=date(2040, 3, 3),
            ),
            ["FES-UPPER-ACCENT", "FES-ACCENT"],
        )
        # Each filter leaves out a tender the other three would keep.
        check(
            "Location combines with category, the date range and closing soon",
            TenderFilter(
                categories=(Category.TRAVAUX,),
                locations=(Location.FES, Location.MEKNES),
                published_from=date(2040, 3, 2),
                published_to=date(2040, 3, 5),
            ),
            ["MEKNES"],
            closing_soon_at=FILTER_NOW,
        )

        logger.info("Tender location filter verified successfully")
    finally:
        if database is not None:
            with database.session() as session:
                session.execute(
                    delete(TenderRecord).where(
                        TenderRecord.organization_acronym == ORGANIZATION_ACRONYM
                    )
                )
            database.close()
