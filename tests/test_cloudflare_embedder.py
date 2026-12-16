"""Tests for indexing.embedder.CloudflareEmbedder, driven through embed().

The HTTP session is a fake: no test calls Cloudflare.
"""

import pytest
import requests

from indexing.embedder import (
    CloudflareEmbedder,
    EmbeddingError,
    EmbeddingQuotaExceededError,
)

ACCOUNT_ID = "account-123"
API_TOKEN = "token-abc"
URL = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/run/@cf/baai/bge-m3"


class FakeResponse:
    def __init__(self, status_code: int, body: dict) -> None:
        self.status_code = status_code
        self._body = body
        self.text = str(body)

    def json(self) -> dict:
        return self._body


class FakeSession:
    """Records each POST and answers with queued responses."""

    def __init__(self, *responses: FakeResponse) -> None:
        self._responses = list(responses)
        self.requests: list[dict] = []

    def post(self, url, *, headers, json, timeout):
        self.requests.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return self._responses.pop(0)


def _ok(vectors: list[list[float]]) -> FakeResponse:
    return FakeResponse(
        200,
        {
            "result": {"shape": [len(vectors), len(vectors[0])], "data": vectors, "pooling": "cls"},
            "success": True,
            "errors": [],
            "messages": [],
        },
    )


def _embedder(session: FakeSession, dimension: int = 2) -> CloudflareEmbedder:
    return CloudflareEmbedder(ACCOUNT_ID, API_TOKEN, dimension=dimension, session=session)


def test_posts_texts_to_bge_m3_with_bearer_token_and_returns_normalised_vectors():
    session = FakeSession(_ok([[3.0, 4.0], [0.0, 2.0]]))

    vectors = _embedder(session).embed(["Objet du marché", "موضوع الصفقة"])

    assert vectors == [[0.6, 0.8], [0.0, 1.0]]
    [request] = session.requests
    assert request["url"] == URL
    assert request["headers"]["Authorization"] == f"Bearer {API_TOKEN}"
    assert request["json"] == {"text": ["Objet du marché", "موضوع الصفقة"]}


def test_reports_the_local_model_name_so_stored_chunks_still_match():
    assert _embedder(FakeSession()).model_name == "BAAI/bge-m3"


def test_non_200_response_raises_embedding_error_with_cloudflare_message():
    session = FakeSession(
        FakeResponse(
            400,
            {"success": False, "errors": [{"code": 5007, "message": "No such model"}], "result": None},
        )
    )

    with pytest.raises(EmbeddingError, match=r"400.*No such model"):
        _embedder(session).embed(["texte"])


def test_exhausted_free_allowance_raises_quota_error():
    session = FakeSession(
        FakeResponse(
            429,
            {
                "success": False,
                "errors": [
                    {
                        "code": 3036,
                        "message": "You have used up your daily free allocation of 10,000 neurons.",
                    }
                ],
                "result": None,
            },
        )
    )

    with pytest.raises(EmbeddingQuotaExceededError, match="daily free allocation"):
        _embedder(session).embed(["texte"])


def test_other_429_is_a_plain_embedding_error_not_a_quota_error():
    session = FakeSession(
        FakeResponse(429, {"success": False, "errors": [{"code": 3040, "message": "Out of capacity"}]})
    )

    with pytest.raises(EmbeddingError) as raised:
        _embedder(session).embed(["texte"])

    assert not isinstance(raised.value, EmbeddingQuotaExceededError)


class FailingSession:
    def post(self, url, *, headers, json, timeout):
        raise requests.ConnectionError("connection refused")


def test_network_failure_raises_embedding_error():
    embedder = CloudflareEmbedder(ACCOUNT_ID, API_TOKEN, session=FailingSession())

    with pytest.raises(EmbeddingError, match="connection refused"):
        embedder.embed(["texte"])


def test_unexpected_response_body_raises_embedding_error():
    session = FakeSession(FakeResponse(200, {"success": True, "result": {"shape": [1, 2]}}))

    with pytest.raises(EmbeddingError, match="Unexpected response"):
        _embedder(session).embed(["texte"])


def test_vectors_of_the_wrong_size_raise_embedding_error():
    session = FakeSession(_ok([[1.0, 0.0, 0.0]]))

    with pytest.raises(EmbeddingError, match="3-dim.*EMBEDDING_DIM=2"):
        _embedder(session, dimension=2).embed(["texte"])


def test_no_texts_returns_no_vectors_without_a_request():
    session = FakeSession()

    assert _embedder(session).embed([]) == []
    assert session.requests == []


def test_embeds_many_texts_in_batches_of_at_most_50_keeping_their_order():
    texts = [f"chunk {i}" for i in range(120)]
    # Each vector's first value is the text's index, so order is checkable.
    session = FakeSession(
        *(_ok([[float(i), 1.0] for i in range(start, min(start + 50, 120))]) for start in (0, 50, 100))
    )

    vectors = _embedder(session).embed(texts)

    assert [len(request["json"]["text"]) for request in session.requests] == [50, 50, 20]
    assert [text for request in session.requests for text in request["json"]["text"]] == texts
    assert len(vectors) == 120
    assert vectors[0] == [0.0, 1.0]
    assert vectors[119][0] > vectors[118][0] > vectors[50][0] > 0
