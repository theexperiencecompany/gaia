"""The parity score fails an engine for what a person would miss, and a run only for a real regression."""

from __future__ import annotations

from typing import Any

import pytest
from scripts.browser_parity.run import regressed
from scripts.browser_parity.score import Failure, Page, causes, compare, is_site

pytestmark = pytest.mark.unit

WORDS = " ".join(f"word{n}" for n in range(100))
CONTROLS = [f"link:item {n}" for n in range(20)]


def _chrome(**overrides: Any) -> Page:
    return Page(
        **{
            "text": WORDS,
            "controls": CONTROLS,
            "in_view": 10,
            "hit": 10,
            "typed": True,
            **overrides,
        }
    )


@pytest.mark.parametrize(
    ("overrides", "failures"),
    [
        ({}, []),
        ({"text": WORDS.upper()}, []),
        ({"text": ""}, [Failure.BLANK]),
        ({"text": " ".join(WORDS.split()[:80])}, [Failure.TEXT]),
        ({"controls": CONTROLS[:17]}, [Failure.CONTROLS]),
        ({"hit": 5}, [Failure.CLICK]),
        ({"typed": False}, [Failure.TYPING]),
        ({"failure": "timed out"}, [Failure.LOAD]),
    ],
)
def test_each_way_a_page_can_fall_short_is_named(
    overrides: dict[str, Any], failures: list[Failure]
) -> None:
    assert compare(_chrome(**overrides), _chrome()).failures == failures


def test_a_wall_chrome_got_is_not_a_site() -> None:
    assert is_site(_chrome())
    assert not is_site(_chrome(text="Access denied"))
    assert not is_site(_chrome(failure="timed out"))


def test_one_cause_is_counted_once_across_sites() -> None:
    failing = {
        "https://a.test": ["TypeError at https://a.test/x.js:10"],
        "https://b.test": ["TypeError at https://b.test/y.js:99"],
    }

    assert causes(failing) == [("TypeError at URL", ["https://a.test", "https://b.test"])]


@pytest.mark.parametrize(("lost", "expected"), [(0, False), (3, False), (4, True)])
def test_only_a_drop_beyond_noise_is_a_regression(lost: int, expected: bool) -> None:
    results = [
        {
            "status": "compared",
            "engines": {
                "base": {"failures": []},
                "candidate": {"failures": [Failure.BLANK] if n < lost else []},
            },
        }
        for n in range(100)
    ]

    assert regressed(results) is expected


def test_a_run_that_compared_nothing_is_not_a_pass() -> None:
    assert regressed([{"status": "not recorded"}])
