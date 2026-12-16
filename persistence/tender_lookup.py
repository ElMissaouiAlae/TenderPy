"""Read-only lookup over every discovered tender record."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Protocol

from sqlalchemy import ColumnElement, exists, false, func, select

from persistence.database import Database
from persistence.exceptions import RepositoryError
from persistence.models import (
    ChunkRecord,
    DceFileRecord,
    TenderRecord,
    closing_soon,
    has_dce_archive,
)


def _select_with_dce_archive_flag():
    """Select tender records alongside whether each has a DCE archive.

    The rule yields NULL for a FAILED record without a last status (rows from
    before last_status existed); such a record has no DCE archive.
    """
    return select(
        TenderRecord,
        func.coalesce(has_dce_archive(), false()).label("has_dce_archive"),
    )


class Category(StrEnum):
    """The categories tenders can be filtered by, in their display spelling."""

    TRAVAUX = "Travaux"
    SERVICES = "Services"
    FOURNITURES = "Fournitures"


class Location(StrEnum):
    """The cities tenders can be filtered by, in their display spelling.

    The 12 region capitals, then six other large cities.
    """

    TANGER = "Tanger"
    OUJDA = "Oujda"
    FES = "Fès"
    RABAT = "Rabat"
    BENI_MELLAL = "Béni Mellal"
    CASABLANCA = "Casablanca"
    MARRAKECH = "Marrakech"
    ERRACHIDIA = "Errachidia"
    AGADIR = "Agadir"
    GUELMIM = "Guelmim"
    LAAYOUNE = "Laâyoune"
    DAKHLA = "Dakhla"
    MEKNES = "Meknès"
    KENITRA = "Kénitra"
    TETOUAN = "Tétouan"
    EL_JADIDA = "El Jadida"
    NADOR = "Nador"
    SAFI = "Safi"


# French accented letters and their plain forms, position by position. Both
# cases are listed because Postgres' upper() leaves accented letters alone
# under the C locale.
_ACCENTED = "ÀÂÄÇÉÈÊËÎÏÔÖÙÛÜàâäçéèêëîïôöùûü"
_PLAIN = "AAACEEEEIIOOUUUaaaceeeeiioouuu"


def _folded(text: ColumnElement[str] | str) -> ColumnElement[str]:
    """SQL for a text without case, surrounding spacing or accents.

    Uses translate() rather than the unaccent extension, which the database
    would have to enable.
    """
    return func.upper(func.translate(func.trim(text), _ACCENTED, _PLAIN))


@dataclass(frozen=True)
class TenderFilter:
    """Which tenders a list is narrowed to. An empty filter keeps every tender.

    Values inside one attribute combine with OR, the attributes with AND.

    Attributes:
        categories: Keep only tenders in any of these categories; empty
            keeps every category, and tenders without one.
        locations: Keep only tenders in any of these cities, which leaves
            out nationwide tenders; empty keeps every location, and tenders
            without one.
        published_from: Keep only tenders published on this day or later.
        published_to: Keep only tenders published on this day or earlier.
            Either bound leaves out tenders without a publication date.
    """

    categories: tuple[Category, ...] = ()
    locations: tuple[Location, ...] = ()
    published_from: date | None = None
    published_to: date | None = None

    def conditions(self) -> list[ColumnElement[bool]]:
        """SQL conditions selecting the tenders this filter keeps."""
        conditions: list[ColumnElement[bool]] = []
        if self.categories:
            # Stored as the source platform spells it, so compare without
            # case or surrounding spacing.
            stored = func.lower(func.trim(TenderRecord.category))
            conditions.append(stored.in_([category.lower() for category in self.categories]))
        if self.locations:
            # The whole stored location is compared, so "Province de Fès" is not Fès.
            stored = _folded(TenderRecord.location)
            conditions.append(stored.in_([_folded(city.value) for city in self.locations]))
        # A missing publication date compares as NULL, so either bound drops it.
        if self.published_from is not None:
            conditions.append(TenderRecord.publication_date >= self.published_from)
        if self.published_to is not None:
            conditions.append(TenderRecord.publication_date <= self.published_to)
        return conditions


EVERY_TENDER = TenderFilter()


@dataclass(frozen=True)
class TenderSummary:
    """The fields shown for a tender in a list.

    Attributes:
        id: Database primary key of the tender record.
        reference_number: Reference number of the tender.
        tender_object: Description/object of the tender.
        public_buyer: Name of the public buyer.
        deadline: When bid submissions close (timezone-aware).
        has_dce_archive: Whether the tender's DCE archive is in document storage.
    """

    id: int
    reference_number: str | None
    tender_object: str | None
    public_buyer: str | None
    deadline: datetime | None
    has_dce_archive: bool


@dataclass(frozen=True)
class TenderDetail:
    """The fields shown on a tender's own page.

    Attributes:
        id: Database primary key of the tender record.
        tender_id: Tender identifier on the source platform.
        organization_acronym: Acronym of the organization publishing the tender.
        reference_number: Reference number of the tender.
        tender_object: Description/object of the tender.
        public_buyer: Name of the public buyer.
        location: Location of the tender.
        category: Category of the tender.
        procurement_type: Type of procurement.
        publication_date: Calendar day the tender was published.
        deadline: When bid submissions close (timezone-aware).
        has_dce_archive: Whether the tender's DCE archive is in document storage.
        searchable: Whether the tender has at least one chunk, whatever its
            status, so queries about it can be answered.
    """

    id: int
    tender_id: str | None
    organization_acronym: str | None
    reference_number: str | None
    tender_object: str | None
    public_buyer: str | None
    location: str | None
    category: str | None
    procurement_type: str | None
    publication_date: date | None
    deadline: datetime | None
    has_dce_archive: bool
    searchable: bool


class TenderLookup(Protocol):
    """Read-only access to every discovered tender, whatever its status."""

    def list_tenders(
        self,
        limit: int,
        offset: int,
        closing_soon_at: datetime | None = None,
        tender_filter: TenderFilter = EVERY_TENDER,
    ) -> list[TenderSummary]:
        """Return a page of tenders.

        Args:
            limit: Maximum number of tenders to return.
            offset: Number of tenders to skip.
            closing_soon_at: When given, the current time: only open tenders
                closing within 14 days of it are returned.
            tender_filter: Narrows the list further; empty by default.

        Returns:
            Tender summaries, newest publication first, then by id; or, with
            closing_soon_at, nearest deadline first, then by id.
        """

    def get_tender(self, id: int) -> TenderDetail | None:
        """Return one tender by database id.

        Args:
            id: Database primary key of the tender record.

        Returns:
            The tender's detail, or None if it does not exist.
        """


class PostgresTenderLookup:
    """TenderLookup that queries tender records directly."""

    def __init__(self, database: Database) -> None:
        """Initialize the lookup with a database instance.

        Args:
            database: Database instance for connection management.
        """
        self._database = database

    def list_tenders(
        self,
        limit: int,
        offset: int,
        closing_soon_at: datetime | None = None,
        tender_filter: TenderFilter = EVERY_TENDER,
    ) -> list[TenderSummary]:
        """Return a page of tenders, in every status.

        Tenders without a publication date come last.

        Args:
            limit: Maximum number of tenders to return.
            offset: Number of tenders to skip.
            closing_soon_at: When given, the current time: only open tenders
                closing within 14 days of it are returned.
            tender_filter: Narrows the list further; empty by default.

        Returns:
            Tender summaries, newest publication first, then by id; or, with
            closing_soon_at, nearest deadline first, then by id.

        Raises:
            RepositoryError: if the query fails.
        """
        try:
            with self._database.session() as session:
                stmt = _select_with_dce_archive_flag().where(*tender_filter.conditions())
                if closing_soon_at is None:
                    stmt = stmt.order_by(
                        TenderRecord.publication_date.desc().nulls_last(), TenderRecord.id
                    )
                else:
                    stmt = stmt.where(closing_soon(closing_soon_at)).order_by(
                        TenderRecord.deadline, TenderRecord.id
                    )
                stmt = stmt.limit(limit).offset(offset)
                return [
                    TenderSummary(
                        id=row.TenderRecord.id,
                        reference_number=row.TenderRecord.reference_number,
                        tender_object=row.TenderRecord.tender_object,
                        public_buyer=row.TenderRecord.public_buyer,
                        deadline=row.TenderRecord.deadline,
                        has_dce_archive=row.has_dce_archive,
                    )
                    for row in session.execute(stmt)
                ]
        except Exception as exc:
            raise RepositoryError(f"Failed to list tenders: {exc}") from exc

    def get_tender(self, id: int) -> TenderDetail | None:
        """Return one tender by database id, in any status.

        Args:
            id: Database primary key of the tender record.

        Returns:
            The tender's detail, or None if it does not exist.

        Raises:
            RepositoryError: if the query fails.
        """
        try:
            with self._database.session() as session:
                has_chunks = (
                    exists()
                    .where(
                        DceFileRecord.tender_record_id == TenderRecord.id,
                        ChunkRecord.dce_file_id == DceFileRecord.id,
                    )
                    .label("searchable")
                )
                stmt = (
                    _select_with_dce_archive_flag()
                    .add_columns(has_chunks)
                    .where(TenderRecord.id == id)
                )
                row = session.execute(stmt).one_or_none()
                if row is None:
                    return None
                record = row.TenderRecord
                return TenderDetail(
                    id=record.id,
                    tender_id=record.tender_id,
                    organization_acronym=record.organization_acronym,
                    reference_number=record.reference_number,
                    tender_object=record.tender_object,
                    public_buyer=record.public_buyer,
                    location=record.location,
                    category=record.category,
                    procurement_type=record.procurement_type,
                    publication_date=record.publication_date,
                    deadline=record.deadline,
                    has_dce_archive=row.has_dce_archive,
                    searchable=row.searchable,
                )
        except Exception as exc:
            raise RepositoryError(f"Failed to get tender {id}: {exc}") from exc
