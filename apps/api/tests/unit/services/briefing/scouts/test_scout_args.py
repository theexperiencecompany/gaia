"""A scout call's placeholders: the user's own account on the app, and times that move with the brief."""

from datetime import UTC, datetime

import pytest

from app.services.briefing.scouts.args import CallContext, account_values, each_as_item, fill_args
from app.services.workflow.playbook.evaluator import PlaceholderError

_NOW = datetime(2026, 12, 19, 3, 0, tzinfo=UTC)
_CONTEXT = CallContext({"username": "adalove", "user_id": "991", "email": "ada@x.io"}, _NOW)


def test_the_account_answers_its_own_keys_and_handle_and_id_aliases() -> None:
    assert account_values({"username": "adalove", "user_id": "991", "team": ""}) == {
        "username": "adalove",
        "user_id": "991",
        "handle": "adalove",
        "id": "991",
    }


@pytest.mark.parametrize(
    ("arg", "filled"),
    [
        ("@$account.handle -from:$account.handle", "@adalove -from:adalove"),
        ("$account.email", "ada@x.io"),
        ("$since", "2026-12-18T03:00:00+00:00"),
        ("$now_date", "2026-12-19"),
        ("$in_7_days_date", "2026-12-26"),
        ("$since_unix", 1797562800),
        ("$now_ms", 1797649200000),
        ("updated>$since_date", "updated>2026-12-18"),
        ("$today stays the runner's", "$today stays the runner's"),
    ],
)
def test_each_placeholder_fills_from_the_account_and_the_briefs_now(
    arg: str, filled: object
) -> None:
    assert fill_args({"q": arg}, _CONTEXT) == {"q": filled}


def test_placeholders_fill_inside_lists_and_objects() -> None:
    args = {"filter": {"owner": "$account.id", "tags": ["$account.handle", 3]}}

    assert fill_args(args, _CONTEXT) == {"filter": {"owner": "991", "tags": ["adalove", 3]}}


def test_a_key_the_account_does_not_hold_cannot_fill() -> None:
    """A shared recipe learned on an account with a login must not run as an empty string."""
    with pytest.raises(PlaceholderError) as refused:
        fill_args({"q": "$account.login"}, _CONTEXT)

    assert (refused.value.message, refused.value.why, refused.value.fix) == (
        "$account.login is not part of this account",
        "the account's identity holds email, handle, id, user_id, username",
        "relearn the scout for this account",
    )


def test_an_account_with_no_identity_says_it_holds_nothing() -> None:
    with pytest.raises(PlaceholderError) as refused:
        fill_args({"q": "$account.handle"}, CallContext({}, _NOW))

    assert refused.value.why == "the account's identity holds nothing"


def test_a_fanned_out_calls_each_reads_as_the_runners_item() -> None:
    assert each_as_item({"inbox": "$each.inboxId", "n": 5}) == {"inbox": "$item.inboxId", "n": 5}
