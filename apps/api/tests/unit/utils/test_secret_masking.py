"""Secret values are masked out of text in every form a value takes."""

from __future__ import annotations

import pytest

from app.constants.browser import SECRET_MASK
from app.utils.secret_masking import masked, masked_by_name, value_masker

pytestmark = pytest.mark.unit


def test_a_value_written_across_lines_is_masked_where_a_caption_shows_it_on_one() -> None:
    mask = masked_by_name({"address": "12 Main St\nSpringfield"})

    assert mask("Ship to 12 Main St Springfield") == "Ship to <secret>address</secret>"


def test_the_hosts_masker_hides_each_value_typed_and_url_encoded() -> None:
    value_masker.cache_clear()  # a masker cached by an earlier call would skip the build under test
    mask = value_masker(frozenset({"p@ss word"}))

    assert mask("pw=p@ss word&q=p%40ss+word&r=p%40ss%20word") == (
        f"pw={SECRET_MASK}&q={SECRET_MASK}&r={SECRET_MASK}"
    )


def test_text_with_no_value_to_mask_comes_back_unchanged() -> None:
    assert masked([])("nothing <secret>pw</secret> here") == "nothing <secret>pw</secret> here"


def test_masking_twice_leaves_a_placeholder_whole_even_when_it_holds_a_value() -> None:
    mask = masked_by_name({"admin": "admin"})

    once = mask("signed in as admin")

    assert mask(once) == once == "signed in as <secret>admin</secret>"


def test_a_value_inside_a_longer_one_never_splits_it() -> None:
    assert masked_by_name({"password": "a-secret-x", "pin": "secret"})("typed a-secret-x") == (
        "typed <secret>password</secret>"
    )
    assert masked(["a-secret-x", "secret"])("typed a-secret-x") == f"typed {SECRET_MASK}"


def test_a_value_that_starts_a_longer_one_never_cuts_it_short() -> None:
    mask = masked_by_name({"password": "hunter2-long", "pin": "hunter2"})

    assert mask("hunter2-long and hunter2") == (
        "<secret>password</secret> and <secret>pin</secret>"
    )


@pytest.mark.parametrize(
    "held",
    [
        {"spaced": "open  sesame", "plain": "open sesame"},
        {"plain": "open sesame", "spaced": "open  sesame"},
    ],
    ids=["spaced-first", "plain-first"],
)
def test_a_values_exact_form_keeps_its_own_name_over_anothers_collapsed_spacing(
    held: dict[str, str],
) -> None:
    mask = masked_by_name(held)

    assert mask("open sesame") == "<secret>plain</secret>"
    assert mask("open  sesame") == "<secret>spaced</secret>"
