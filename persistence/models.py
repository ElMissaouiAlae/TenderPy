"""SQLAlchemy ORM models for the persistence layer."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum
from typing import ClassVar

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    and_,
    false,
    func,
    or_,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Base class for all ORM models."""


class TenderStatus(str, Enum):
    """Enumeration of possible tender processing statuses.

    Stored as VARCHAR in database for flexibility, validated at application level.
    """

    DISCOVERED = "DISCOVERED"
    DOWNLOADING = "DOWNLOADING"
    UPLOADED = "UPLOADED"
    CHUNKING = "CHUNKING"
    CHUNKED = "CHUNKED"
    EMBEDDING = "EMBEDDING"
    INDEXED = "INDEXED"
    FAILED = "FAILED"


# A FAILED tender whose last_status is UPLOADED or later still has its DCE
# archive in S3, so indexing can pick it up again (from the download).
INDEXABLE_LAST_STATUSES = frozenset(
    {
        TenderStatus.UPLOADED,
        TenderStatus.CHUNKING,
        TenderStatus.CHUNKED,
        TenderStatus.EMBEDDING,
        TenderStatus.INDEXED,
    }
)


# A FAILED tender whose last_status is DISCOVERED never got its DCE archive,
# so the crawl run can fetch it again. DOWNLOADING appears as a last_status
# only on rows written by the old integration test.
DOWNLOADABLE_LAST_STATUSES = frozenset({TenderStatus.DISCOVERED, TenderStatus.DOWNLOADING})

# A tender a killed run left at one of these statuses is an interrupted
# tender: the next run retries it as if it had failed at UPLOADED.
INTERRUPTED_INDEXING_STATUSES = frozenset(
    {TenderStatus.CHUNKING, TenderStatus.CHUNKED, TenderStatus.EMBEDDING}
)

# A tender that has failed the same stage this many times is an abandoned
# tender: it stays FAILED and no run retries it.
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class Attempts:
    """How many times a tender has started each stage: download and indexing."""

    download: int
    index: int

    @property
    def download_exhausted(self) -> bool:
        """True once the tender has used up its download attempts."""
        return self.download >= MAX_ATTEMPTS

    @property
    def index_exhausted(self) -> bool:
        """True once the tender has used up its index attempts."""
        return self.index >= MAX_ATTEMPTS


class TenderRecord(Base):
    """ORM model representing a tender record in the database.

    This model mirrors the domain Tender model with additional metadata fields
    for tracking discovery and processing state.

    Attributes:
        id: Primary key.
        tender_id: Tender identifier from the procurement platform.
        organization_acronym: Acronym of the organization.
        procurement_type: Type of procurement procedure.
        category: Category of the tender.
        publication_date: Calendar day the tender was published.
        reference_number: Reference number of the tender.
        tender_object: Description/object of the tender.
        public_buyer: Name of the public buyer.
        location: Location where tender will be executed.
        deadline: When bid submissions close (timezone-aware).
        status: Current processing status (VARCHAR for flexibility).
        last_status: Last status successfully reached before a failure;
            null unless status is FAILED.
        download_attempts: Times the tender has moved to DOWNLOADING.
        index_attempts: Times the tender has moved to CHUNKING.
        created_at: Timestamp when record was first created.
        updated_at: Timestamp when record was last updated.
    """

    __tablename__ = "tender_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    tender_id: Mapped[str | None] = mapped_column(String(50), index=True)
    organization_acronym: Mapped[str | None] = mapped_column(String(50), index=True)
    procurement_type: Mapped[str | None] = mapped_column(String(100))
    category: Mapped[str | None] = mapped_column(String(100))
    publication_date: Mapped[date | None] = mapped_column(Date, index=True)
    reference_number: Mapped[str | None] = mapped_column(String(100))
    tender_object: Mapped[str | None] = mapped_column(String)
    public_buyer: Mapped[str | None] = mapped_column(String(500))
    location: Mapped[str | None] = mapped_column(String(500))
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(
        String(20), default=TenderStatus.DISCOVERED.value, index=True
    )
    last_status: Mapped[str | None] = mapped_column(String(20))
    download_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    index_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(default=datetime.now, onupdate=datetime.now)

    __table_args__: ClassVar[tuple] = (
        Index("ix_tender_records_tender_id_org_acronym", "tender_id", "organization_acronym", unique=True),
    )


def failed_after_upload() -> ColumnElement[bool]:
    """SQL condition: the tender FAILED after its DCE archive was uploaded."""
    return and_(
        TenderRecord.status == TenderStatus.FAILED.value,
        TenderRecord.last_status.in_([status.value for status in INDEXABLE_LAST_STATUSES]),
    )


def failed_before_upload() -> ColumnElement[bool]:
    """SQL condition: the tender FAILED before its DCE archive was uploaded."""
    return and_(
        TenderRecord.status == TenderStatus.FAILED.value,
        TenderRecord.last_status.in_([status.value for status in DOWNLOADABLE_LAST_STATUSES]),
    )


def interrupted(
    statuses: Iterable[TenderStatus], before: datetime | None
) -> ColumnElement[bool]:
    """SQL condition: a killed run left the tender at one of `statuses`.

    Only one run happens at a time, so a tender still in progress that was
    last written before the current stage started was left by an earlier run.
    With no stage start time (`before` is None), no tender is interrupted.
    """
    if before is None:
        return false()
    return and_(
        TenderRecord.status.in_([status.value for status in statuses]),
        TenderRecord.updated_at < before,
    )


def has_dce_archive() -> ColumnElement[bool]:
    """SQL condition: the tender's DCE archive is in document storage.

    True once the tender has reached UPLOADED: its status is UPLOADED or
    later, or it FAILED after upload.
    """
    return or_(
        TenderRecord.status.in_([status.value for status in INDEXABLE_LAST_STATUSES]),
        failed_after_upload(),
    )


# An open tender is closing soon when its deadline falls within this window.
CLOSING_SOON_WINDOW = timedelta(days=14)


def closing_soon(now: datetime) -> ColumnElement[bool]:
    """SQL condition: the tender is open and its deadline is at most 14 days after now.

    Compares instants, never local dates, so no timezone rules apply in SQL.

    Args:
        now: The current time (timezone-aware), from the caller's clock.
    """
    return and_(
        TenderRecord.deadline > now,
        TenderRecord.deadline <= now + CLOSING_SOON_WINDOW,
    )


class DceFileRecord(Base):
    """ORM model for a DCE file extracted from a tender's DCE archive.

    Attributes:
        id: Primary key.
        tender_record_id: The tender whose DCE archive contained the file.
        path: Path of the file inside the DCE archive.
        file_type: Lower-case file extension without the dot.
        status: Chunking outcome: "chunked", "skipped" or "failed".
        reason: Why the file was skipped or failed; null when chunked.
        created_at: Timestamp when the record was created.
    """

    __tablename__ = "dce_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    tender_record_id: Mapped[int] = mapped_column(
        ForeignKey("tender_records.id", ondelete="CASCADE"), index=True
    )
    path: Mapped[str] = mapped_column(Text)
    file_type: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ChunkRecord(Base):
    """ORM model for an embedded chunk of a DCE file.

    The embedding column is declared without a dimension so the dimension
    lives only in the migration (see ADR 0001).

    Attributes:
        id: Primary key.
        dce_file_id: The DCE file the chunk was taken from.
        chunk_index: Position of the chunk within its DCE file.
        text: The chunk's text.
        page_numbers: Pages of the DCE file the chunk spans.
        heading_path: Section headings enclosing the chunk, outermost first.
        embedding_model: Name of the model that produced the embedding.
        embedding: The chunk's embedding vector.
        created_at: Timestamp when the record was created.
    """

    __tablename__ = "chunks"

    id: Mapped[int] = mapped_column(primary_key=True)
    dce_file_id: Mapped[int] = mapped_column(
        ForeignKey("dce_files.id", ondelete="CASCADE"), index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    page_numbers: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    heading_path: Mapped[list[str]] = mapped_column(ARRAY(Text))
    embedding_model: Mapped[str] = mapped_column(String(200))
    embedding: Mapped[list[float]] = mapped_column(Vector())
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__: ClassVar[tuple] = (
        UniqueConstraint("dce_file_id", "chunk_index", name="uq_chunks_dce_file_chunk_index"),
    )
