"""The offline word check: listed words, however they are spelled, and no ordinary word that holds one."""

import pytest

from app.services.integrations.profanity import contains_profanity

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("text", ["shit tracker", "f.u.c.k", "sh1t", "What a FAG"])
def test_a_listed_word_is_found_plain_or_disguised(text: str) -> None:
    assert contains_profanity(text)


@pytest.mark.parametrize("text", ["Falcon", "Document assistant for my class", ""])
def test_an_ordinary_word_is_not(text: str) -> None:
    assert not contains_profanity(text)
