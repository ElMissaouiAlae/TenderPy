"""FastAPI application factory for the dashboard API."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Annotated, Protocol

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, StringConstraints

from core.dates import MOROCCO, in_moroccan_time
from core.models import Tender
from downloader import dce_archive_name
from indexing.embedder import EmbeddingError
from indexing.models import SearchHit
from persistence.database_probe import DatabaseProbe
from persistence.exceptions import (
    DocumentNotFoundError,
    RecordNotFoundError,
    RepositoryError,
)
from persistence.file_storage import DocumentStorage
from persistence.insights import (
    Insights,
    InsightsFilter,
    Period,
    ResponseWindowDimension,
    TopDimension,
)
from persistence.tender_lookup import (
    Category,
    Location,
    TenderDetail,
    TenderFilter,
    TenderLookup,
)
from retrieval.generator import GenerationError, Generator

logger = logging.getLogger(__name__)

DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 200
DEFAULT_TOP_LIMIT = 10
MAX_TOP_LIMIT = 50
# How many search hits an answer is generated from.
ANSWER_SEARCH_HITS = 8
MAX_QUERY_LENGTH = 500
# Queries answered per day (Moroccan local date) across all users, protecting
# the Cloudflare and Bedrock quotas.
DAILY_QUERY_CAP = 200

# Gives the current time (timezone-aware). Injected so tests can fix "now".
Clock = Callable[[], datetime]


def system_clock() -> datetime:
    """The current time, in UTC."""
    return datetime.now(UTC)


class SearchHitRetriever(Protocol):
    """Finds a query's search hits; retrieval.retriever.Retriever in production."""

    def retrieve(
        self, query: str, top_k: int = 5, tender: Tender | None = None
    ) -> list[SearchHit]:
        """Return the top_k search hits for query, nearest first.

        Args:
            query: Free-text query.
            top_k: Maximum number of search hits.
            tender: When given, only this tender's chunks are searched.

        Returns:
            Search hits ordered nearest first.

        Raises:
            RecordNotFoundError: if tender is given and does not exist.
            EmbeddingError: if the query cannot be embedded.
            RepositoryError: if the search fails.
        """
        ...


class DailyQueryCap:
    """Counts queries per Moroccan local date, in this process only.

    Enough because the API runs as a single task; a restart resets the count.
    """

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._day: date | None = None
        self._count = 0

    def take(self, now: datetime) -> bool:
        """Count one query, unless the day's cap is already reached.

        Every query that gets past validation counts, answered or not: its
        embedding is paid for either way.

        Args:
            now: The current time; the day is its Moroccan local date.

        Returns:
            True if the query may run, False if the cap is reached.
        """
        day = now.astimezone(MOROCCO).date()
        if day != self._day:
            self._day, self._count = day, 0
        if self._count >= self._limit:
            return False
        self._count += 1
        return True


# A deadline is sent as ISO 8601 with Morocco's offset, whatever timezone the
# lookup read it in.
Deadline = Annotated[datetime | None, PlainSerializer(in_moroccan_time)]


class TenderSummaryResponse(BaseModel):
    """A tender as shown in the tender list."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    reference_number: str | None
    tender_object: str | None
    public_buyer: str | None
    deadline: Deadline
    has_dce_archive: bool


class TenderDetailResponse(BaseModel):
    """A tender as shown on its own page."""

    model_config = ConfigDict(from_attributes=True)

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
    deadline: Deadline
    has_dce_archive: bool
    searchable: bool


QueryText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUERY_LENGTH)
]


class AnswerRequest(BaseModel):
    """A query about one tender. Blank or over 500 characters is rejected with 422."""

    query: QueryText


class SearchHitResponse(BaseModel):
    """A search hit an answer was generated from; rank n is cited as [n]."""

    rank: int
    similarity: float
    dce_file_path: str
    page_numbers: list[int]
    headings: list[str]
    text: str


class AnswerResponse(BaseModel):
    """An answer, the ranks of the search hits it cites, and all its search hits."""

    answer: str
    cited: list[int]
    search_hits: list[SearchHitResponse]


class ClosingSoonTenderResponse(BaseModel):
    """An open tender closing soon, as listed on the Insights page."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    reference_number: str | None
    tender_object: str | None
    public_buyer: str | None
    deadline: Deadline


class ClosingSoonResponse(BaseModel):
    """Open tenders closing within 14 days, by time left, nearest deadline first."""

    model_config = ConfigDict(from_attributes=True)

    lt3: list[ClosingSoonTenderResponse]
    from_3_to_7: list[ClosingSoonTenderResponse] = Field(serialization_alias="3to7")
    from_7_to_14: list[ClosingSoonTenderResponse] = Field(serialization_alias="7to14")


class CoverageResponse(BaseModel):
    """What the period-aware insights are based on."""

    model_config = ConfigDict(from_attributes=True)

    tender_count: int
    earliest_publication_date: date | None
    latest_publication_date: date | None
    without_deadline_count: int


class NewTenderResponse(BaseModel):
    """A tender published in the last 7 days, as listed on the Insights page."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    reference_number: str | None
    tender_object: str | None
    public_buyer: str | None
    publication_date: date
    deadline: Deadline


class TopValueResponse(BaseModel):
    """One value of a dimension and how many tenders have it."""

    model_config = ConfigDict(from_attributes=True)

    label: str
    tender_count: int


class ResponseWindowGroupResponse(BaseModel):
    """The median response window of one category or public buyer."""

    model_config = ConfigDict(from_attributes=True)

    label: str
    median_days: float
    tender_count: int


class ShortResponseWindowResponse(BaseModel):
    """A tender whose response window is under half its category's median."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    reference_number: str | None
    tender_object: str | None
    public_buyer: str | None
    category: str
    response_window_days: int
    category_median_days: float


class ResponseWindowsResponse(BaseModel):
    """Median response windows per group, and the short response windows."""

    model_config = ConfigDict(from_attributes=True)

    groups: list[ResponseWindowGroupResponse]
    short_response_windows: list[ShortResponseWindowResponse]


def insights_filter_params(
    period: Annotated[Period, Query()] = Period.LAST_30_DAYS,
    open_only: Annotated[bool, Query()] = False,
) -> InsightsFilter:
    """The period and open-only filter shared by the period-aware insights.

    Args:
        period: How far back, by publication date; an unknown value is
            rejected with 422.
        open_only: Count only open tenders.

    Returns:
        The filter the insights module applies.
    """
    return InsightsFilter(period=period, open_only=open_only)


def tender_filter_params(
    category: Annotated[list[Category] | None, Query()] = None,
    location: Annotated[list[Location] | None, Query()] = None,
    published_from: Annotated[date | None, Query()] = None,
    published_to: Annotated[date | None, Query()] = None,
) -> TenderFilter:
    """The filter narrowing the tender list.

    Args:
        category: Repeatable: keep tenders in any of these categories; an
            unknown value is rejected with 422.
        location: Repeatable: keep tenders in any of these cities, given in
            their display spelling; an unknown value is rejected with 422.
        published_from: Keep tenders published on this day or later.
        published_to: Keep tenders published on this day or earlier.

    Returns:
        The filter the tender lookup applies.

    Raises:
        HTTPException: 422 if published_from is after published_to.
    """
    if published_from and published_to and published_from > published_to:
        raise HTTPException(
            status_code=422, detail="published_from must not be after published_to"
        )
    return TenderFilter(
        categories=tuple(category or ()),
        locations=tuple(location or ()),
        published_from=published_from,
        published_to=published_to,
    )


def create_app(
    tender_lookup: TenderLookup,
    insights: Insights,
    document_storage: DocumentStorage,
    database_probe: DatabaseProbe,
    retriever: SearchHitRetriever,
    generator: Generator,
    clock: Clock = system_clock,
) -> FastAPI:
    """Build the API from its collaborators.

    Args:
        tender_lookup: Read-only access to every discovered tender.
        insights: Read-only aggregate answers for the Insights page.
        document_storage: Storage the tenders' DCE archives are loaded from.
        database_probe: Reports whether the database answers, for /health.
        retriever: Finds a query's search hits within one tender.
        generator: Writes an answer from search hits.
        clock: Gives "now" for deadline-based results.

    Returns:
        The FastAPI application.
    """
    app = FastAPI(title="TenderPy")
    daily_query_cap = DailyQueryCap(DAILY_QUERY_CAP)

    def require_tender(id: int) -> TenderDetail:
        """Return a tender, or respond 404."""
        detail = tender_lookup.get_tender(id)
        if detail is None:
            raise HTTPException(status_code=404, detail="Tender not found")
        return detail

    @app.get("/live")
    def live() -> dict[str, str]:
        """Report that the API is up, without touching the database.

        The load balancer's health check: it only accepts 200-499 as healthy,
        so it can't use /health, which answers 503 during a database outage.
        """
        return {"api": "ok"}

    @app.get("/health")
    def health() -> JSONResponse:
        """Report whether the database answers: 200 if it does, 503 if not."""
        database_health = database_probe.check()
        if database_health.reachable:
            return JSONResponse({"database": "ok"})
        return JSONResponse(
            {"database": "unreachable", "reason": database_health.reason},
            status_code=503,
        )

    @app.get("/tenders", response_model=list[TenderSummaryResponse])
    def list_tenders(
        tender_filter: Annotated[TenderFilter, Depends(tender_filter_params)],
        limit: int = Query(DEFAULT_LIST_LIMIT, ge=1, le=MAX_LIST_LIMIT),
        offset: int = Query(0, ge=0),
        closing_soon: bool = Query(False),
    ) -> list[TenderSummaryResponse]:
        """List every discovered tender, newest publication first.

        With closing_soon, list only open tenders closing within 14 days,
        nearest deadline first. The filter combines with closing_soon.
        """
        summaries = tender_lookup.list_tenders(
            limit=limit,
            offset=offset,
            closing_soon_at=clock() if closing_soon else None,
            tender_filter=tender_filter,
        )
        return [TenderSummaryResponse.model_validate(summary) for summary in summaries]

    @app.get("/insights/closing-soon", response_model=ClosingSoonResponse)
    def closing_soon() -> ClosingSoonResponse:
        """Open tenders closing within 14 days: lt3, 3to7 and 7to14 days left."""
        return ClosingSoonResponse.model_validate(insights.closing_soon(clock()))

    @app.get("/insights/coverage", response_model=CoverageResponse)
    def coverage(
        insights_filter: Annotated[InsightsFilter, Depends(insights_filter_params)],
    ) -> CoverageResponse:
        """How many tenders the period covers, their date range, and how many lack a deadline."""
        return CoverageResponse.model_validate(insights.coverage(clock(), insights_filter))

    @app.get("/insights/new-this-week", response_model=list[NewTenderResponse])
    def new_this_week(open_only: bool = Query(False)) -> list[NewTenderResponse]:
        """Tenders published in the last 7 days, newest first. Ignores the period."""
        return [
            NewTenderResponse.model_validate(tender)
            for tender in insights.new_this_week(clock(), open_only)
        ]

    @app.get("/insights/top", response_model=list[TopValueResponse])
    def top(
        dimension: TopDimension,
        insights_filter: Annotated[InsightsFilter, Depends(insights_filter_params)],
        limit: int = Query(DEFAULT_TOP_LIMIT, ge=1, le=MAX_TOP_LIMIT),
    ) -> list[TopValueResponse]:
        """The public buyers, categories or locations with the most tenders, most first."""
        return [
            TopValueResponse.model_validate(value)
            for value in insights.top(clock(), insights_filter, dimension, limit)
        ]

    @app.get("/insights/response-window", response_model=ResponseWindowsResponse)
    def response_window(
        dimension: ResponseWindowDimension,
        insights_filter: Annotated[InsightsFilter, Depends(insights_filter_params)],
    ) -> ResponseWindowsResponse:
        """Median response window per category or public buyer, and the short ones."""
        return ResponseWindowsResponse.model_validate(
            insights.response_windows(clock(), insights_filter, dimension)
        )

    @app.get("/tenders/{id}", response_model=TenderDetailResponse)
    def get_tender(id: int) -> TenderDetailResponse:
        """Return one tender, whether or not it has a DCE archive."""
        detail = require_tender(id)
        return TenderDetailResponse.model_validate(detail)

    @app.get("/tenders/{id}/dce-archive", response_class=Response)
    def download_dce_archive(id: int) -> Response:
        """Return a tender's DCE archive as a zip attachment."""
        detail = require_tender(id)
        if not detail.has_dce_archive:
            raise HTTPException(status_code=404, detail="DCE archive not found")
        archive_name = dce_archive_name(detail.tender_id, detail.organization_acronym)
        try:
            archive = document_storage.load_document(archive_name)
        except DocumentNotFoundError as error:
            raise HTTPException(status_code=404, detail="DCE archive not found") from error
        return Response(
            content=archive,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{archive_name}"'},
        )

    @app.post(
        "/tenders/{organization_acronym}/{tender_id}/answers", response_model=AnswerResponse
    )
    def answer(organization_acronym: str, tender_id: str, request: AnswerRequest) -> AnswerResponse:
        """Answer a query from one tender's DCE files, citing its search hits.

        Nothing about the query or the answer is stored.
        """
        if not daily_query_cap.take(clock()):
            raise HTTPException(
                status_code=429, detail="The daily query limit is reached. Try again tomorrow."
            )
        tender = Tender(tender_id=tender_id, organization_acronym=organization_acronym)
        try:
            search_hits = retriever.retrieve(request.query, top_k=ANSWER_SEARCH_HITS, tender=tender)
            generated = generator.generate(request.query, search_hits)
        except RecordNotFoundError as error:
            raise HTTPException(status_code=404, detail="Tender not found") from error
        except (EmbeddingError, RepositoryError, GenerationError) as error:
            logger.warning("Answering failed: %s", error)
            raise HTTPException(
                status_code=503, detail="Search is unavailable right now. Try again later."
            ) from error
        return AnswerResponse(
            answer=generated.text,
            cited=list(generated.cited),
            search_hits=[
                SearchHitResponse(
                    rank=rank,
                    similarity=1 - hit.distance,
                    dce_file_path=hit.dce_file_path,
                    page_numbers=list(hit.page_numbers),
                    headings=list(hit.headings),
                    text=hit.text,
                )
                for rank, hit in enumerate(search_hits, start=1)
            ],
        )

    return app
