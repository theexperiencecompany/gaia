"""A secret shared with one caller: only the exact one opens anything, and a blank one never does."""

import pytest

from app.utils.shared_secret import holds_secret


@pytest.mark.parametrize(
    ("presented", "expected", "holds"),
    [
        ("s3cret", "s3cret", True),
        ("s3cre\u0301t", "s3cre\u0301t", True),
        ("s3cret ", "s3cret", False),
        ("", "s3cret", False),
        (None, "s3cret", False),
        ("s3cret", None, False),
        ("", "", False),
        (None, None, False),
    ],
)
def test_only_the_exact_secret_opens_it(
    presented: str | None, expected: str | None, holds: bool
) -> None:
    assert holds_secret(presented, expected) is holds
