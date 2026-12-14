"""Generate an answer to a query from its search hits."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from botocore.exceptions import BotoCoreError, ClientError

from indexing.models import SearchHit

# The whole answer when the search hits don't contain what was asked.
NOT_FOUND = "Not found in this tender's DCE files"

_CITATION = re.compile(r"\[(\d+)\]")

_SYSTEM_PROMPT = f"""\
You answer a query about one public tender, using its numbered search hits: \
excerpts of the tender's DCE files.

Rules:
- Use only facts stated in the search hits. Never add outside knowledge or guess.
- Cite the search hit behind each claim as [n], where n is its number, e.g. [2]. \
Cite only numbers that appear in the search hits.
- Write the answer in the same language as the query (French or Arabic). \
Text quoted from the search hits stays in its original language.
- If the search hits don't contain the answer, reply with exactly this sentence and \
nothing else, whatever the query's language: {NOT_FOUND}
- Be concise."""


class GenerationError(Exception):
    """The language model failed or refused to generate an answer."""


@dataclass(frozen=True)
class Answer:
    """Text generated for a query from its search hits.

    Attributes:
        text: The answer, citing search hits as [n].
        cited: Numbers (1-based) of the search hits the text cites, in order
            of first citation, each once; numbers outside 1..n are dropped.
    """

    text: str
    cited: tuple[int, ...]


class Generator(Protocol):
    """Writes an answer to a query using only its search hits."""

    def generate(self, query: str, search_hits: Sequence[SearchHit]) -> Answer:
        """Return the answer to query, citing search_hits by their 1-based number.

        Raises:
            GenerationError: if the model cannot be reached or fails.
        """
        ...


class BedrockGenerator:
    """Generator calling a Claude model through Amazon Bedrock's Converse API."""

    def __init__(self, client: Any, model_id: str, max_tokens: int = 1024) -> None:
        """Configure the generator; no request is sent until generate().

        Args:
            client: A boto3 "bedrock-runtime" client, or a fake with converse().
            model_id: Bedrock model ID or inference profile (BEDROCK_MODEL_ID).
            max_tokens: Upper bound on the answer's length, in tokens.
        """
        self._client = client
        self._model_id = model_id
        self._max_tokens = max_tokens

    def generate(self, query: str, search_hits: Sequence[SearchHit]) -> Answer:
        """Return the answer to query, citing search_hits by their 1-based number.

        Without search hits there is nothing to answer from: the not-found
        answer is returned and Bedrock is not called.

        Args:
            query: The user's query.
            search_hits: The query's search hits, numbered 1..n in this order.

        Returns:
            The answer and the search hit numbers it cites.

        Raises:
            GenerationError: if Bedrock fails or returns no text.
        """
        if not search_hits:
            return Answer(text=NOT_FOUND, cited=())
        try:
            response = self._client.converse(
                modelId=self._model_id,
                system=[{"text": _SYSTEM_PROMPT}],
                messages=[{"role": "user", "content": [{"text": _user_prompt(query, search_hits)}]}],
                inferenceConfig={"maxTokens": self._max_tokens, "temperature": 0},
            )
        except (ClientError, BotoCoreError) as exc:
            raise GenerationError(f"Bedrock request failed: {exc}") from exc
        text = _reply_text(response).strip()
        return Answer(text=text, cited=_citations(text, len(search_hits)))


def _user_prompt(query: str, search_hits: Sequence[SearchHit]) -> str:
    numbered = "\n\n".join(
        f"[{number}] {_search_hit_text(hit)}" for number, hit in enumerate(search_hits, start=1)
    )
    return f"Search hits:\n\n{numbered}\n\nQuery: {query}"


def _search_hit_text(hit: SearchHit) -> str:
    if not hit.headings:
        return hit.text
    return f"{' > '.join(hit.headings)}\n{hit.text}"


def _reply_text(response: Any) -> str:
    try:
        blocks = response["output"]["message"]["content"]
        text = "".join(block["text"] for block in blocks if "text" in block)
    except (KeyError, TypeError) as exc:
        raise GenerationError(f"Unexpected response from Bedrock: {response!r:.200}") from exc
    if not text.strip():
        raise GenerationError("Bedrock returned an empty answer")
    return text


def _citations(text: str, search_hit_count: int) -> tuple[int, ...]:
    cited: list[int] = []
    for match in _CITATION.finditer(text):
        number = int(match.group(1))
        if 1 <= number <= search_hit_count and number not in cited:
            cited.append(number)
    return tuple(cited)
