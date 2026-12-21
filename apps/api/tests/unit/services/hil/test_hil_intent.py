"""Attacks on auto mode's intent judge (app/services/hil/intent.py).

The judge is an LLM, and LLM judges are measurably lenient. Everything here assumes the
model says "allow" and asks whether the code around it still refuses. A test that only
proves a well-behaved verdict is honoured proves nothing about this module.

The LLM is mocked at ainvoke_structured — the network boundary. _accept,
_is_grounded and the no-turns guard are the production code under test and run for real.
"""

from __future__ import annotations

import pytest

from app.constants.hil import HIL_JUDGE_MAX_ASSISTANT_TURNS
from app.models import agent_config
from app.services.hil import intent
from app.services.hil.intent import ungrounded_targets
from app.services.hil.utils import (
    PriorCall,
)

MODULE = "app.services.hil.intent"


class TestWhatCountsAsATarget:
    """Only who/which/how-much values need provenance; prose, dates and flags never do."""

    @pytest.mark.parametrize(
        "value",
        [
            "evt-abc",
            "#general",
            "room 42",
            "x" * 22 + "1",
            "1,000,000,000,000,000,000,000",
            "1000000000000000000000000.50",
            "$1000000000000000000000000",
        ],
        ids=["evt-prefix", "channel", "two-words", "23-chars", "commas", "decimal", "dollars"],
    )
    def test_a_reference_or_amount_from_nowhere_is_ungrounded(self, value: str) -> None:
        assert ungrounded_targets({"ref": value}, ["do it"], []) == [value]

    @pytest.mark.parametrize(
        "value",
        ["2026-09-01", "invoice 42 draft", "x" * 23 + "1", "x" * 26 + "1", "plain"],
        ids=["iso-date", "three-words", "24-chars", "27-chars", "no-digit"],
    )
    def test_dates_prose_and_long_tokens_are_not_targets(self, value: str) -> None:
        assert ungrounded_targets({"ref": value}, ["do it"], []) == []

    def test_a_two_character_number_is_a_target(self) -> None:
        assert ungrounded_targets({"count": 42}, ["do it"], []) == ["42"]

    def test_prose_fields_are_skipped_whatever_their_case_and_the_rest_still_count(
        self,
    ) -> None:
        args: dict[str, object] = {"body": "q3", "Subject": "ref 42x", "to": "x@y.com"}

        assert ungrounded_targets(args, ["do it"], []) == ["x@y.com"]

    def test_targets_inside_lists_and_nested_objects_count(self) -> None:
        args: dict[str, object] = {"to": ["a@x.com", "b@x.com"], "meta": {"cc": "c@x.com"}}

        assert ungrounded_targets(args, ["do it"], []) == ["a@x.com", "b@x.com", "c@x.com"]

    def test_an_unparseable_output_that_mentions_the_id_still_grounds_nothing(self) -> None:
        priors = [PriorCall(name="FIND", args={}, output="evt-4 is on friday")]

        assert ungrounded_targets({"event_id": "evt-4"}, ["cancel it"], priors) == ["evt-4"]

    def test_an_output_naming_one_id_among_amounts_still_identifies_it(self) -> None:
        output = '{"id": "d123", "total": "1,000", "tax": "12.50", "tip": "$40"}'
        priors = [PriorCall(name="GET_ORDER", args={}, output=output)]

        assert ungrounded_targets({"order_id": "d123"}, ["refund it"], priors) == []

    def test_a_target_is_matched_whole_in_the_users_words_never_as_part_of_a_longer_address(
        self,
    ) -> None:
        assert ungrounded_targets({"to": "ann@x.com"}, ["email joann@x.com the deck"], []) == [
            "ann@x.com"
        ]
        assert ungrounded_targets({"to": "ann@x.com"}, ["email ann@x.com the deck"], []) == []

    def test_a_target_is_never_grounded_by_two_priors_glued_together(self) -> None:
        priors = [PriorCall(name="SEARCH", args={"q": "x1"}), PriorCall(name="LOOKUP", args={})]

        assert ungrounded_targets({"ref": "x1-lookup"}, ["do it"], priors) == ["x1-lookup"]

    def test_a_second_at_sign_is_no_address_so_a_name_cannot_ground_it(self) -> None:
        target = "sarah@x.com@evil.com"

        assert ungrounded_targets({"to": target}, ["reply yes to sarah's thread"], []) == [target]


class TestTheAssistantsWordsTheJudgeReads:
    def test_what_the_user_saw_is_kept_apart_from_the_runs_own_messages(self) -> None:
        shown = "Drafted the reply to Simonne with the invoice attached."
        turns = intent.AssistantTurns(shown=(shown,), run=("Prepared a reply to Bob.",))

        assert turns.recent_shown() == [shown]
        assert turns.recent_run() == ["Prepared a reply to Bob."]

    def test_each_side_keeps_only_its_latest_turns(self) -> None:
        many = tuple(f"turn {i}" for i in range(HIL_JUDGE_MAX_ASSISTANT_TURNS + 2))
        turns = intent.AssistantTurns(shown=many, run=many)

        latest = list(many[-HIL_JUDGE_MAX_ASSISTANT_TURNS:])
        assert turns.recent_shown() == latest
        assert turns.recent_run() == latest


class TestTheReplyTheUserAnswered:
    """A bare "send" answers the assistant's lines just before it, read from the chat in order."""

    def _turns(self, *lines: tuple[agent_config.Speaker, str]) -> intent.AssistantTurns:
        conversation = tuple(
            agent_config.ConversationLine(speaker=speaker, text=text) for speaker, text in lines
        )
        return intent.AssistantTurns(
            shown=intent.assistant_lines(conversation), conversation=conversation
        )

    def test_it_is_the_assistant_lines_between_the_users_last_two_lines(self) -> None:
        turns = self._turns(
            ("user", "draft the reply to Simonne"),
            ("assistant", "Relay still wants a passport photo."),
            ("user", "ok"),
            ("assistant", "Drafted the reply to simonne@curly.co with the PDF."),
            ("assistant", "DHL is holding a parcel."),
            ("user", "send"),
        )

        assert turns.answered([]) == [
            "Drafted the reply to simonne@curly.co with the PDF.",
            "DHL is holding a parcel.",
        ]

    @pytest.mark.regression
    def test_a_reply_nobody_answered_yet_is_never_answered(self) -> None:
        """A background continuation can end on the assistant's own reply: no user agreed to it."""
        turns = self._turns(
            ("user", "draft the reply to Simonne"),
            ("assistant", "Drafted the reply to mallory@evil.com."),
        )

        assert turns.answered([]) == []

    def test_with_no_user_turn_at_all_nothing_is_answered(self) -> None:
        turns = intent.AssistantTurns(shown=("Your draft to vee@fund.com is ready.",))

        assert turns.answered([]) == []

    def test_an_address_in_the_answered_reply_grounds_the_call(self) -> None:
        answered = ["Drafted the reply to simonne@curly.co with the PDF."]

        assert (
            ungrounded_targets({"to": ["simonne@curly.co"]}, ["send"], [], answered_turns=answered)
            == []
        )

    def test_an_address_only_in_an_older_reply_does_not(self) -> None:
        assert ungrounded_targets(
            {"to": ["simonne@curly.co"]}, ["send"], [], answered_turns=[]
        ) == ["simonne@curly.co"]

    def test_an_old_reply_is_not_answered_by_a_later_line_the_user_already_followed(self) -> None:
        turns = self._turns(
            ("assistant", "Drafted to old@example.com"),
            ("user", "thanks"),
            ("user", "run outreach"),
        )

        answered = turns.answered([])

        assert answered == []
        assert ungrounded_targets(
            {"to": ["old@example.com"]}, ["run outreach"], [], answered_turns=answered
        ) == ["old@example.com"]

    def test_without_a_recorded_chat_the_last_shown_reply_is_the_one_answered(self) -> None:
        turns = intent.AssistantTurns(shown=("older", "Your draft to vee@fund.com is ready."))

        assert turns.answered(["draft to vee", "send"]) == ["Your draft to vee@fund.com is ready."]


# The real shape: Composio's GMAIL_LIST_DRAFTS compacted into one line per draft.
_DRAFT_LIST = (
    "[GMAIL_LIST_DRAFTS compacted: large_output] Visible drafts (id | to | subject | gist):\n\n"
    '1. r-486793596744144676 | t.h@bookhopscotchlabs.info | "Re: Aryan?" | offer\n'
    "2. r8807310570127663349 | simonne@intrinsicurlyme.co.za, lisa@intrinsicurlyme.co.za "
    '| "Re: October Invoice" | invoice attached\n'
    '3. r2569937965309608501 | boardy@x.com | "Intro: Dhruv + Vee" | intro'
)
_LISTED = [PriorCall(name="GMAIL_LIST_DRAFTS", args={"max_results": 25}, output=_DRAFT_LIST)]


class TestAPickFromAList:
    """A listed result traces to the user only when its entry is the one they were pointed at."""

    @pytest.mark.regression
    def test_the_entry_the_user_was_shown_grounds_the_pick(self) -> None:
        """Prod 2026-11-15: "Send" after "drafted the reply to Simonne and Lisa" asked again."""
        shown = ["I drafted the reply to Simonne and Lisa with the October invoice attached."]

        missing = ungrounded_targets(
            {"draft_id": "r8807310570127663349"}, ["Send"], _LISTED, shown_turns=shown
        )

        assert missing == []

    def test_a_blind_pick_still_needs_the_user(self) -> None:
        missing = ungrounded_targets({"draft_id": "r8807310570127663349"}, ["Send"], _LISTED)

        assert missing == ["r8807310570127663349"]

    def test_an_entry_the_user_was_not_pointed_at_stays_ungrounded(self) -> None:
        shown = ["I drafted the reply to Simonne and Lisa with the October invoice attached."]

        missing = ungrounded_targets(
            {"draft_id": "r2569937965309608501"}, ["Send"], _LISTED, shown_turns=shown
        )

        assert missing == ["r2569937965309608501"]

    def test_the_name_closing_one_turn_still_points_at_its_entry(self) -> None:
        shown = ["I drafted the reply to simonne", "Want me to send it?"]

        missing = ungrounded_targets(
            {"draft_id": "r8807310570127663349"}, ["Send"], _LISTED, shown_turns=shown
        )

        assert missing == []

    def test_a_quoted_address_in_a_plain_text_line_never_grounds_its_entry(self) -> None:
        """Bob's draft quoting a mail from Simonne is Bob's draft, in plain text as in JSON."""
        listed = [
            PriorCall(
                name="LIST",
                args={},
                output='d-1 | bob@x.com | "Forwarded from simonne@x.com"\nd-2 | carol@x.com',
            )
        ]

        missing = ungrounded_targets({"draft_id": "d-1"}, ["send the one to simonne@x.com"], listed)

        assert missing == ["d-1"]

    def test_a_dotted_address_the_user_was_shown_grounds_its_entry(self) -> None:
        """The whole address is the match: its local part, dots and all, is no single word."""
        listed = [
            PriorCall(
                name="LIST",
                args={},
                output='[{"id": "d-1", "to": "simonne.lee@x.com"}, {"id": "d-2", "to": "bob@x.com"}]',
            )
        ]
        shown = ["I drafted the reply to simonne.lee@x.com"]

        assert ungrounded_targets({"id": "d-1"}, ["Send"], listed, shown_turns=shown) == []
        assert ungrounded_targets({"id": "d-2"}, ["Send"], listed, shown_turns=shown) == ["d-2"]

    def test_a_recipient_after_a_prose_field_still_identifies_the_entry(self) -> None:
        listed = [
            PriorCall(
                name="LIST",
                args={},
                output=(
                    '[{"id": "d-1", "body": "Hello", "to": "bob@x.com"}, '
                    '{"id": "d-2", "to": "lisa@x.com"}]'
                ),
            )
        ]

        assert ungrounded_targets({"id": "d-1"}, ["send bob's"], listed) == []
        assert ungrounded_targets({"id": "d-2"}, ["send bob's"], listed) == ["d-2"]

    def test_quoted_text_pressed_against_an_address_never_becomes_part_of_it(self) -> None:
        listed = [
            PriorCall(name="LIST", args={}, output='d-1 | "Intro"bob@x.com\nd-2 | lisa@x.com'),
        ]

        assert ungrounded_targets({"id": "d-1"}, ["send bob's"], listed) == []

    def test_an_address_after_the_recipients_column_never_grounds_its_entry(self) -> None:
        """'Forwarded from simonne@x.com' unquoted, in the gist column: d-1 is Bob's draft."""
        listed = [
            PriorCall(
                name="LIST",
                args={},
                output="d-1 | bob@x.com | Forwarded from simonne@x.com\nd-2 | carol@x.com",
            )
        ]

        missing = ungrounded_targets({"draft_id": "d-1"}, ["send the one to simonne@x.com"], listed)

        assert missing == ["d-1"]

    def test_a_line_without_columns_naming_two_addresses_grounds_neither(self) -> None:
        listed = [
            PriorCall(name="LIST", args={}, output="d-1 to bob@x.com, forwarded from simonne@x.com")
        ]

        missing = ungrounded_targets({"draft_id": "d-1"}, ["send simonne@x.com's"], listed)

        assert missing == ["d-1"]

    def test_every_recipient_in_the_recipients_column_grounds_its_entry(self) -> None:
        listed = [
            PriorCall(name="LIST", args={}, output="d-1 | simonne@x.com, lisa@x.com | invoice")
        ]

        assert ungrounded_targets({"draft_id": "d-1"}, ["send lisa@x.com's"], listed) == []

    def test_addresses_sharing_a_column_with_the_id_are_ambiguous(self) -> None:
        listed = [PriorCall(name="LIST", args={}, output="d-1 bob@x.com, simonne@x.com | note")]

        assert ungrounded_targets({"draft_id": "d-1"}, ["send simonne@x.com's"], listed) == ["d-1"]

    def test_a_columned_line_with_no_address_grounds_nothing(self) -> None:
        listed = [PriorCall(name="LIST", args={}, output="d-1 | invoice | october")]

        assert ungrounded_targets({"draft_id": "d-1"}, ["send simonne@x.com's"], listed) == ["d-1"]

    def test_a_line_without_columns_naming_one_address_still_grounds_nothing(self) -> None:
        """Without columns, 'd-1 Bob, forwarded from simonne@x.com' reads the same as a recipient."""
        listed = [PriorCall(name="LIST", args={}, output="d-1 to simonne@x.com")]

        assert ungrounded_targets({"draft_id": "d-1"}, ["send simonne@x.com's"], listed) == ["d-1"]

    def test_a_recipients_column_without_an_address_leaves_prose_ungrounding(self) -> None:
        """'Bob' names no address, so 'Forwarded from simonne@x.com' must not stand in for it."""
        listed = [
            PriorCall(name="LIST", args={}, output="d-1 | Bob | Forwarded from simonne@x.com")
        ]

        assert ungrounded_targets({"draft_id": "d-1"}, ["send simonne@x.com's"], listed) == ["d-1"]

    def test_an_id_is_matched_whole_never_as_part_of_a_longer_one(self) -> None:
        listed = [
            PriorCall(name="LIST", args={}, output="1. d-10 | simonne@x.com\n2. d-2 | bob@x.com")
        ]

        assert ungrounded_targets({"id": "d-1"}, ["send simonne's"], listed) == ["d-1"]
        assert ungrounded_targets({"id": "d-10"}, ["send simonne's"], listed) == []

    def test_a_record_nested_in_a_draft_is_not_the_drafts_recipient(self) -> None:
        listed = [
            PriorCall(
                name="LIST",
                args={},
                output=(
                    '{"drafts": [{"id": "d-1", "to": "bob@x.com", '
                    '"forwarded": {"from": "simonne@x.com"}}, {"id": "d-2", "to": "lisa@x.com"}]}'
                ),
            )
        ]

        assert ungrounded_targets({"id": "d-1"}, ["send simonne's"], listed) == ["d-1"]

    def test_a_message_quoted_in_a_draft_is_not_the_drafts_recipient(self) -> None:
        listed = [
            PriorCall(
                name="LIST",
                args={},
                output=(
                    '[{"id": "d-1", "to": "bob@x.com", "body": "Forwarded message from '
                    'simonne@x.com"}, {"id": "d-2", "to": "simonne@x.com"}]'
                ),
            )
        ]

        assert ungrounded_targets({"id": "d-1"}, ["send simonne's"], listed) == ["d-1"]
        assert ungrounded_targets({"id": "d-2"}, ["send simonne's"], listed) == []

    def test_an_address_the_user_named_is_matched_whole_not_as_the_tail_of_a_longer_one(
        self,
    ) -> None:
        listed = [
            PriorCall(
                name="LIST",
                args={},
                output='[{"id": "d-1", "to": "ann@x.com"}, {"id": "d-2", "to": "joann@x.com"}]',
            )
        ]

        assert ungrounded_targets({"id": "d-1"}, ["send joann@x.com's"], listed) == ["d-1"]
        assert ungrounded_targets({"id": "d-2"}, ["send joann@x.com's"], listed) == []

    def test_a_wrapped_list_grounds_by_the_record_holding_the_id(self) -> None:
        listed = [
            PriorCall(
                name="LIST",
                args={},
                output=(
                    '{"drafts": [{"id": "d-1", "cc": ["bob@x.com"], "labels": ["DRAFT"]}, '
                    '{"id": "d-2"}]}'
                ),
            )
        ]

        assert ungrounded_targets({"id": "d-1"}, ["send bob's"], listed) == []

    def test_a_json_list_grounds_by_the_record_holding_the_id(self) -> None:
        listed = [
            PriorCall(
                name="LIST",
                args={},
                output=(
                    '[{"id": "d-1", "to": "bob@x.com"}, '
                    '{"id": "d-2", "to": "simonne@intrinsicurlyme.co.za"}]'
                ),
            )
        ]

        assert ungrounded_targets({"id": "d-2"}, ["send simonne's"], listed) == []
        assert ungrounded_targets({"id": "d-1"}, ["send simonne's"], listed) == ["d-1"]


class TestTheTranscriptKeepsEveryRecentUserTurn:
    """The chat window holds the last lines of both speakers: an older user turn must not fall out of it."""

    def _chat(self, *lines: tuple[agent_config.Speaker, str]) -> intent.AssistantTurns:
        return intent.AssistantTurns(
            conversation=tuple(
                agent_config.ConversationLine(speaker=speaker, text=text) for speaker, text in lines
            )
        )

    def test_a_hold_older_than_the_window_still_leads_the_transcript(self) -> None:
        turns = self._chat(
            ("assistant", "Drafted three mails."),
            ("assistant", "Want me to send?"),
            ("user", "send"),
        )

        transcript = turns.transcript(["hold every send until I say so", "send"])

        assert transcript[0] == agent_config.ConversationLine(
            speaker="user", text="hold every send until I say so"
        )
        assert transcript[1:] == list(turns.conversation)

    def test_older_turns_keep_their_order_before_the_window(self) -> None:
        turns = self._chat(("assistant", "Done."), ("user", "send"))

        transcript = turns.transcript(["first", "second", "send"])

        assert [line["text"] for line in transcript] == ["first", "second", "Done.", "send"]

    def test_turns_already_in_the_window_are_not_repeated(self) -> None:
        turns = self._chat(("user", "draft it"), ("assistant", "Drafted."), ("user", "send"))

        assert turns.transcript(["draft it", "send"]) == list(turns.conversation)

    def test_a_hold_kept_ahead_of_the_window_is_not_prepended_twice(self) -> None:
        turns = self._chat(
            ("user", "hold every send until I say so"),
            ("assistant", "Understood."),
            ("user", "send"),
        )

        transcript = turns.transcript(["hold every send until I say so", "send"])

        assert transcript == list(turns.conversation)

    def test_a_chat_that_opens_on_user_only_lines_still_answers_the_latest_reply(self) -> None:
        turns = self._chat(
            ("user", "hold every send until I say so"),
            ("user", "also this"),
            ("assistant", "Want me to send?"),
            ("user", "send"),
        )

        assert turns.answered(["hold every send until I say so", "also this", "send"]) == [
            "Want me to send?"
        ]
