"""Tests for the HTTP API, driven through FastAPI's test client.

The app is built by create_app with an in-memory tender lookup and
LocalDocumentStorage on a temp directory. Whether a tender has a DCE archive
is decided by the lookup and checked against the real database in
integration_tests/tender_lookup.py.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from api.app import (
    DAILY_QUERY_CAP,
    DEFAULT_LIST_LIMIT,
    MAX_LIST_LIMIT,
    MAX_QUERY_LENGTH,
    create_app,
    system_clock,
)
from core.models import Tender
from indexing.embedder import EmbeddingError
from indexing.models import SearchHit
from persistence.database_probe import DatabaseHealth
from persistence.exceptions import RecordNotFoundError, RepositoryError
from persistence.file_storage import LocalDocumentStorage
from persistence.insights import (
    ClosingSoon,
    Coverage,
    InsightsFilter,
    NewTender,
    ResponseWindowDimension,
    ResponseWindows,
    TopDimension,
    TopValue,
)
from persistence.tender_lookup import (
    EVERY_TENDER,
    Category,
    Location,
    TenderDetail,
    TenderFilter,
    TenderSummary,
)
from retrieval.generator import Answer, GenerationError


class InMemoryTenderLookup:
    """Holds tenders: summaries in list order, details by id.

    Records the filter and closing-soon time of each listing instead of
    applying them: filtering is tested against Postgres in
    integration_tests/tender_lookup.py.
    """

    def __init__(self, tenders: Sequence[TenderSummary], details: Sequence[TenderDetail]) -> None:
        self._tenders = list(tenders)
        self._details = {detail.id: detail for detail in details}
        self.listings: list[tuple[TenderFilter, datetime | None]] = []

    def list_tenders(
        self,
        limit: int,
        offset: int,
        closing_soon_at: datetime | None = None,
        tender_filter: TenderFilter = EVERY_TENDER,
    ) -> list[TenderSummary]:
        self.listings.append((tender_filter, closing_soon_at))
        return self._tenders[offset : offset + limit]

    def get_tender(self, id: int) -> TenderDetail | None:
        return self._details.get(id)


class NoInsights:
    """Insights over no tenders. Insights are tested against Postgres in
    integration_tests/closing_soon.py, coverage_and_new_this_week.py and
    top_and_response_window.py: an
    in-memory fake would reimplement the SQL and prove nothing."""

    def closing_soon(self, now: datetime) -> ClosingSoon:
        return ClosingSoon()

    def coverage(self, now: datetime, insights_filter: InsightsFilter) -> Coverage:
        return Coverage(0, None, None, 0)

    def new_this_week(self, now: datetime, open_only: bool) -> list[NewTender]:
        return []

    def top(
        self, now: datetime, insights_filter: InsightsFilter, dimension: TopDimension, limit: int
    ) -> list[TopValue]:
        return []

    def response_windows(
        self, now: datetime, insights_filter: InsightsFilter, dimension: ResponseWindowDimension
    ) -> ResponseWindows:
        return ResponseWindows(groups=[], short_response_windows=[])


class FakeDatabaseProbe:
    """Reports a fixed database health."""

    def __init__(self, health: DatabaseHealth) -> None:
        self._health = health

    def check(self) -> DatabaseHealth:
        return self._health


class FakeRetriever:
    """Returns canned search hits for known tenders, recording each retrieval."""

    def __init__(
        self,
        hits: Mapping[tuple[str, str], list[SearchHit]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._hits = hits or {}
        self._error = error
        self.retrievals: list[dict] = []

    def retrieve(self, query: str, top_k: int = 5, tender: Tender | None = None):
        self.retrievals.append({"query": query, "top_k": top_k, "tender": tender})
        if self._error is not None:
            raise self._error
        assert tender is not None, "answers are always scoped to one tender"
        key = (tender.organization_acronym or "", tender.tender_id or "")
        if key not in self._hits:
            raise RecordNotFoundError(f"No tender found for {key}")
        return self._hits[key][:top_k]


class FakeGenerator:
    """Answers with a fixed answer, recording what it was asked."""

    def __init__(self, answer: Answer | None = None, error: Exception | None = None) -> None:
        self._answer = answer or Answer(text="Six mois [2].", cited=(2,))
        self._error = error
        self.calls: list[tuple[str, list[SearchHit]]] = []

    def generate(self, query, search_hits) -> Answer:
        self.calls.append((query, list(search_hits)))
        if self._error is not None:
            raise self._error
        return self._answer


class SettableClock:
    """A clock that tests move forward by hand."""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


REACHABLE = DatabaseHealth(reachable=True)

# 10:00 in Casablanca on 4 November 2026 (UTC+1), as Postgres may hand it back: in UTC.
# In July 2026 Morocco was on UTC+1; it moved to GMT for good on 20 September.
DEADLINE = datetime(2026, 7, 4, 9, 0, tzinfo=UTC)


def summary(id: int, has_dce_archive: bool = True) -> TenderSummary:
    return TenderSummary(
        id=id,
        reference_number=f"REF-{id}",
        tender_object=f"Object {id}",
        public_buyer=f"Buyer {id}",
        deadline=DEADLINE,
        has_dce_archive=has_dce_archive,
    )


def detail(id: int, has_dce_archive: bool = True, searchable: bool = True) -> TenderDetail:
    return TenderDetail(
        id=id,
        tender_id=f"T-{id}",
        organization_acronym="ORG",
        reference_number=f"REF-{id}",
        tender_object=f"Object {id}",
        public_buyer=f"Buyer {id}",
        location="Casablanca",
        category="Travaux",
        procurement_type="Appel d'offres ouvert",
        publication_date=date(2026, 6, 3),
        deadline=DEADLINE,
        has_dce_archive=has_dce_archive,
        searchable=searchable,
    )


@pytest.fixture
def make_client(tmp_path):
    def make(
        tenders: Sequence[TenderSummary] = (),
        details: Sequence[TenderDetail] = (),
        database_health: DatabaseHealth = REACHABLE,
        retriever: FakeRetriever | None = None,
        generator: FakeGenerator | None = None,
        clock: SettableClock | None = None,
        tender_lookup: InMemoryTenderLookup | None = None,
    ) -> TestClient:
        app = create_app(
            tender_lookup=tender_lookup or InMemoryTenderLookup(tenders, details),
            insights=NoInsights(),
            document_storage=LocalDocumentStorage(tmp_path),
            database_probe=FakeDatabaseProbe(database_health),
            retriever=retriever or FakeRetriever(),
            generator=generator or FakeGenerator(),
            clock=clock or system_clock,
        )
        return TestClient(app)

    return make


def test_list_returns_the_lookups_tenders_in_order(make_client):
    client = make_client([summary(4), summary(2), summary(6)])

    response = client.get("/tenders")

    assert response.status_code == 200
    assert [tender["id"] for tender in response.json()] == [4, 2, 6]


def test_list_returns_summary_fields_only(make_client):
    client = make_client([summary(7)])

    response = client.get("/tenders")

    assert response.json() == [
        {
            "id": 7,
            "reference_number": "REF-7",
            "tender_object": "Object 7",
            "public_buyer": "Buyer 7",
            "deadline": "2026-07-04T10:00:00+01:00",
            "has_dce_archive": True,
        }
    ]


def test_list_includes_tenders_without_a_dce_archive(make_client):
    client = make_client([summary(1), summary(2, has_dce_archive=False)])

    response = client.get("/tenders")

    assert [(tender["id"], tender["has_dce_archive"]) for tender in response.json()] == [
        (1, True),
        (2, False),
    ]


def test_list_honours_limit_and_offset(make_client):
    client = make_client([summary(id) for id in range(1, 11)])

    response = client.get("/tenders", params={"limit": 3, "offset": 4})

    assert [tender["id"] for tender in response.json()] == [5, 6, 7]


def test_list_applies_a_default_limit(make_client):
    client = make_client([summary(id) for id in range(1, DEFAULT_LIST_LIMIT + 11)])

    response = client.get("/tenders")

    assert len(response.json()) == DEFAULT_LIST_LIMIT


def test_list_allows_the_maximum_limit(make_client):
    client = make_client([summary(id) for id in range(1, MAX_LIST_LIMIT + 11)])

    response = client.get("/tenders", params={"limit": MAX_LIST_LIMIT})

    assert len(response.json()) == MAX_LIST_LIMIT


@pytest.mark.parametrize("params", [{"limit": MAX_LIST_LIMIT + 1}, {"limit": 0}, {"offset": -1}])
def test_list_rejects_out_of_range_paging(make_client, params):
    client = make_client([summary(1)])

    response = client.get("/tenders", params=params)

    assert response.status_code == 422


def test_list_without_filters_asks_for_every_tender(make_client):
    lookup = InMemoryTenderLookup([], [])
    client = make_client(tender_lookup=lookup)

    response = client.get("/tenders")

    assert response.status_code == 200
    assert lookup.listings == [(TenderFilter(), None)]


def test_list_passes_repeated_categories_as_one_filter(make_client):
    lookup = InMemoryTenderLookup([], [])
    client = make_client(tender_lookup=lookup)

    response = client.get("/tenders", params={"category": ["Travaux", "Services"]})

    assert response.status_code == 200
    assert lookup.listings == [(TenderFilter(categories=(Category.TRAVAUX, Category.SERVICES)), None)]


def test_list_applies_closing_soon_alongside_categories(make_client):
    now = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    lookup = InMemoryTenderLookup([], [])
    client = make_client(tender_lookup=lookup, clock=SettableClock(now))

    response = client.get("/tenders", params={"category": "Fournitures", "closing_soon": True})

    assert response.status_code == 200
    assert lookup.listings == [(TenderFilter(categories=(Category.FOURNITURES,)), now)]


@pytest.mark.parametrize("category", ["Plomberie", "travaux", ""])
def test_list_rejects_an_unknown_category(make_client, category):
    lookup = InMemoryTenderLookup([], [])
    client = make_client(tender_lookup=lookup)

    response = client.get("/tenders", params={"category": ["Travaux", category]})

    assert response.status_code == 422
    assert lookup.listings == []


def test_list_passes_repeated_locations_as_one_filter(make_client):
    lookup = InMemoryTenderLookup([], [])
    client = make_client(tender_lookup=lookup)

    response = client.get("/tenders", params={"location": ["Fès", "Rabat"]})

    assert response.status_code == 200
    assert lookup.listings == [(TenderFilter(locations=(Location.FES, Location.RABAT)), None)]


def test_list_combines_locations_with_categories_and_closing_soon(make_client):
    now = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    lookup = InMemoryTenderLookup([], [])
    client = make_client(tender_lookup=lookup, clock=SettableClock(now))

    response = client.get(
        "/tenders", params={"location": "Béni Mellal", "category": "Travaux", "closing_soon": True}
    )

    assert response.status_code == 200
    expected = TenderFilter(categories=(Category.TRAVAUX,), locations=(Location.BENI_MELLAL,))
    assert lookup.listings == [(expected, now)]


@pytest.mark.parametrize(
    "city",
    [
        "Tanger", "Oujda", "Fès", "Rabat", "Béni Mellal", "Casablanca",
        "Marrakech", "Errachidia", "Agadir", "Guelmim", "Laâyoune", "Dakhla",
        "Meknès", "Kénitra", "Tétouan", "El Jadida", "Nador", "Safi",
    ],
)  # fmt: skip
def test_list_accepts_each_city_in_its_display_spelling(make_client, city):
    client = make_client()

    response = client.get("/tenders", params={"location": city})

    assert response.status_code == 200


@pytest.mark.parametrize("location", ["Taza", "FES", "Fes", "MAROC", ""])
def test_list_rejects_an_unknown_location(make_client, location):
    lookup = InMemoryTenderLookup([], [])
    client = make_client(tender_lookup=lookup)

    response = client.get("/tenders", params={"location": ["Rabat", location]})

    assert response.status_code == 422
    assert lookup.listings == []


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        (
            {"published_from": "2026-06-01", "published_to": "2026-06-30"},
            TenderFilter(published_from=date(2026, 6, 1), published_to=date(2026, 6, 30)),
        ),
        ({"published_from": "2026-06-01"}, TenderFilter(published_from=date(2026, 6, 1))),
        ({"published_to": "2026-06-30"}, TenderFilter(published_to=date(2026, 6, 30))),
        (
            {"published_from": "2026-06-01", "published_to": "2026-06-01"},
            TenderFilter(published_from=date(2026, 6, 1), published_to=date(2026, 6, 1)),
        ),
    ],
    ids=["both bounds", "from only", "to only", "a single day"],
)
def test_list_passes_the_publication_date_range_in_the_filter(make_client, params, expected):
    lookup = InMemoryTenderLookup([], [])
    client = make_client(tender_lookup=lookup)

    response = client.get("/tenders", params=params)

    assert response.status_code == 200
    assert lookup.listings == [(expected, None)]


def test_list_combines_the_publication_date_range_with_the_other_filters(make_client):
    now = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    lookup = InMemoryTenderLookup([], [])
    client = make_client(tender_lookup=lookup, clock=SettableClock(now))

    response = client.get(
        "/tenders",
        params={"category": "Travaux", "published_from": "2026-06-01", "closing_soon": True},
    )

    assert response.status_code == 200
    assert lookup.listings == [
        (TenderFilter(categories=(Category.TRAVAUX,), published_from=date(2026, 6, 1)), now)
    ]


@pytest.mark.parametrize(
    "params",
    [
        {"published_from": "2026-06-02", "published_to": "2026-06-01"},
        {"published_from": "01/06/2026"},
        {"published_to": "2026-02-30"},
        {"published_to": ""},
    ],
    ids=["from after to", "not an ISO date", "no such day", "empty"],
)
def test_list_rejects_an_invalid_publication_date_range(make_client, params):
    lookup = InMemoryTenderLookup([], [])
    client = make_client(tender_lookup=lookup)

    response = client.get("/tenders", params=params)

    assert response.status_code == 422
    assert lookup.listings == []


def test_detail_returns_the_detail_fields_only(make_client):
    client = make_client(details=[detail(3)])

    response = client.get("/tenders/3")

    assert response.status_code == 200
    assert response.json() == {
        "id": 3,
        "tender_id": "T-3",
        "organization_acronym": "ORG",
        "reference_number": "REF-3",
        "tender_object": "Object 3",
        "public_buyer": "Buyer 3",
        "location": "Casablanca",
        "category": "Travaux",
        "procurement_type": "Appel d'offres ouvert",
        "publication_date": "2026-06-03",
        "deadline": "2026-07-04T10:00:00+01:00",
        "has_dce_archive": True,
        "searchable": True,
    }


def test_detail_returns_a_tender_without_a_dce_archive(make_client):
    client = make_client(details=[detail(5, has_dce_archive=False)])

    response = client.get("/tenders/5")

    assert response.status_code == 200
    assert response.json()["has_dce_archive"] is False


@pytest.mark.parametrize("searchable", [True, False])
def test_detail_says_whether_the_tender_is_searchable(make_client, searchable):
    client = make_client(details=[detail(5, searchable=searchable)])

    response = client.get("/tenders/5")

    assert response.json()["searchable"] is searchable


def test_detail_is_not_found_when_the_lookup_has_no_such_tender(make_client):
    client = make_client(details=[detail(3)])

    response = client.get("/tenders/4")

    assert response.status_code == 404


ARCHIVE_BYTES = b"PK\x03\x04archive-bytes"


def test_archive_download_returns_the_stored_zip_as_an_attachment(make_client, tmp_path):
    (tmp_path / "T-3_ORG.zip").write_bytes(ARCHIVE_BYTES)
    client = make_client(details=[detail(3)])

    response = client.get("/tenders/3/dce-archive")

    assert response.status_code == 200
    assert response.content == ARCHIVE_BYTES
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == 'attachment; filename="T-3_ORG.zip"'


def test_archive_download_is_not_found_for_an_unknown_tender(make_client):
    client = make_client(details=[detail(3)])

    response = client.get("/tenders/4/dce-archive")

    assert response.status_code == 404


def test_archive_download_is_not_found_for_a_tender_without_a_dce_archive(
    make_client, tmp_path
):
    # The tender exists but has no DCE archive; the stored zip shows that a
    # file in storage alone is not enough. Whether a tender has a DCE archive
    # is checked against the real database in integration_tests/tender_lookup.py.
    (tmp_path / "T-4_ORG.zip").write_bytes(ARCHIVE_BYTES)
    client = make_client(details=[detail(4, has_dce_archive=False)])

    response = client.get("/tenders/4/dce-archive")

    assert response.status_code == 404


def test_archive_download_is_not_found_when_the_archive_is_missing_from_storage(make_client):
    client = make_client(details=[detail(3)])

    response = client.get("/tenders/3/dce-archive")

    assert response.status_code == 404


def test_health_is_ok_when_the_database_is_reachable(make_client):
    client = make_client()

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"database": "ok"}


def test_health_is_unavailable_with_the_reason_when_the_database_is_unreachable(make_client):
    client = make_client(
        database_health=DatabaseHealth(reachable=False, reason="host does not resolve")
    )

    response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"database": "unreachable", "reason": "host does not resolve"}


def test_live_answers_while_the_database_is_unreachable(make_client):
    # The load balancer's health check: the API process is up, whatever the
    # database's state.
    client = make_client(
        database_health=DatabaseHealth(reachable=False, reason="host does not resolve")
    )

    response = client.get("/live")

    assert response.status_code == 200
    assert response.json() == {"api": "ok"}


def test_health_never_carries_the_database_url_or_credentials(make_client):
    # The Postgres probe keeps the URL out of its reason (checked in
    # integration_tests/database_probe.py); /health must not add it back.
    database_url = "postgresql://avnadmin:s3cret@pg-tenderpy.aivencloud.com:12345/defaultdb"
    for database_health in (REACHABLE, DatabaseHealth(reachable=False, reason="timed out")):
        client = make_client(database_health=database_health)

        response = client.get("/health")

        assert set(response.json()) <= {"database", "reason"}
        for secret in (database_url, "avnadmin", "s3cret", "aivencloud"):
            assert secret not in response.text


def search_hit(chunk_index: int, distance: float) -> SearchHit:
    return SearchHit(
        tender_id="T-1",
        organization_acronym="ORG",
        dce_file_path="DCE/CPS.pdf",
        chunk_index=chunk_index,
        text=f"chunk {chunk_index}",
        page_numbers=(chunk_index + 1, chunk_index + 2),
        headings=("Article 1", f"Section {chunk_index}"),
        distance=distance,
    )


ANSWERS_URL = "/tenders/ORG/T-1/answers"
# 23:30 in Casablanca on 10 June 2026 (UTC+1).
LATE_EVENING = datetime(2026, 6, 10, 22, 30, tzinfo=UTC)


def answering_client(make_client, **kwargs) -> TestClient:
    hits = {("ORG", "T-1"): [search_hit(index, index / 10) for index in range(10)]}
    return make_client(retriever=kwargs.pop("retriever", FakeRetriever(hits)), **kwargs)


def test_an_answer_carries_its_citations_and_the_eight_search_hits(make_client):
    retriever = FakeRetriever({("ORG", "T-1"): [search_hit(index, index / 10) for index in range(10)]})
    generator = FakeGenerator(Answer(text="Six mois [2], au bureau [5].", cited=(2, 5)))
    client = make_client(retriever=retriever, generator=generator)

    response = client.post(ANSWERS_URL, json={"query": "Quel est le délai ?"})

    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "Six mois [2], au bureau [5]."
    assert body["cited"] == [2, 5]
    assert len(body["search_hits"]) == 8
    assert body["search_hits"][1] == {
        "rank": 2,
        "similarity": pytest.approx(0.9),
        "dce_file_path": "DCE/CPS.pdf",
        "page_numbers": [2, 3],
        "headings": ["Article 1", "Section 1"],
        "text": "chunk 1",
    }
    assert retriever.retrievals == [
        {
            "query": "Quel est le délai ?",
            "top_k": 8,
            "tender": Tender(tender_id="T-1", organization_acronym="ORG"),
        }
    ]
    [(query, hits)] = generator.calls
    assert query == "Quel est le délai ?"
    assert [hit.chunk_index for hit in hits] == list(range(8))


def test_an_answer_for_an_unknown_tender_is_not_found(make_client):
    generator = FakeGenerator()
    client = answering_client(make_client, generator=generator)

    response = client.post("/tenders/ORG/T-UNKNOWN/answers", json={"query": "Délai ?"})

    assert response.status_code == 404
    assert generator.calls == []


@pytest.mark.parametrize("query", ["", "   \n\t ", "x" * (MAX_QUERY_LENGTH + 1)])
def test_a_blank_or_too_long_query_is_rejected(make_client, query):
    retriever = FakeRetriever()
    client = answering_client(make_client, retriever=retriever)

    response = client.post(ANSWERS_URL, json={"query": query})

    assert response.status_code == 422
    assert retriever.retrievals == []


def test_a_query_at_the_length_limit_is_answered(make_client):
    client = answering_client(make_client)

    response = client.post(ANSWERS_URL, json={"query": "x" * MAX_QUERY_LENGTH})

    assert response.status_code == 200


def test_queries_past_the_daily_cap_are_refused(make_client):
    retriever = FakeRetriever({("ORG", "T-1"): [search_hit(0, 0.1)]})
    client = answering_client(make_client, retriever=retriever, clock=SettableClock(LATE_EVENING))

    statuses = [
        client.post(ANSWERS_URL, json={"query": "Délai ?"}).status_code
        for _ in range(DAILY_QUERY_CAP + 1)
    ]

    assert DAILY_QUERY_CAP == 200
    assert statuses[:-1] == [200] * DAILY_QUERY_CAP
    assert statuses[-1] == 429
    assert len(retriever.retrievals) == DAILY_QUERY_CAP


def test_the_daily_cap_resets_on_a_new_moroccan_date(make_client):
    clock = SettableClock(LATE_EVENING)
    client = answering_client(make_client, clock=clock)
    for _ in range(DAILY_QUERY_CAP):
        client.post(ANSWERS_URL, json={"query": "Délai ?"})

    # 22:59 UTC is 23:59 in Casablanca: still 10 June there.
    clock.now = datetime(2026, 6, 10, 22, 59, tzinfo=UTC)
    assert client.post(ANSWERS_URL, json={"query": "Délai ?"}).status_code == 429

    # 23:00 UTC is midnight in Casablanca: 11 June there.
    clock.now = datetime(2026, 6, 10, 23, 0, tzinfo=UTC)
    assert client.post(ANSWERS_URL, json={"query": "Délai ?"}).status_code == 200


@pytest.mark.parametrize(
    "failing",
    [
        {"retriever": FakeRetriever(error=EmbeddingError("Cloudflare Workers AI returned 500"))},
        {"retriever": FakeRetriever(error=RepositoryError("Failed to search chunks"))},
        {"generator": FakeGenerator(error=GenerationError("Bedrock request failed"))},
    ],
    ids=["embedding", "search", "generation"],
)
def test_an_embedding_search_or_generation_failure_is_unavailable(make_client, failing):
    client = answering_client(make_client, **failing)

    response = client.post(ANSWERS_URL, json={"query": "Délai ?"})

    assert response.status_code == 503
    assert "detail" in response.json()
    assert "Cloudflare" not in response.json()["detail"]
    assert "Bedrock" not in response.json()["detail"]
