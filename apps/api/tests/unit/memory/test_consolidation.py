"""Unit tests for app.memory.consolidation — what actually lands in a core document.

Postgres, the document writer and the two LLM calls are mocked; the size cap,
the retry, the fact-check and the agenda rendering under test are real.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from fakeredis.aioredis import FakeRedis
import pytest

from app.constants.memory import (
    AGENDA_CATEGORY_PATH,
    AGENDA_INJECTED_ITEM_CAP,
    CONSOLIDATION_FACTS_LIMIT,
    CONSOLIDATION_PENDING_KEY,
    CONSOLIDATION_PENDING_TTL,
    CORE_EXPERIENCE_MIN_IMPORTANCE,
    MemoryDocType,
    MemoryEntityType,
    MemoryKind,
    MemoryShelfLife,
    MemorySourceType,
)
from app.db.repositories.errors import RepositoryError
from app.db.tables.memory import MemoryRecord
from app.memory import consolidation, pg_store
from app.memory.consolidation import _get_user_name, consolidate, render_agenda_document
from app.memory.metrics import MEMORY_JOB_TOTAL
from app.memory.schemas import ExtractedFact, VerifiedDocument
from tests.helpers import captured_wide_event

USER = "user-1"


def make_row(content: str = "sam is vegetarian", importance: float = 0.5) -> MemoryRecord:
    row = MemoryRecord(
        user_id=USER,
        kind=MemoryKind.FACT.value,
        shelf_life=MemoryShelfLife.DURABLE.value,
        content=content,
        category_path="food-preferences",
        source_type=MemorySourceType.CONVERSATION.value,
        importance=importance,
    )
    row.id = uuid.uuid4()
    row.created_at = datetime.now(UTC)
    return row


@pytest.fixture
def boundaries() -> Iterator[MagicMock]:
    """Patch every I/O edge of consolidate()/render_agenda_document()."""
    mocks = MagicMock()
    mocks.rewrite = AsyncMock(return_value="# About\n- something")
    mocks.verify = AsyncMock(return_value=None)
    mocks.update_document = AsyncMock(return_value=None)
    mocks.get_document = AsyncMock(return_value=None)
    mocks.get_facts = AsyncMock(return_value=[make_row()])
    mocks.get_agenda = AsyncMock(return_value=[])
    mocks.get_entities = AsyncMock(return_value=[])
    with (
        patch.multiple(
            pg_store,
            get_document=mocks.get_document,
            get_facts_for_consolidation=mocks.get_facts,
            get_agenda_memories=mocks.get_agenda,
            get_entities_by_type=mocks.get_entities,
        ),
        patch.multiple(
            consolidation,
            rewrite_core_document=mocks.rewrite,
            verify_core_document=mocks.verify,
            update_document=mocks.update_document,
            _get_user_name=AsyncMock(return_value="Sam"),
        ),
    ):
        yield mocks


@pytest.mark.unit
class TestDocumentSizeCap:
    async def test_a_document_within_the_cap_is_written(self, boundaries: MagicMock) -> None:
        await consolidate(USER, [MemoryDocType.USER_MD])

        assert boundaries.update_document.await_args.args[2] == "# About\n- something"

    async def test_an_oversized_document_is_retried_with_a_trim_instruction(
        self, boundaries: MagicMock
    ) -> None:
        from app.constants.memory import CORE_CONTEXT_SECTION_MAX_CHARS

        cap = CORE_CONTEXT_SECTION_MAX_CHARS[MemoryDocType.USER_MD]
        boundaries.rewrite.side_effect = ["x" * (cap + 1), "# Short"]

        await consolidate(USER, [MemoryDocType.USER_MD])

        assert boundaries.rewrite.await_count == 2
        retry_prompt = boundaries.rewrite.await_args.args[1]
        assert str(cap) in retry_prompt
        assert boundaries.update_document.await_args.args[2] == "# Short"

    async def test_a_document_that_stays_oversized_is_rejected(self, boundaries: MagicMock) -> None:
        # The prompt asking nicely was the only enforcement, and production
        # agenda.md reached 4,886 characters against a 2,500 cap.
        from app.constants.memory import CORE_CONTEXT_SECTION_MAX_CHARS

        cap = CORE_CONTEXT_SECTION_MAX_CHARS[MemoryDocType.USER_MD]
        boundaries.rewrite.return_value = "x" * (cap + 1)

        rewritten = await consolidate(USER, [MemoryDocType.USER_MD])

        assert rewritten == []
        # Exactly one retry: a third attempt would double the cost of a model
        # that is simply ignoring the cap.
        assert boundaries.rewrite.await_count == 2
        boundaries.update_document.assert_not_awaited()

    async def test_a_document_of_exactly_the_cap_is_accepted(self, boundaries: MagicMock) -> None:
        from app.constants.memory import CORE_CONTEXT_SECTION_MAX_CHARS

        cap = CORE_CONTEXT_SECTION_MAX_CHARS[MemoryDocType.USER_MD]
        boundaries.rewrite.return_value = "x" * cap

        await consolidate(USER, [MemoryDocType.USER_MD])

        assert boundaries.rewrite.await_count == 1
        assert boundaries.update_document.await_args.args[2] == "x" * cap

    async def test_the_retry_names_the_cap_and_forbids_truncation(
        self, boundaries: MagicMock
    ) -> None:
        from app.constants.memory import CORE_CONTEXT_SECTION_MAX_CHARS

        cap = CORE_CONTEXT_SECTION_MAX_CHARS[MemoryDocType.USER_MD]
        oversized = "x" * (cap + 1)
        boundaries.rewrite.side_effect = [oversized, "# Short"]

        await consolidate(USER, [MemoryDocType.USER_MD])

        first_human, retry_human = (call.args[1] for call in boundaries.rewrite.await_args_list)
        assert retry_human == (
            f"{first_human}\n\n## Your previous attempt was too long\n"
            f"It was {len(oversized)} characters against a hard cap of "
            f"{cap}. Rewrite it under the cap by dropping "
            "the least important bullets. Do not truncate mid-sentence, and do "
            "not drop a section heading."
        )

    async def test_every_over_cap_attempt_is_reported_with_its_number(
        self, boundaries: MagicMock
    ) -> None:
        from app.constants.memory import CORE_CONTEXT_SECTION_MAX_CHARS

        cap = CORE_CONTEXT_SECTION_MAX_CHARS[MemoryDocType.USER_MD]
        oversized = "x" * (cap + 1)
        boundaries.rewrite.return_value = oversized

        async with captured_wide_event() as event:
            await consolidation._rewrite_within_cap(
                USER, MemoryDocType.USER_MD, "previous", ["## facts"], user_name="Sam"
            )

        assert event["warnings"] == [
            {
                "msg": "memory_consolidation_doc_over_cap",
                "user_id": USER,
                "doc_type": "user_md",
                "error_type": "document_over_cap",
                "chars": len(oversized),
                "cap": cap,
                "attempt": attempt,
            }
            for attempt in (1, 2)
        ]


@pytest.mark.unit
class TestRewriteWithinCapInputs:
    async def test_the_rewrite_is_given_the_doc_prompt_the_inputs_and_the_owner(
        self, boundaries: MagicMock
    ) -> None:
        await consolidation._rewrite_within_cap(
            USER, MemoryDocType.MEMORY_MD, "previous", ["## facts"], user_name="Sam"
        )

        call = boundaries.rewrite.await_args
        assert call.args == (
            consolidation._system_prompt(MemoryDocType.MEMORY_MD),
            consolidation._format_inputs("previous", ["## facts"], user_name="Sam"),
        )
        assert call.kwargs == {"user_id": USER}

    async def test_an_empty_rewrite_is_rejected_rather_than_written(
        self, boundaries: MagicMock
    ) -> None:
        # Whitespace is not a document: writing it would replace a good page
        # with a blank one on every subsequent turn.
        boundaries.rewrite.return_value = "   \n  "

        assert (
            await consolidation._rewrite_within_cap(
                USER, MemoryDocType.USER_MD, "previous", ["## facts"], user_name="Sam"
            )
            is None
        )

    async def test_a_missing_rewrite_is_rejected_rather_than_written(
        self, boundaries: MagicMock
    ) -> None:
        boundaries.rewrite.return_value = None

        assert (
            await consolidation._rewrite_within_cap(
                USER, MemoryDocType.USER_MD, "previous", ["## facts"], user_name="Sam"
            )
            is None
        )

    async def test_a_failed_rewrite_is_reported_on_the_wide_event(
        self, boundaries: MagicMock
    ) -> None:
        boundaries.rewrite.return_value = None

        async with captured_wide_event() as event:
            await consolidation._rewrite_within_cap(
                USER, MemoryDocType.PEOPLE_MD, "previous", ["## facts"], user_name="Sam"
            )

        assert event["warnings"] == [
            {
                "msg": "memory_consolidation_doc_failed",
                "user_id": USER,
                "doc_type": "people_md",
                "error_type": "llm_returned_empty",
            }
        ]


@pytest.mark.unit
class TestVerificationPass:
    async def test_an_unsupported_line_is_struck_before_the_document_lands(
        self, boundaries: MagicMock
    ) -> None:
        boundaries.rewrite.return_value = (
            "# About\n- Sam is vegetarian\n- Partner: Khyal Shetal (anniversary Oct 19, 2026)"
        )
        boundaries.verify.return_value = VerifiedDocument(
            content="# About\n- Sam is vegetarian",
            struck=["- Partner: Khyal Shetal (anniversary Oct 19, 2026)"],
        )

        await consolidate(USER, [MemoryDocType.USER_MD])

        assert boundaries.update_document.await_args.args[2] == "# About\n- Sam is vegetarian"

    @pytest.mark.regression
    async def test_a_struck_line_is_removed_even_when_the_model_left_it_in(
        self, boundaries: MagicMock
    ) -> None:
        """The strike list is the verdict — a desync let "Khyal Shetal" survive production verification."""
        corrupted = "- Partner: Khyal Shetal (anniversary Oct 19, 2026)"
        boundaries.rewrite.return_value = f"# About\n- Sam is vegetarian\n{corrupted}"
        boundaries.verify.return_value = VerifiedDocument(
            content=f"# About\n- Sam is vegetarian\n{corrupted}",
            struck=[corrupted],
        )

        await consolidate(USER, [MemoryDocType.USER_MD])

        landed = boundaries.update_document.await_args.args[2]
        assert corrupted not in landed
        assert "- Sam is vegetarian" in landed

    async def test_a_heading_is_never_removed_even_if_marked_struck(
        self, boundaries: MagicMock
    ) -> None:
        """Headings are structure, not claims — a struck heading is a model error enforcement must not amplify."""
        boundaries.rewrite.return_value = "# About\n## Identity\n- a supported line"
        boundaries.verify.return_value = VerifiedDocument(
            content="# About\n## Identity\n- a supported line",
            struck=["## Identity"],
        )

        await consolidate(USER, [MemoryDocType.USER_MD])

        assert "## Identity" in boundaries.update_document.await_args.args[2]

    async def test_an_indented_heading_survives_a_struck_verdict(
        self, boundaries: MagicMock
    ) -> None:
        """The heading guard reads past indentation, so an indented struck heading stays, indentation intact."""
        doc = "# About\n  ## Identity\n- a supported line"
        boundaries.rewrite.return_value = doc
        boundaries.verify.return_value = VerifiedDocument(content=doc, struck=["## Identity"])

        await consolidate(USER, [MemoryDocType.USER_MD])

        assert "  ## Identity" in boundaries.update_document.await_args.args[2]

    async def test_the_source_facts_are_what_the_check_is_given(
        self, boundaries: MagicMock
    ) -> None:
        boundaries.get_facts.return_value = [make_row("sam is vegetarian")]
        boundaries.verify.return_value = VerifiedDocument(content="# About", struck=[])

        await consolidate(USER, [MemoryDocType.USER_MD])

        assert boundaries.verify.await_args.args[1] == ["sam is vegetarian"]

    async def test_the_check_is_given_the_document_and_the_owner(
        self, boundaries: MagicMock
    ) -> None:
        boundaries.verify.return_value = VerifiedDocument(content="# About", struck=[])

        await consolidation._strike_unsupported(
            USER, MemoryDocType.USER_MD, "# About\n- a line", [make_row("sam is vegetarian")]
        )

        call = boundaries.verify.await_args
        assert call.args == ("# About\n- a line", ["sam is vegetarian"])
        assert call.kwargs == {"user_id": USER}

    async def test_a_failed_check_keeps_the_unverified_document(
        self, boundaries: MagicMock
    ) -> None:
        boundaries.verify.return_value = None

        await consolidate(USER, [MemoryDocType.USER_MD])

        assert boundaries.update_document.await_args.args[2] == "# About\n- something"

    async def test_a_failed_check_is_reported_on_the_wide_event(
        self, boundaries: MagicMock
    ) -> None:
        boundaries.verify.return_value = None

        async with captured_wide_event() as event:
            await consolidation._strike_unsupported(
                USER, MemoryDocType.MEMORY_MD, "# About", [make_row()]
            )

        assert event["warnings"] == [
            {
                "msg": "memory_consolidation_verification_failed",
                "user_id": USER,
                "doc_type": "memory_md",
                "error_type": "llm_returned_empty",
            }
        ]

    async def test_struck_lines_are_reported_on_the_wide_event(self, boundaries: MagicMock) -> None:
        boundaries.verify.return_value = VerifiedDocument(
            content="# About", struck=["- a lie", "- another lie"]
        )

        async with captured_wide_event() as event:
            await consolidation._strike_unsupported(
                USER, MemoryDocType.PEOPLE_MD, "# About\n- a lie\n- another lie", [make_row()]
            )

        assert event["warnings"] == [
            {
                "msg": "memory_consolidation_struck_unsupported",
                "user_id": USER,
                "doc_type": "people_md",
                "error_type": "unsupported_document_lines",
                "struck_count": 2,
            }
        ]

    async def test_a_placeholder_answer_does_not_replace_the_document(
        self, boundaries: MagicMock
    ) -> None:
        """Production: placeholder '## Document\\n...' overwrote a 3,077-char user.md, leaving 31 chars."""
        profile = "# About the user\n" + "\n".join(f"- fact number {i}" for i in range(80))
        boundaries.verify.return_value = VerifiedDocument(
            content="## Document\n...document body...", struck=[]
        )

        kept = await consolidation._strike_unsupported(
            USER, MemoryDocType.USER_MD, profile, [make_row()]
        )

        assert kept == profile

    async def test_an_unexplained_shrink_is_reported_on_the_wide_event(
        self, boundaries: MagicMock
    ) -> None:
        profile = "# About\n" + "\n".join(f"- fact number {i}" for i in range(80))
        boundaries.verify.return_value = VerifiedDocument(content="## Document", struck=[])

        async with captured_wide_event() as event:
            await consolidation._strike_unsupported(
                USER, MemoryDocType.USER_MD, profile, [make_row()]
            )

        assert event["warnings"] == [
            {
                "msg": "memory_consolidation_verification_failed",
                "user_id": USER,
                "doc_type": "user_md",
                "error_type": "unexplained_document_shrink",
                "lost_chars": len(profile) - len("## Document"),
                "explained_chars": int(len(profile) * consolidation._SHRINK_TOLERANCE),
                "struck_count": 0,
            }
        ]

    async def test_a_shrink_the_struck_lines_account_for_is_accepted(
        self, boundaries: MagicMock
    ) -> None:
        # The loss here IS the struck lines, which is the verifier doing its job.
        lie = "- " + "a lie that runs on for a while " * 12
        document = f"# About\n{lie}\n- something true"
        boundaries.verify.return_value = VerifiedDocument(
            content="# About\n- something true", struck=[lie]
        )

        kept = await consolidation._strike_unsupported(
            USER, MemoryDocType.USER_MD, document, [make_row()]
        )

        assert kept == "# About\n- something true"

    async def test_a_stub_is_refused_even_when_it_claims_to_have_struck_something(
        self, boundaries: MagicMock
    ) -> None:
        profile = "# About\n" + "\n".join(f"- fact number {i}" for i in range(80))
        boundaries.verify.return_value = VerifiedDocument(
            content="## Document", struck=["- fact number 1"]
        )

        kept = await consolidation._strike_unsupported(
            USER, MemoryDocType.USER_MD, profile, [make_row()]
        )

        assert kept == profile

    async def test_the_profile_that_was_actually_destroyed_is_refused(
        self, boundaries: MagicMock
    ) -> None:
        """Production: 6a7a69f9's 168-char user.md became 30 chars — tolerance is proportional, not flat 200."""
        profile = (
            "# About the user\n## Identity\n- Gonzalo Blasco\n- GAIA account on the free "
            "plan (daily usage limit). (as of 2026-08-13)\n\n## Work & projects\n\n"
            "## Life & places\n\n## Routines"
        )
        assert len(profile) == 168
        boundaries.verify.return_value = VerifiedDocument(
            content="Let me process what's new from", struck=[]
        )

        kept = await consolidation._strike_unsupported(
            USER, MemoryDocType.USER_MD, profile, [make_row()]
        )

        assert kept == profile

    async def test_a_loss_within_the_tolerance_is_still_accepted(
        self, boundaries: MagicMock
    ) -> None:
        # The tolerance covers whitespace the verifier tidies while striking
        # nothing, so a loss of exactly that much is accepted.
        document = "#" + "x" * 999
        tolerance = int(len(document) * consolidation._SHRINK_TOLERANCE)
        boundaries.verify.return_value = VerifiedDocument(
            content="#" + "x" * (999 - tolerance), struck=[]
        )

        kept = await consolidation._strike_unsupported(
            USER, MemoryDocType.USER_MD, document, [make_row()]
        )

        assert kept == "#" + "x" * (999 - tolerance)

    async def test_one_character_past_the_tolerance_is_refused(self, boundaries: MagicMock) -> None:
        document = "#" + "x" * 999
        tolerance = int(len(document) * consolidation._SHRINK_TOLERANCE)
        boundaries.verify.return_value = VerifiedDocument(
            content="#" + "x" * (999 - tolerance - 1), struck=[]
        )

        kept = await consolidation._strike_unsupported(
            USER, MemoryDocType.USER_MD, document, [make_row()]
        )

        assert kept == document

    async def test_a_short_document_gets_the_floor_not_a_pittance(
        self, boundaries: MagicMock
    ) -> None:
        # 5% of a 40-character document is 2 characters, too tight for ordinary
        # whitespace tidying, so a floor applies.
        document = "# About the user\n- one"
        floor = consolidation._MIN_SHRINK_TOLERANCE_CHARS
        assert int(len(document) * consolidation._SHRINK_TOLERANCE) < floor
        kept_text = document[: len(document) - floor]
        assert kept_text == kept_text.strip(), "fixture must not end in whitespace"
        boundaries.verify.return_value = VerifiedDocument(content=kept_text, struck=[])

        kept = await consolidation._strike_unsupported(
            USER, MemoryDocType.USER_MD, document, [make_row()]
        )

        assert kept == kept_text

    async def test_a_struck_line_buys_exactly_its_own_length_and_newline(
        self, boundaries: MagicMock
    ) -> None:
        """At the exact boundary, lost == explained + tolerance is accepted; desync has its own regression test."""
        line = "- " + "y" * 60
        document = f"# About\n{line}\n" + "x" * 900
        without = ("# About\n" + "x" * 900).strip()
        tolerance = int(len(document.strip()) * consolidation._SHRINK_TOLERANCE)
        model_copy = without[: len(without) - tolerance]
        boundaries.verify.return_value = VerifiedDocument(content=model_copy, struck=[line])

        kept = await consolidation._strike_unsupported(
            USER, MemoryDocType.USER_MD, document, [make_row()]
        )

        assert kept == model_copy

    async def test_one_character_past_a_struck_lines_budget_is_refused(
        self, boundaries: MagicMock
    ) -> None:
        line = "- " + "y" * 60
        document = f"# About\n{line}\n" + "x" * 900
        tolerance = int(len(document.strip()) * consolidation._SHRINK_TOLERANCE)
        budget = len(line) + 1 + tolerance
        boundaries.verify.return_value = VerifiedDocument(
            content=document.strip()[: len(document.strip()) - budget - 1], struck=[line]
        )

        kept = await consolidation._strike_unsupported(
            USER, MemoryDocType.USER_MD, document, [make_row()]
        )

        assert kept == document

    async def test_a_line_the_document_never_had_buys_nothing(self, boundaries: MagicMock) -> None:
        """A model could otherwise claim unlimited budget by inventing struck lines it never removed."""
        document = "# About\n" + "x" * 900
        invented = "- " + "z" * 400
        boundaries.verify.return_value = VerifiedDocument(
            content="# About\n" + "x" * 400, struck=[invented]
        )

        kept = await consolidation._strike_unsupported(
            USER, MemoryDocType.USER_MD, document, [make_row()]
        )

        assert kept == document

    async def test_a_document_with_no_source_facts_skips_the_check(
        self, boundaries: MagicMock
    ) -> None:
        kept = await consolidation._strike_unsupported(USER, MemoryDocType.USER_MD, "# About", [])

        assert kept == "# About"
        boundaries.verify.assert_not_awaited()


@pytest.mark.unit
class TestConsolidationInputs:
    async def test_only_durable_facts_reach_a_document(self, boundaries: MagicMock) -> None:
        # A value that was only true as of a moment must never be consolidated
        # into a document injected on every turn.
        await consolidate(USER, [MemoryDocType.USER_MD])

        assert boundaries.get_facts.await_args.kwargs["shelf_life"] == (
            MemoryShelfLife.DURABLE.value
        )

    async def test_the_agenda_is_never_consolidated_by_an_llm(self, boundaries: MagicMock) -> None:
        rewritten = await consolidate(USER, [MemoryDocType.AGENDA_MD])

        assert rewritten == []
        boundaries.rewrite.assert_not_awaited()

    async def test_the_agenda_does_not_stop_the_documents_after_it(
        self, boundaries: MagicMock
    ) -> None:
        rewritten = await consolidate(USER, [MemoryDocType.AGENDA_MD, MemoryDocType.USER_MD])

        assert rewritten == [MemoryDocType.USER_MD]

    async def test_no_doc_types_rewrites_every_llm_written_document(
        self, boundaries: MagicMock
    ) -> None:
        rewritten = await consolidate(USER)

        assert rewritten == [
            MemoryDocType.USER_MD,
            MemoryDocType.MEMORY_MD,
            MemoryDocType.PEOPLE_MD,
        ]

    async def test_user_md_is_written_from_the_whole_fact_corpus(
        self, boundaries: MagicMock
    ) -> None:
        # user.md is the general-life document: every folder feeds it, so it is
        # the one document read without a category filter.
        await consolidate(USER, [MemoryDocType.USER_MD])

        call = boundaries.get_facts.await_args
        assert call.args == (USER,)
        assert call.kwargs == {
            "category_prefixes": None,
            "shelf_life": MemoryShelfLife.DURABLE.value,
            "limit": CONSOLIDATION_FACTS_LIMIT,
        }

    async def test_a_scoped_document_reads_only_the_folders_that_feed_it(
        self, boundaries: MagicMock
    ) -> None:
        await consolidate(USER, [MemoryDocType.MEMORY_MD])

        assert boundaries.get_facts.await_args.kwargs["category_prefixes"] == [
            "preferences",
            "food-preferences",
            "communication",
            "conventions",
        ]

    async def test_the_entity_register_is_appended_for_people_md(
        self, boundaries: MagicMock
    ) -> None:
        boundaries.get_entities.return_value = [SimpleNamespace(name="Khyati Sheth")]

        await consolidate(USER, [MemoryDocType.PEOPLE_MD])

        assert boundaries.get_entities.await_args.args == (USER, MemoryEntityType.PERSON.value)
        assert (
            "## Known people (entity register)\n- Khyati Sheth"
            in boundaries.rewrite.await_args.args[1]
        )

    async def test_the_facts_corpus_reaches_the_prompt(self, boundaries: MagicMock) -> None:
        row = make_row("sam is vegetarian")
        boundaries.get_facts.return_value = [row]

        await consolidate(USER, [MemoryDocType.USER_MD])

        assert boundaries.rewrite.await_args.args[1].endswith(
            "## Every fact this document is written from\n"
            f"- sam is vegetarian (stored {row.created_at:%Y-%m-%d})"
        )

    async def test_the_owner_is_named_in_the_prompt_the_model_receives(
        self, boundaries: MagicMock
    ) -> None:
        # people.md tells the user apart from the people in it, while keeping the
        # system prompt cross-user cacheable: the owner and date ride the human turn.
        await consolidate(USER, [MemoryDocType.PEOPLE_MD])

        system_prompt, human = boundaries.rewrite.await_args.args
        assert system_prompt == consolidation._system_prompt(MemoryDocType.PEOPLE_MD)
        assert "Sam" not in system_prompt
        assert human.startswith("The user is Sam. Today is ")

    async def test_every_write_is_scoped_to_its_owner_and_document(
        self, boundaries: MagicMock
    ) -> None:
        await consolidate(USER, [MemoryDocType.USER_MD])

        assert boundaries.update_document.await_args.args == (
            USER,
            MemoryDocType.USER_MD,
            "# About\n- something",
        )
        assert boundaries.rewrite.await_args.kwargs == {"user_id": USER}
        assert boundaries.verify.await_args.kwargs == {"user_id": USER}


@pytest.mark.unit
class TestConsolidationOutcomes:
    async def test_a_rewritten_document_is_reported_as_rewritten(
        self, boundaries: MagicMock
    ) -> None:
        async with captured_wide_event() as event:
            await consolidate(USER, [MemoryDocType.USER_MD])

        assert event["memory"]["outcomes"] == {"user_md": "rewritten"}
        assert event["memory"]["success"] is True

    async def test_a_failed_rewrite_is_reported_as_failed(self, boundaries: MagicMock) -> None:
        boundaries.rewrite.return_value = None

        async with captured_wide_event() as event:
            await consolidate(USER, [MemoryDocType.USER_MD])

        assert event["memory"]["outcomes"] == {"user_md": "failed"}
        assert event["memory"]["success"] is False

    async def test_a_document_with_nothing_to_write_from_is_reported_as_skipped(
        self, boundaries: MagicMock
    ) -> None:
        boundaries.get_facts.return_value = []

        async with captured_wide_event() as event:
            rewritten = await consolidate(USER, [MemoryDocType.USER_MD])

        assert rewritten == []
        assert event["memory"]["outcomes"] == {"user_md": "skipped"}
        boundaries.rewrite.assert_not_awaited()


@pytest.mark.unit
class TestRenderAgendaDocument:
    async def test_live_agenda_rows_become_the_document(self, boundaries: MagicMock) -> None:
        boundaries.get_agenda.return_value = [
            make_row("ship the billing migration"),
            make_row("file the tax return by March 3"),
        ]

        await render_agenda_document(USER)

        doc_type, content = boundaries.update_document.await_args.args[1:3]
        assert doc_type is MemoryDocType.AGENDA_MD
        assert "- ship the billing migration" in content
        assert "- file the tax return by March 3" in content

    async def test_the_injected_item_cap_is_what_bounds_the_page(
        self, boundaries: MagicMock
    ) -> None:
        await render_agenda_document(USER)

        call = boundaries.get_agenda.await_args
        assert call.args == (USER,)
        assert call.kwargs == {"limit": AGENDA_INJECTED_ITEM_CAP}

    async def test_the_page_is_one_heading_and_one_line_per_row(
        self, boundaries: MagicMock
    ) -> None:
        boundaries.get_agenda.return_value = [
            make_row("ship the billing migration"),
            make_row("file the tax return by March 3"),
        ]

        await render_agenda_document(USER)

        assert boundaries.update_document.await_args.args == (
            USER,
            MemoryDocType.AGENDA_MD,
            "# Current agenda\n- ship the billing migration\n- file the tax return by March 3",
        )

    async def test_an_empty_agenda_still_writes_a_page(self, boundaries: MagicMock) -> None:
        # A user who closed their last loop must end up with an empty agenda,
        # not the previous version left standing.
        await render_agenda_document(USER)

        content = boundaries.update_document.await_args.args[2]
        assert content == "# Current agenda\n- (nothing open)"


@pytest.mark.unit
class TestInferDocTypes:
    @staticmethod
    def _fact(
        category_path: str, shelf_life: MemoryShelfLife = MemoryShelfLife.DURABLE
    ) -> ExtractedFact:
        return ExtractedFact(
            content="owes the user a draft",
            kind=MemoryKind.FACT,
            shelf_life=shelf_life,
            category_path=category_path,
            importance=0.5,
        )

    @pytest.mark.parametrize(
        ("importance", "feeds"),
        [(CORE_EXPERIENCE_MIN_IMPORTANCE - 0.01, False), (CORE_EXPERIENCE_MIN_IMPORTANCE, True)],
    )
    def test_only_a_defining_experience_rewrites_the_notes(
        self, importance: float, feeds: bool
    ) -> None:
        event = self._fact("life").model_copy(
            update={"kind": MemoryKind.EXPERIENCE, "importance": importance}
        )
        assert bool(consolidation.infer_doc_types([event])) is feeds

    def test_an_agenda_fact_feeds_no_consolidated_document(self) -> None:
        assert (
            consolidation.infer_doc_types([self._fact(AGENDA_CATEGORY_PATH, MemoryShelfLife.TASK)])
            == set()
        )

    def test_a_task_never_reaches_a_document_even_from_a_mapped_folder(self) -> None:
        # A commitment is an agenda row, not a line in an always-injected page.
        assert consolidation.infer_doc_types([self._fact("work", MemoryShelfLife.TASK)]) == set()

    def test_a_fact_that_feeds_nothing_does_not_hide_the_ones_after_it(self) -> None:
        minor = self._fact("work")
        minor.kind, minor.importance = MemoryKind.EXPERIENCE, 0.0
        task = self._fact("work", MemoryShelfLife.TASK)

        found = consolidation.infer_doc_types([task, minor, self._fact("preferences")])

        assert found == {MemoryDocType.MEMORY_MD}

    def test_a_durable_fact_feeds_the_documents_its_folder_maps_to(self) -> None:
        assert consolidation.infer_doc_types([self._fact("relationships")]) == {
            MemoryDocType.PEOPLE_MD,
            MemoryDocType.USER_MD,
        }

    def test_a_preference_feeds_memory_md_only(self) -> None:
        assert consolidation.infer_doc_types([self._fact("preferences")]) == {
            MemoryDocType.MEMORY_MD
        }

    def test_an_unmapped_folder_falls_back_to_user_md(self) -> None:
        assert consolidation.infer_doc_types([self._fact("hobbies/climbing")]) == {
            MemoryDocType.USER_MD
        }

    def test_only_the_top_folder_decides(self) -> None:
        assert consolidation.infer_doc_types([self._fact("preferences/food/spice")]) == {
            MemoryDocType.MEMORY_MD
        }


@pytest.mark.unit
class TestFormatInputs:
    def test_the_previous_version_is_labelled_as_outranked_by_the_facts(self) -> None:
        assert consolidation._format_inputs(
            "prev",
            ["## A", "## B"],
            user_name="Sam",
            current_date=datetime(2026, 12, 26, tzinfo=UTC),
        ) == (
            "The user is Sam. Today is Saturday, 26 December 2026.\n\n"
            "## Previous version of the document (a draft outranked by the facts below)\n"
            "prev\n\n## A\n\n## B"
        )

    def test_a_first_rewrite_says_so_rather_than_leaving_a_blank(self) -> None:
        assert consolidation._format_inputs(
            "   ", [], current_date=datetime(2026, 12, 26, tzinfo=UTC)
        ) == (
            "The user is the user. Today is Saturday, 26 December 2026.\n\n"
            "## Previous version of the document (a draft outranked by the facts below)\n"
            "(no previous version)\n\n(no facts)"
        )


PENDING_KEY = CONSOLIDATION_PENDING_KEY.format(user_id=USER)


@pytest.fixture
def released_debounce(monkeypatch: pytest.MonkeyPatch) -> asyncio.Event:
    """Hold the debounce window open until the test sets the returned event."""
    release = asyncio.Event()
    monkeypatch.setattr(consolidation, "_debounce_wait", release.wait)
    return release


@pytest.mark.unit
class TestDebouncedScheduling:
    async def test_ingestions_inside_the_window_cost_one_merged_consolidation(
        self, fake_redis: FakeRedis, released_debounce: asyncio.Event
    ) -> None:
        with patch.object(consolidation, "consolidate", AsyncMock(return_value=[])) as run:
            await consolidation.schedule_consolidation(USER, {MemoryDocType.USER_MD})
            await consolidation.schedule_consolidation(USER, {MemoryDocType.PEOPLE_MD})
            await consolidation.schedule_consolidation(USER, {MemoryDocType.USER_MD})
            pending = json.loads(await fake_redis.get(PENDING_KEY))
            ttl = await fake_redis.ttl(PENDING_KEY)
            released_debounce.set()
            await consolidation._waiters[USER]

        assert pending == {"doc_types": ["people_md", "user_md"]}
        assert CONSOLIDATION_PENDING_TTL - 5 <= ttl <= CONSOLIDATION_PENDING_TTL
        run.assert_awaited_once_with(USER, [MemoryDocType.PEOPLE_MD, MemoryDocType.USER_MD])
        assert await fake_redis.exists(PENDING_KEY) == 0
        assert USER not in consolidation._waiters

    async def test_a_pending_set_cleared_before_the_window_ends_consolidates_nothing(
        self, fake_redis: FakeRedis, released_debounce: asyncio.Event
    ) -> None:
        with patch.object(consolidation, "consolidate", AsyncMock(return_value=[])) as run:
            await consolidation.schedule_consolidation(USER, {MemoryDocType.MEMORY_MD})
            waiter = consolidation._waiters[USER]
            await fake_redis.delete(PENDING_KEY)
            released_debounce.set()
            await waiter

        run.assert_not_awaited()

    async def test_a_pending_set_that_names_no_document_consolidates_nothing(
        self, fake_redis: FakeRedis
    ) -> None:
        await fake_redis.set(PENDING_KEY, json.dumps({"other": 1}))
        with patch.object(consolidation, "consolidate", AsyncMock(return_value=[])) as run:
            await consolidation.consolidate_pending(USER)

        run.assert_not_awaited()

    async def test_a_rewrite_that_fails_is_counted_as_one(self, fake_redis: FakeRedis) -> None:
        failed = MEMORY_JOB_TOTAL.labels("consolidate", "failed")
        before = failed._value.get()
        await fake_redis.set(PENDING_KEY, json.dumps({"doc_types": ["user_md"]}))
        with (
            patch.object(consolidation, "consolidate", AsyncMock(side_effect=OSError("down"))),
            pytest.raises(OSError, match="down"),
        ):
            await consolidation.consolidate_pending(USER)

        assert failed._value.get() == before + 1


@pytest.mark.unit
class TestUserNameLookup:
    async def test_a_database_failure_falls_back_to_the_generic_name_and_is_logged(self) -> None:
        async with captured_wide_event() as event:
            with patch(
                "app.memory.consolidation.user_repository.get",
                AsyncMock(side_effect=RepositoryError("timeout")),
            ):
                assert await _get_user_name(USER) == "the user"
        assert event["warnings"] == [
            {
                "msg": "memory_consolidation_user_name_unavailable",
                "user_id": USER,
                "error": "timeout",
                "error_type": "RepositoryError",
            }
        ]

    async def test_an_id_the_store_cannot_read_falls_back_to_the_generic_name(self) -> None:
        with patch(
            "app.memory.consolidation.user_repository.get",
            AsyncMock(side_effect=ValueError("not a database id")),
        ):
            assert await _get_user_name(USER) == "the user"
