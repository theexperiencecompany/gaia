"""Condition validation: what it repairs mechanically, and what it refuses to.

The refusals matter more than the repairs. A condition that is silently widened to
make it fit will fire a todo on the wrong event, and nothing downstream can tell.
"""

from difflib import get_close_matches as _real_get_close_matches
from unittest.mock import patch

from pydantic import ValidationError
import pytest

from app.models.trigger_subscription_models import (
    OPERATORS_BY_FIELD_TYPE,
    REPEAT_COOLDOWN_MAX_SECONDS,
    ConditionOperator,
    MatchableFieldType,
    RepeatCooldown,
    SubscriptionCondition,
)
from app.services.triggers.matchable_fields import get_matchable_trigger
from app.services.triggers.subscription_validation import (
    _FUZZY_CUTOFF,
    _normalize,
    validate_conditions,
    validate_repeat_cooldown,
    validate_scope,
)
from tests.helpers import present

pytestmark = pytest.mark.unit

GMAIL = "gmail_new_message"
SHEETS = "google_sheets_new_row"
CALENDAR = "calendar_event_starting_soon"  # has a NUMBER field: minutes_until_start
GITHUB = "github_pr_event"  # per-resource: scope field 'repos'


def _condition(
    field_name: str, operator: ConditionOperator, value: str | float
) -> SubscriptionCondition:
    return SubscriptionCondition(field_name=field_name, operator=operator, value=value)


class TestValidConditions:
    def test_a_correct_condition_passes_untouched(self) -> None:
        condition = _condition("thread_id", ConditionOperator.EQUALS, "18c9f0a1")
        outcome = validate_conditions(GMAIL, [condition])

        assert outcome.ok
        assert outcome.conditions == [condition]
        # The repair loop must not run when validation already passes.
        assert outcome.repairs == []

    def test_no_conditions_is_valid(self) -> None:
        outcome = validate_conditions(GMAIL, [])

        assert outcome.ok
        assert outcome.conditions == []

    def test_every_operator_valid_for_the_type_is_accepted(self) -> None:
        for operator in (
            ConditionOperator.EQUALS,
            ConditionOperator.NOT_EQUALS,
            ConditionOperator.CONTAINS,
            ConditionOperator.NOT_CONTAINS,
            ConditionOperator.STARTS_WITH,
            ConditionOperator.ENDS_WITH,
        ):
            outcome = validate_conditions(GMAIL, [_condition("subject", operator, "Invoice")])
            assert outcome.ok, f"{operator} rejected on a string field"

    def test_conditions_are_validated_independently(self) -> None:
        outcome = validate_conditions(
            GMAIL,
            [
                _condition("thread_id", ConditionOperator.EQUALS, "abc"),
                _condition("nonsense", ConditionOperator.EQUALS, "x"),
            ],
        )

        assert not outcome.ok
        # The good condition is not thrown away by the bad one's failure.
        assert [c.field_name for c in outcome.conditions] == ["thread_id"]


class TestMechanicalRepair:
    def test_camel_case_field_name_is_repaired_without_an_llm(self) -> None:
        outcome = validate_conditions(
            GMAIL, [_condition("threadId", ConditionOperator.EQUALS, "18c9f0a1")]
        )

        assert outcome.ok
        assert outcome.conditions[0].field_name == "thread_id"
        assert len(outcome.repairs) == 1
        assert "thread_id" in outcome.repairs[0].reason

    @pytest.mark.parametrize("written", ["thread-id", "Thread Id", "THREAD_ID"])
    def test_field_name_spelling_variants_normalize(self, written: str) -> None:
        outcome = validate_conditions(GMAIL, [_condition(written, ConditionOperator.EQUALS, "x")])

        assert outcome.ok
        assert outcome.conditions[0].field_name == "thread_id"

    def test_a_typo_is_repaired_by_fuzzy_match(self) -> None:
        outcome = validate_conditions(GMAIL, [_condition("subjekt", ConditionOperator.EQUALS, "x")])

        assert outcome.ok
        assert outcome.conditions[0].field_name == "subject"

    def test_equality_on_a_list_field_becomes_membership(self) -> None:
        outcome = validate_conditions(
            GMAIL, [_condition("label_ids", ConditionOperator.EQUALS, "INBOX")]
        )

        assert outcome.ok
        assert outcome.conditions[0].operator is ConditionOperator.CONTAINS
        assert "membership" in outcome.repairs[0].reason

    def test_contains_on_a_number_becomes_equality(self) -> None:
        outcome = validate_conditions(
            SHEETS, [_condition("row_number", ConditionOperator.CONTAINS, 42)]
        )

        assert outcome.ok
        assert outcome.conditions[0].operator is ConditionOperator.EQUALS

    def test_a_numeric_string_is_coerced_for_an_integer_field(self) -> None:
        outcome = validate_conditions(
            SHEETS, [_condition("row_number", ConditionOperator.EQUALS, "42")]
        )

        assert outcome.ok
        assert outcome.conditions[0].value == 42
        assert isinstance(outcome.conditions[0].value, int)
        assert [r.reason for r in outcome.repairs] == [
            "'42' coerced to an integer for 'row_number'"
        ]

    @pytest.mark.parametrize("value", [10**400, "9" * 400])
    def test_an_integer_beyond_float_range_is_refused(self, value: int | str) -> None:
        outcome = validate_conditions(
            SHEETS, [_condition("row_number", ConditionOperator.EQUALS, value)]
        )

        assert not outcome.ok

    def test_a_number_is_rendered_as_text_for_a_string_field(self) -> None:
        outcome = validate_conditions(GMAIL, [_condition("subject", ConditionOperator.EQUALS, 42)])

        assert outcome.ok
        assert outcome.conditions[0].value == "42"

    def test_repairs_record_the_original_condition(self) -> None:
        original = _condition("threadId", ConditionOperator.EQUALS, "abc")
        outcome = validate_conditions(GMAIL, [original])

        assert outcome.repairs[0].original == original
        assert outcome.repairs[0].repaired == outcome.conditions[0]

    def test_two_repairs_on_one_condition_are_joined_into_one_reason(self) -> None:
        # 'labelIds' repairs the name (-> label_ids) AND the operator (equals ->
        # contains on a list field). Both reasons ride on one repair, joined by
        # '; ' — run them together and the reason becomes an unreadable blob.
        outcome = validate_conditions(
            GMAIL, [_condition("labelIds", ConditionOperator.EQUALS, "INBOX")]
        )

        assert outcome.ok
        reason = outcome.repairs[0].reason
        assert "payload; 'equals' became" in reason


class TestRejection:
    def test_unknown_field_is_rejected_and_alternatives_are_named(self) -> None:
        outcome = validate_conditions(
            GMAIL, [_condition("recipient_domain", ConditionOperator.EQUALS, "acme.com")]
        )

        assert not outcome.ok
        assert outcome.conditions == []
        # The rejection must be actionable — it names the offending field, the
        # trigger it was aimed at, and the fields that DO exist (comma-separated,
        # so a broken separator collapses them into one unreadable token).
        assert "recipient_domain" in outcome.errors[0]
        assert GMAIL in outcome.errors[0]
        assert ", ".join(present(get_matchable_trigger(GMAIL)).field_names) in outcome.errors[0]

    def test_an_excluded_payload_field_is_not_matchable(self) -> None:
        # 'payload' is a real Gmail payload field, deliberately excluded from the
        # catalog. Accepting it would let a condition reference an unverified blob.
        outcome = validate_conditions(GMAIL, [_condition("payload", ConditionOperator.EQUALS, "x")])

        assert not outcome.ok

    def test_ordering_operator_on_a_string_is_rejected_not_guessed(self) -> None:
        outcome = validate_conditions(
            GMAIL, [_condition("subject", ConditionOperator.GREATER_THAN, "x")]
        )

        assert not outcome.ok
        assert "greater_than" in outcome.errors[0]
        assert str(MatchableFieldType.STRING) in outcome.errors[0]
        # The valid operators are listed comma-separated so the agent can pick one.
        allowed = ", ".join(sorted(OPERATORS_BY_FIELD_TYPE[MatchableFieldType.STRING]))
        assert allowed in outcome.errors[0]

    def test_substring_operator_on_a_list_is_rejected(self) -> None:
        outcome = validate_conditions(
            GMAIL, [_condition("label_ids", ConditionOperator.STARTS_WITH, "IN")]
        )

        assert not outcome.ok

    def test_non_numeric_value_for_an_integer_field_is_rejected(self) -> None:
        outcome = validate_conditions(
            SHEETS, [_condition("row_number", ConditionOperator.EQUALS, "not-a-number")]
        )

        assert not outcome.ok
        assert outcome.conditions == []

    def test_a_distant_name_is_rejected_rather_than_fuzzy_matched(self) -> None:
        # 'to' and 'from' are both short; a loose cutoff would rewrite one as the
        # other and watch the wrong side of the conversation.
        outcome = validate_conditions(
            GMAIL, [_condition("from", ConditionOperator.EQUALS, "a@b.c")]
        )

        assert not outcome.ok

    def test_unsubscribable_trigger_is_rejected(self) -> None:
        outcome = validate_conditions(
            "not_a_trigger", [_condition("thread_id", ConditionOperator.EQUALS, "x")]
        )

        assert not outcome.ok
        assert "not_a_trigger" in outcome.errors[0]

    def test_a_name_below_the_fuzzy_cutoff_is_rejected_not_rewritten(self) -> None:
        # 'subjction' is ~0.75 similar to 'subject' — under the 0.8 cutoff. Loosen
        # the cutoff and it gets silently rewritten to a field the user never named.
        outcome = validate_conditions(
            GMAIL, [_condition("subjction", ConditionOperator.EQUALS, "x")]
        )

        assert not outcome.ok


class TestNormalize:
    """_normalize is the field-name matcher for both sides of the compare; a break could hide behind the fuzzy fallback."""

    def test_it_lowercases_and_strips_non_alphanumerics(self) -> None:
        assert _normalize("Thread Id") == "threadid"
        assert _normalize("thread-id") == "threadid"
        assert _normalize("THREAD_ID") == "threadid"
        assert _normalize("label.ids!") == "labelids"


class TestControlFlow:
    def test_a_bad_condition_does_not_abort_validation_of_later_ones(self) -> None:
        # bad FIRST: with an abort the good condition that follows is never seen.
        outcome = validate_conditions(
            GMAIL,
            [
                _condition("nonsense", ConditionOperator.EQUALS, "x"),
                _condition("thread_id", ConditionOperator.EQUALS, "abc"),
            ],
        )

        assert not outcome.ok
        assert [c.field_name for c in outcome.conditions] == ["thread_id"]

    def test_a_none_repair_without_errors_is_skipped_not_aborted(self) -> None:
        # Defensive branch: if _validate_one yields (None, [], _) — a condition it
        # can neither use nor fault — that one is skipped, but the loop continues.
        good = SubscriptionCondition(
            field_name="thread_id", operator=ConditionOperator.EQUALS, value="abc"
        )
        with patch(
            "app.services.triggers.subscription_validation._validate_one",
            side_effect=[(None, [], None), (good, [], None)],
        ):
            outcome = validate_conditions(
                GMAIL,
                [
                    _condition("unusable", ConditionOperator.EQUALS, "1"),
                    _condition("thread_id", ConditionOperator.EQUALS, "abc"),
                ],
            )

        assert [c.field_name for c in outcome.conditions] == ["thread_id"]

    def test_fuzzy_match_asks_for_the_single_best_above_the_cutoff(self) -> None:
        # 'subjekt' matches only through the fuzzy path — assert the exact call
        # contract, since n and the cutoff have no observable proxy on one match.
        with patch(
            "app.services.triggers.subscription_validation.get_close_matches",
            wraps=_real_get_close_matches,
        ) as spy:
            outcome = validate_conditions(
                GMAIL, [_condition("subjekt", ConditionOperator.EQUALS, "x")]
            )

        assert outcome.ok
        assert outcome.conditions[0].field_name == "subject"
        _, kwargs = spy.call_args
        assert kwargs["n"] == 1
        assert kwargs["cutoff"] == _FUZZY_CUTOFF


class TestNumberCoercion:
    """The NUMBER field type (e.g. calendar minutes_until_start) has its own coercion path; a broken float() would drop it."""

    def test_an_integer_value_is_kept_as_a_float(self) -> None:
        outcome = validate_conditions(
            CALENDAR, [_condition("minutes_until_start", ConditionOperator.EQUALS, 15)]
        )

        assert outcome.ok
        assert outcome.conditions[0].value == 15.0
        assert isinstance(outcome.conditions[0].value, float)

    def test_a_numeric_string_is_coerced_to_a_float(self) -> None:
        outcome = validate_conditions(
            CALENDAR, [_condition("minutes_until_start", ConditionOperator.EQUALS, "15.5")]
        )

        assert outcome.ok
        assert outcome.conditions[0].value == 15.5
        assert isinstance(outcome.conditions[0].value, float)
        assert [r.reason for r in outcome.repairs] == [
            "'15.5' coerced to a number for 'minutes_until_start'"
        ]


class TestBooleanCoercion:
    """A boolean field (Gmail's derived signals) takes true/false, never a truthy string."""

    @pytest.mark.parametrize(
        ("value", "expected"), [(True, True), ("true", True), ("False", False)]
    )
    def test_a_boolean_or_its_word_is_kept_as_a_bool(
        self, value: bool | str, expected: bool
    ) -> None:
        outcome = validate_conditions(
            GMAIL, [_condition("continues_thread", ConditionOperator.EQUALS, value)]
        )

        assert outcome.ok
        assert outcome.conditions[0].value is expected

    def test_a_bool_needs_no_repair(self) -> None:
        outcome = validate_conditions(
            GMAIL, [_condition("continues_thread", ConditionOperator.EQUALS, True)]
        )

        assert outcome.repairs == []

    def test_a_word_read_as_a_bool_says_so(self) -> None:
        outcome = validate_conditions(
            GMAIL, [_condition("continues_thread", ConditionOperator.EQUALS, "True")]
        )

        assert [r.reason for r in outcome.repairs] == ["'True' read as true for 'continues_thread'"]

    def test_any_other_value_is_rejected(self) -> None:
        outcome = validate_conditions(
            GMAIL, [_condition("continues_thread", ConditionOperator.EQUALS, "yes")]
        )

        assert not outcome.ok

    def test_a_substring_operator_is_rejected(self) -> None:
        outcome = validate_conditions(
            GMAIL, [_condition("continues_thread", ConditionOperator.CONTAINS, True)]
        )

        assert not outcome.ok


class TestValidateScope:
    """Scope is checked at the input boundary: unknown keys are dropped by Pydantic and a missing required field only fails at registration."""

    def test_a_satisfied_required_scope_is_accepted(self) -> None:
        assert validate_scope(GITHUB, {"repos": ["owner/name"]}) == []

    def test_no_scope_on_an_account_level_trigger_is_accepted(self) -> None:
        assert validate_scope(GMAIL, None) == []
        assert validate_scope(GMAIL, {}) == []

    def test_a_missing_required_scope_field_is_rejected(self) -> None:
        # None, absent, and present-but-empty all mean "no resource to watch".
        scopes: tuple[dict[str, list[str]] | None, ...] = (None, {}, {"repos": []})
        for scope in scopes:
            (error,) = validate_scope(GITHUB, scope)
            assert "requires a 'repos' scope" in error

    def test_an_unknown_repeat_field_lists_the_fields_it_could_have_used(self) -> None:
        (error,) = validate_repeat_cooldown(
            "calendar_event_starting_soon", RepeatCooldown(key_fields=["bogus"], seconds=3600)
        )

        assert error == (
            "'bogus' is not a field of 'calendar_event_starting_soon'. Fields: event_id, "
            "calendar_id, summary, description, location, organizer_email, creator_email, "
            "start_time, hangout_link, html_link, minutes_until_start, "
            "countdown_window_minutes."
        )

    def test_a_repeat_hold_past_the_cap_is_not_a_cooldown_at_all(self) -> None:
        # Dispatch subtracts the hold from now; past the cap that subtraction underflows.
        assert (
            RepeatCooldown(key_fields=["thread_id"], seconds=REPEAT_COOLDOWN_MAX_SECONDS).seconds
            == REPEAT_COOLDOWN_MAX_SECONDS
        )
        with pytest.raises(ValidationError):
            RepeatCooldown(key_fields=["thread_id"], seconds=REPEAT_COOLDOWN_MAX_SECONDS + 1)

    def test_a_missing_required_field_error_names_the_field_and_its_description(self) -> None:
        # The exact message: the field name it wants and the model's own description.
        (error,) = validate_scope(GITHUB, None)

        assert error == (
            "'github_pr_event' requires a 'repos' scope "
            "(List of repositories in owner/repo format); none was provided."
        )

    def test_an_unknown_scope_key_lists_the_valid_fields_comma_separated(self) -> None:
        # A multi-field trigger so the ', ' separator actually matters (github has
        # only one scope field, where any join renders the same).
        (error,) = validate_scope(
            "calendar_event_starting_soon", {"calendar_ids": ["primary"], "bogus": 1}
        )

        assert error == (
            "'bogus' is not a scope field on 'calendar_event_starting_soon'. "
            "Scope fields: calendar_ids, include_all_day, minutes_before_start."
        )

    def test_scope_on_an_account_level_trigger_lists_the_keys_to_remove(self) -> None:
        # Gmail fires on the account itself and has no scope field; the keys to drop
        # are listed comma-separated, so the ', ' join is load-bearing here too.
        (error,) = validate_scope(GMAIL, {"aardvark": 1, "beluga": 2})

        assert error == (
            "'gmail_new_message' takes no scope configuration; remove aardvark, beluga."
        )

    def test_every_unknown_key_is_reported_not_just_the_first(self) -> None:
        errors = validate_scope(GITHUB, {"repos": ["o/n"], "foo": 1, "bar": 2})

        assert len(errors) == 2

    def test_linear_team_id_is_required_because_composio_requires_it(self) -> None:
        # Composio marks team_id required on LINEAR_ISSUE_CREATED_TRIGGER; our handler
        # did not gate it, so an unscoped Linear watch failed only at registration.
        assert validate_scope("linear_issue_created", {"team_id": "team_x"}) == []
        (error,) = validate_scope("linear_issue_created", {})
        assert "requires a 'team_id' scope" in error

    def test_sheets_spreadsheet_ids_is_required_because_composio_requires_it(self) -> None:
        assert validate_scope("google_sheets_new_row", {"spreadsheet_ids": ["1AbC"]}) == []
        (error,) = validate_scope("google_sheets_new_row", {})
        assert "requires a 'spreadsheet_ids' scope" in error
