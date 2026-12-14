"""Turn chunk text and queries into embedding vectors."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Protocol

import requests

from persistence.exceptions import ConfigurationError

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


class SentenceTransformerEmbedder:
    """Embedder backed by a sentence-transformers model, encoding in batches."""

    def __init__(self, model_name: str, dimension: int, batch_size: int = 16) -> None:
        """Load the model and check it produces vectors of the configured size.

        Args:
            model_name: Hugging Face model name (e.g. "BAAI/bge-m3").
            dimension: Expected vector size (EMBEDDING_DIM), which must match
                the vector column created by the migrations.
            batch_size: Texts encoded per forward pass; bounds memory use.

        Raises:
            ConfigurationError: if the model's dimension differs from `dimension`.
        """
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self._batch_size = batch_size
        self._model = SentenceTransformer(model_name)
        model_dimension = self._model.get_embedding_dimension()
        if model_dimension != dimension:
            raise ConfigurationError(
                f"EMBEDDING_DIM={dimension} but {model_name} produces "
                f"{model_dimension}-dim vectors"
            )

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Encode texts in batches into L2-normalised vectors.

        Args:
            texts: Texts to embed.

        Returns:
            One vector per text, in the same order.
        """
        if not texts:
            return []
        vectors = self._model.encode(
            list(texts),
            batch_size=self._batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
        )
        return vectors.tolist()


class CloudflareEmbedder:
    """Embedder calling Cloudflare Workers AI's hosted bge-m3 over REST (ADR 0003).

    Reports the local model's name, `BAAI/bge-m3`, so its query vectors are
    compared with the chunks embedded locally at indexing.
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
    ) -> None:
        """Configure the embedder; no request is sent until embed().

        Args:
            account_id: Cloudflare account ID (CLOUDFLARE_ACCOUNT_ID).
            api_token: API token with Workers AI access (CLOUDFLARE_API_TOKEN).
            dimension: Expected vector size (EMBEDDING_DIM).
            session: Object with a requests-style post(); a new
                requests.Session when omitted.
            timeout: Seconds to wait for each request.
        """
        self._url = (
            f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{self._MODEL}"
        )
        self._headers = {"Authorization": f"Bearer {api_token}"}
        self._dimension = dimension
        self._session = session if session is not None else requests.Session()
        self._timeout = timeout

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed texts into L2-normalised vectors, like the stored ones.

        Args:
            texts: Texts to embed.

        Returns:
            One vector per text, in the same order.

        Raises:
            EmbeddingQuotaExceededError: if the free daily allowance is used up.
            EmbeddingError: if the request fails, Cloudflare answers with an
                error, or the vectors are not of the configured size.
        """
        if not texts:
            return []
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
