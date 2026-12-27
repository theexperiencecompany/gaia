"""FastEmbedEmbeddings drives the local memory model through the Embeddings interface."""

from typing import Any

import pytest

from app.agents.tools.core.local_embeddings import FastEmbedEmbeddings
from app.embeddings import local as memory_embeddings


class _FakeModel:
    """A stand-in whose passage and query vectors differ, so a swapped call shows."""

    def call(self, payload: dict[str, Any]) -> list[list[float]]:
        lengths = [float(len(text)) for text in payload["texts"]]
        return [[0.0, n] if payload["as_queries"] else [n, 0.0] for n in lengths]


@pytest.fixture
def fake_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memory_embeddings, "_embedder", _FakeModel())


@pytest.mark.usefixtures("fake_model")
def test_documents_embed_as_passages_one_vector_per_text() -> None:
    assert FastEmbedEmbeddings().embed_documents(["ab", "abcd"]) == [[2.0, 0.0], [4.0, 0.0]]


@pytest.mark.usefixtures("fake_model")
def test_a_query_embeds_with_the_query_instruction() -> None:
    assert FastEmbedEmbeddings().embed_query("abc") == [0.0, 3.0]
