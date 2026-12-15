"""Turn chunk text and queries into embedding vectors."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Protocol

import requests

# Workers AI's error code for "daily free allocation of neurons used up".
_QUOTA_EXCEEDED_CODE = 3036


class EmbeddingError(Exception):
    """The embedding service failed or refused the request."""


class EmbeddingQuotaExceededError(EmbeddingError):
    """The embedding service's free daily allowance is used up until it resets."""


class Embedder(Protocol):
    """Embeds texts into fixed-size vectors.

    Attributes:
        model_name: Name of the model producing the vectors, recorded on
            every chunk so vectors from different models are never mixed.
    """

    model_name: str

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one vector per text, in the same order."""
        ...


class CloudflareEmbedder:
    """Embedder calling Cloudflare Workers AI's hosted bge-m3 over REST (ADR 0003).

    Embeds both chunks at indexing and queries. Reports `BAAI/bge-m3`, the
    model name every stored chunk carries, including those embedded locally
    before indexing moved to Cloudflare: the vector check in issue 01 found
    cosine similarity 1.000 with them.
    """

    model_name = "BAAI/bge-m3"
    _MODEL = "@cf/baai/bge-m3"

    def __init__(
        self,
        account_id: str,
        api_token: str,
        dimension: int = 1024,
        session: Any = None,
        timeout: float = 30,
        batch_size: int = 50,
    ) -> None:
        """Configure the embedder; no request is sent until embed().

        Args:
            account_id: Cloudflare account ID (CLOUDFLARE_ACCOUNT_ID).
            api_token: API token with Workers AI access (CLOUDFLARE_API_TOKEN).
            dimension: Expected vector size (EMBEDDING_DIM).
            session: Object with a requests-style post(); a new
                requests.Session when omitted.
            timeout: Seconds to wait for each request.
            batch_size: Texts sent per request. 50 chunks of at most 512
                tokens stay well inside bge-m3's 60,000-token request window.
        """
        self._url = (
            f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{self._MODEL}"
        )
        self._headers = {"Authorization": f"Bearer {api_token}"}
        self._dimension = dimension
        self._session = session if session is not None else requests.Session()
        self._timeout = timeout
        self._batch_size = batch_size

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed texts into L2-normalised vectors, one request per batch.

        Args:
            texts: Texts to embed.

        Returns:
            One vector per text, in the same order.

        Raises:
            EmbeddingQuotaExceededError: if the free daily allowance is used up.
            EmbeddingError: if the request fails, Cloudflare answers with an
                error, or the vectors are not of the configured size.
        """
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            vectors.extend(self._embed_batch(texts[start : start + self._batch_size]))
        return vectors

    def _embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        try:
            response = self._session.post(
                self._url,
                headers=self._headers,
                json={"text": list(texts)},
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            raise EmbeddingError(f"Cloudflare Workers AI request failed: {exc}") from exc
        if response.status_code != 200:
            error_type = (
                EmbeddingQuotaExceededError
                if _QUOTA_EXCEEDED_CODE in _error_codes(response)
                else EmbeddingError
            )
            raise error_type(
                f"Cloudflare Workers AI returned {response.status_code}: "
                f"{_error_messages(response)}"
            )
        vectors = _vectors(response)
        if len(vectors) != len(texts):
            raise EmbeddingError(
                f"Cloudflare Workers AI returned {len(vectors)} vectors for {len(texts)} texts"
            )
        for vector in vectors:
            if len(vector) != self._dimension:
                raise EmbeddingError(
                    f"Cloudflare Workers AI returned {len(vector)}-dim vectors "
                    f"but EMBEDDING_DIM={self._dimension}"
                )
        return [_normalise(vector) for vector in vectors]


def _vectors(response: Any) -> list[list[float]]:
    try:
        vectors = response.json()["result"]["data"]
    except (ValueError, KeyError, TypeError):
        vectors = None
    if not isinstance(vectors, list):
        raise EmbeddingError(
            f"Unexpected response from Cloudflare Workers AI: {response.text[:200]}"
        )
    return vectors


def _errors(response: Any) -> list[dict]:
    try:
        body = response.json()
    except ValueError:
        return []
    errors = body.get("errors") if isinstance(body, dict) else None
    return [error for error in errors or [] if isinstance(error, dict)]


def _error_codes(response: Any) -> set[int]:
    return {error.get("code") for error in _errors(response)}


def _error_messages(response: Any) -> str:
    messages = [str(error.get("message", error)) for error in _errors(response)]
    return "; ".join(messages) or response.text


def _normalise(vector: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector]
