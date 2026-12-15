"""Tests for retrieval.generator, driven through BedrockGenerator.generate.

Bedrock is a fake client recording each Converse call and replying with canned text.
"""

import pytest
from botocore.exceptions import ClientError

from indexing.models import SearchHit
from retrieval.generator import NOT_FOUND, Answer, BedrockGenerator, GenerationError

MODEL_ID = "eu.anthropic.claude-haiku-5-5"


class FakeBedrockClient:
    """Bedrock runtime client whose converse() returns a fixed text."""

    def __init__(self, reply: str = "", error: Exception | None = None) -> None:
        self._reply = reply
        self._error = error
        self.calls: list[dict] = []

    def converse(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return {
            "output": {"message": {"role": "assistant", "content": [{"text": self._reply}]}},
            "stopReason": "end_turn",
        }


def _hit(chunk_index: int, text: str, headings: tuple[str, ...] = ()) -> SearchHit:
    return SearchHit(
        tender_id="T-1",
        organization_acronym="ORG",
        dce_file_path="CPS.pdf",
        chunk_index=chunk_index,
        text=text,
        page_numbers=(chunk_index + 1,),
        headings=headings,
        distance=0.2,
    )


HITS = [
    _hit(0, "Le cautionnement provisoire est fixé à 5 000 dirhams.", ("Article 4", "Garanties")),
    _hit(1, "Le délai d'exécution est de 6 mois."),
    _hit(2, "Les offres sont remises au bureau d'ordre."),
]


def _prompt(client: FakeBedrockClient) -> tuple[str, str]:
    """The (system, user) texts of the only Converse call."""
    [call] = client.calls
    [system] = call["system"]
    [message] = call["messages"]
    [content] = message["content"]
    return system["text"], content["text"]


def test_the_prompt_numbers_the_search_hits_with_their_headings_then_text():
    client = FakeBedrockClient("Il est de 5 000 dirhams [1].")

    BedrockGenerator(client, MODEL_ID).generate("Montant du cautionnement ?", HITS)

    [call] = client.calls
    assert call["modelId"] == MODEL_ID
    _, user = _prompt(client)
    assert (
        "[1] Article 4 > Garanties\n"
        "Le cautionnement provisoire est fixé à 5 000 dirhams.\n\n"
        "[2] Le délai d'exécution est de 6 mois.\n\n"
        "[3] Les offres sont remises au bureau d'ordre."
    ) in user
    assert "Montant du cautionnement ?" in user


def test_the_prompt_sets_the_rules():
    client = FakeBedrockClient("Il est de 5 000 dirhams [1].")

    BedrockGenerator(client, MODEL_ID).generate("Montant du cautionnement ?", HITS)

    system, _ = _prompt(client)
    assert "only" in system and "search hits" in system
    assert "[n]" in system
    assert "same language as the query" in system
    assert NOT_FOUND in system
    assert NOT_FOUND == "Not found in this tender's DCE files"


def test_the_answer_carries_the_text_and_its_citations():
    client = FakeBedrockClient("Il est de 5 000 dirhams [1], à remettre au bureau d'ordre [3].")

    answer = BedrockGenerator(client, MODEL_ID).generate("Cautionnement ?", HITS)

    assert answer == Answer(
        text="Il est de 5 000 dirhams [1], à remettre au bureau d'ordre [3].", cited=(1, 3)
    )


def test_citations_out_of_range_are_dropped():
    client = FakeBedrockClient("Voir [0], [2] et [4].")

    answer = BedrockGenerator(client, MODEL_ID).generate("Délai ?", HITS)

    assert answer.cited == (2,)


def test_a_repeated_citation_is_counted_once_in_order():
    client = FakeBedrockClient("Six mois [2]. Au bureau d'ordre [3]. Six mois, encore [2].")

    answer = BedrockGenerator(client, MODEL_ID).generate("Délai ?", HITS)

    assert answer.cited == (2, 3)


def test_an_answer_without_citations_cites_nothing():
    client = FakeBedrockClient(NOT_FOUND)

    answer = BedrockGenerator(client, MODEL_ID).generate("Qui est le maître d'ouvrage ?", HITS)

    assert answer == Answer(text=NOT_FOUND, cited=())


def test_no_search_hits_answers_not_found_without_calling_bedrock():
    client = FakeBedrockClient("should not be used")

    answer = BedrockGenerator(client, MODEL_ID).generate("Délai ?", [])

    assert answer == Answer(text=NOT_FOUND, cited=())
    assert client.calls == []


def test_a_bedrock_failure_raises_a_generation_error():
    error = ClientError(
        {"Error": {"Code": "ThrottlingException", "Message": "Too many requests"}}, "Converse"
    )
    client = FakeBedrockClient(error=error)

    with pytest.raises(GenerationError, match="ThrottlingException"):
        BedrockGenerator(client, MODEL_ID).generate("Délai ?", HITS)
