"""Repository implementation for tender persistence operations."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from core.models import Tender
from persistence.database import Database
from persistence.exceptions import RecordNotFoundError, RepositoryError
from persistence.mapper import to_domain, to_record
from persistence.models import (
    INTERRUPTED_INDEXING_STATUSES,
    MAX_ATTEMPTS,
    Attempts,
    TenderRecord,
    TenderStatus,
    failed_after_upload,
    failed_before_upload,
    interrupted,
)

# Starting a stage counts one attempt at it.
_ATTEMPT_COLUMNS = {
    TenderStatus.DOWNLOADING: TenderRecord.download_attempts,
    TenderStatus.CHUNKING: TenderRecord.index_attempts,
}


class TenderRepository:
    """Repository for managing tender persistence operations.

    This class implements the Repository Pattern, hiding all database
    implementation details from the rest of the application. It accepts
    and returns domain Tender objects only.

    Attributes:
        database: Database instance for connection management.
    """

    def __init__(self, database: Database) -> None:
        """Initialize the repository with a database instance.

        Args:
            database: Database instance for connection management.
        """
        self._database = database

    def save(self, tender: Tender) -> None:
        """Save a single tender to the database.

        Performs an upsert operation: if the tender already exists
        (identified by tender_id and organization_acronym), it updates
        the tender_object, public_buyer, publication_date, and updated_at.
        Otherwise, it inserts a new record.

        Args:
            tender: Domain Tender object to persist.

        Raises:
            RepositoryError: if the save operation fails.
        """
        tender.validate()
        try:
            with self._database.session() as session:
                record = to_record(tender)

                stmt = (
                    insert(TenderRecord)
                    .values(
                        tender_id=record.tender_id,
                        organization_acronym=record.organization_acronym,
                        procurement_type=record.procurement_type,
                        category=record.category,
                        publication_date=record.publication_date,
                        reference_number=record.reference_number,
                        tender_object=record.tender_object,
                        public_buyer=record.public_buyer,
                        location=record.location,
                        deadline=record.deadline,
                        status=record.status,
                    )
                    .on_conflict_do_update(
                        index_elements=["tender_id", "organization_acronym"],
                        set_={
                            "tender_object": record.tender_object,
                            "public_buyer": record.public_buyer,
                            "publication_date": record.publication_date,
                            "updated_at": func.now(),
                        },
                    )
                )

                session.execute(stmt)
        except Exception as exc:
            raise RepositoryError(f"Failed to save tender: {exc}") from exc

    def save_many(self, tenders: list[Tender]) -> None:
        """Save multiple tenders to the database in a single transaction.

        Uses PostgreSQL INSERT ... ON CONFLICT for efficient bulk upserts.
        If a tender already exists (identified by tender_id and organization_acronym),
        it updates the tender_object, public_buyer, publication_date, and updated_at.

        Args:
            tenders: List of domain Tender objects to persist.

        Raises:
            RepositoryError: if the bulk save operation fails.
        """
        if not tenders:
            return

        for tender in tenders:
            tender.validate()

        try:
            with self._database.session() as session:
                # ON CONFLICT DO UPDATE can't hit the same key twice in one statement.
                # Dedupe by (tender_id, organization_acronym); last occurrence wins.
                deduped: dict[tuple[str, str], Tender] = {}
                for tender in tenders:
                    deduped[(tender.tender_id, tender.organization_acronym)] = tender

                records = [to_record(tender) for tender in deduped.values()]

                insert_stmt = insert(TenderRecord).values(
                    [
                        {
                            "tender_id": record.tender_id,
                            "organization_acronym": record.organization_acronym,
                            "procurement_type": record.procurement_type,
                            "category": record.category,
                            "publication_date": record.publication_date,
                            "reference_number": record.reference_number,
                            "tender_object": record.tender_object,
                            "public_buyer": record.public_buyer,
                            "location": record.location,
                            "deadline": record.deadline,
                            "status": record.status,
                        }
                        for record in records
                    ]
                )

                stmt = insert_stmt.on_conflict_do_update(
                    index_elements=["tender_id", "organization_acronym"],
                    set_={
                        "tender_object": insert_stmt.excluded.tender_object,
                        "public_buyer": insert_stmt.excluded.public_buyer,
                        "publication_date": insert_stmt.excluded.publication_date,
                        "updated_at": func.now(),
                    },
                )

                session.execute(stmt)
        except Exception as exc:
            raise RepositoryError(f"Failed to save tenders: {exc}") from exc

    def update_status(
        self,
        tender_id: str,
        organization_acronym: str,
        status: TenderStatus,
        last_status: TenderStatus | None = None,
    ) -> Attempts:
        """Update a tender's status after its initial insert.

        On a failure transition (`status=TenderStatus.FAILED`), pass the
        last status the tender successfully reached as `last_status`. On any
        successful transition, omit `last_status` (or pass None) to clear it
        back to null.

        Moving to DOWNLOADING adds 1 to the tender's download attempts, and
        moving to CHUNKING adds 1 to its index attempts.

        Args:
            tender_id: Tender identifier.
            organization_acronym: Organization acronym.
            status: New status to set.
            last_status: Last successfully reached status, recorded only on
                a failure transition. Defaults to None, clearing the column.

        Returns:
            The tender's attempt counts after the update.

        Raises:
            ValueError: if `last_status` is given for a non-FAILED status.
            RecordNotFoundError: if no tender matches the given identity.
            RepositoryError: if the update operation fails.
        """
        if status == TenderStatus.FAILED and (
            last_status is None or last_status == TenderStatus.FAILED
        ):
            raise ValueError("FAILED status requires a non-FAILED last_status")
        if last_status is not None and status != TenderStatus.FAILED:
            raise ValueError(
                f"last_status is only meaningful when status=FAILED, got status={status!r}"
            )
        values = {
            "status": status.value,
            "last_status": last_status.value if last_status is not None else None,
            "updated_at": func.now(),
        }
        attempt_column = _ATTEMPT_COLUMNS.get(status)
        if attempt_column is not None:
            values[attempt_column.key] = attempt_column + 1
        try:
            with self._database.session() as session:
                stmt = (
                    update(TenderRecord)
                    .where(
                        TenderRecord.tender_id == tender_id,
                        TenderRecord.organization_acronym == organization_acronym,
                    )
                    .values(values)
                    .returning(TenderRecord.download_attempts, TenderRecord.index_attempts)
                )
                row = session.execute(stmt).first()
                if row is None:
                    raise RecordNotFoundError(
                        f"No tender found for tender_id={tender_id!r}, "
                        f"organization_acronym={organization_acronym!r}"
                    )
                return Attempts(download=row.download_attempts, index=row.index_attempts)
        except RecordNotFoundError:
            raise
        except Exception as exc:
            raise RepositoryError(f"Failed to update tender status: {exc}") from exc

    def find_for_download(self, interrupted_before: datetime | None = None) -> list[Tender]:
        """Return every tender that still needs its DCE archive, oldest record first.

        That is every DISCOVERED tender, whichever run discovered it, and
        every tender with fewer than MAX_ATTEMPTS download attempts that
        FAILED before upload or was left at DOWNLOADING by a killed run.

        Args:
            interrupted_before: When this run's downloads started. A tender
                at DOWNLOADING last written before then was interrupted;
                None selects no interrupted tenders.

        Returns:
            Matching domain Tender objects, ordered by record id.

        Raises:
            RepositoryError: if the query fails.
        """
        try:
            with self._database.session() as session:
                stmt = (
                    select(TenderRecord)
                    .where(
                        or_(
                            TenderRecord.status == TenderStatus.DISCOVERED.value,
                            and_(
                                or_(
                                    failed_before_upload(),
                                    interrupted({TenderStatus.DOWNLOADING}, interrupted_before),
                                ),
                                TenderRecord.download_attempts < MAX_ATTEMPTS,
                            ),
                        )
                    )
                    .order_by(TenderRecord.id)
                )
                return [to_domain(record) for record in session.scalars(stmt)]
        except Exception as exc:
            raise RepositoryError(f"Failed to find tenders to download: {exc}") from exc

    def find_for_indexing(
        self, limit: int | None = None, interrupted_before: datetime | None = None
    ) -> list[Tender]:
        """Return the tenders ready to index, oldest record first.

        A tender is ready when it is UPLOADED, FAILED with a last_status of
        UPLOADED or later (its DCE archive is in S3, so indexing can be
        retried), or left at CHUNKING, CHUNKED or EMBEDDING by a killed run.
        Tenders with MAX_ATTEMPTS or more index attempts are abandoned and
        never selected.

        Args:
            limit: Maximum number of tenders to return; None returns them all.
            interrupted_before: When this indexing run started. A tender in
                progress last written before then was interrupted; None
                selects no interrupted tenders.

        Returns:
            Matching domain Tender objects, ordered by record id.

        Raises:
            RepositoryError: if the query fails.
        """
        try:
            with self._database.session() as session:
                stmt = (
                    select(TenderRecord)
                    .where(
                        or_(
                            TenderRecord.status == TenderStatus.UPLOADED.value,
                            failed_after_upload(),
                            interrupted(INTERRUPTED_INDEXING_STATUSES, interrupted_before),
                        ),
                        TenderRecord.index_attempts < MAX_ATTEMPTS,
                    )
                    .order_by(TenderRecord.id)
                    .limit(limit)
                )
                return [to_domain(record) for record in session.scalars(stmt)]
        except Exception as exc:
            raise RepositoryError(f"Failed to find tenders to index: {exc}") from exc

    def exists(self, tender_id: str, organization_acronym: str) -> bool:
        """Check if a tender exists in the database.

        Args:
            tender_id: Tender identifier.
            organization_acronym: Organization acronym.

        Returns:
            True if the tender exists, False otherwise.

        Raises:
            RepositoryError: if the query fails.
        """
        try:
            with self._database.session() as session:
                stmt = select(TenderRecord).where(
                    TenderRecord.tender_id == tender_id,
                    TenderRecord.organization_acronym == organization_acronym,
                )
                result = session.execute(stmt).first()
                return result is not None
        except Exception as exc:
            raise RepositoryError(f"Failed to check tender existence: {exc}") from exc
