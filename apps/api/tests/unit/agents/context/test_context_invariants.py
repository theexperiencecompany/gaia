"""The rules the whole context design exists to protect.

Each of these was, until now, defended only by a comment — and every comment
here documents a real incident. A comment cannot fail CI, which is why the
regressions kept coming back. These are the same rules as executable assertions,
and they hold across every tier.
"""

from contextlib import AbstractContextManager
from dataclasses import replace
from datetime import date, time
from itertools import takewhile
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
import pytest
from tests._harness.context_chain import (
    FIXED_NOW,
    ContextSeed,
    HarnessUser,
    bound_for,
    effective_context,
    message_in_slot,
    slots_of,
    text_of,
)
from tests._harness.context_sources import (
    ContextSources,
    fake_context_sources,
    knowledge,
    memory,
)
from tests.helpers import captured_wide_event

from app.agents.context.assemble import assemble_context
from app.agents.context.section_context import SectionContext
from app.agents.context.sections import SECTIONS, SectionId
from app.agents.context.slots import (
    DYNAMIC_CONTEXT_MARKER,
    LEADING_SLOTS,
    LEGACY_DYNAMIC_MARKER,
    MEMORY_RECALL_MARKER,
    SECTION_DEDUPE_MARKER,
    SECTION_DIGEST_MARKER,
    PromptSlot,
    is_gaia_authored_note,
    slot_of,
)
from app.agents.context.text import SECTION_CLIPPED_MARKER
from app.agents.context.tiers import AgentTier
from app.constants.llm import LLMProviderName
from app.constants.log_tags import LogTag
from app.db.vector.memory_chats import ChatPassage
from app.models.chat_models import ConversationSource

RICH_SOURCES = ContextSources(
    core_memory="- Prefers short answers.",
    memories=[memory("Ships on Fridays", mentioned="2026-02-01")],
    said=[ChatPassage(("old", date(2026, 3, 4)), time(9), 0, "I ship from Lisbon")],
    gaia_knowledge=[knowledge("GAIA can run scheduled workflows.")],
    tracked_todos="Tracked: ship the context refactor",
    skills="## Available skills\n- inbox-triage",
    connected_integrations=[{"id": "gmail", "name": "Gmail"}],
    global_instructions="Reply in plain English.",
    workflow_integrations_hint="# Connected integrations\nGmail (`gmail`)",
)

#: A checkpointed thread's worth of a prior turn, carrying an earlier copy of every
#: slot a turn writes, plus a background report older code wrote as a system message.
STALE_THREAD: list[AnyMessage] = [
    SystemMessage(content="stale static"),
    SystemMessage(content="stale dynamic", additional_kwargs={"dynamic_context": True}),
    SystemMessage(content="stale recall", additional_kwargs={"memory_recall": True}),
    HumanMessage(content="an earlier question"),
    HumanMessage(content="stale clock", additional_kwargs={"time_context": True}),
    AIMessage(content="an earlier answer"),
    SystemMessage(content="stale bg", name="background_executor"),
]


@pytest.mark.unit
class TestTheThreadIsSentAsWritten:
    """Every call must begin with the previous one, so only the leading slots move.

    The same on every provider: an earlier turn's recall, clock and reports stay
    where that turn wrote them, and this turn's follow the earlier answer.
    """

    @pytest.mark.parametrize(
        "provider", [LLMProviderName.OPENAI, LLMProviderName.OPENROUTER, LLMProviderName.GEMINI]
    )
    @pytest.mark.parametrize("tier", list(AgentTier))
    async def test_an_earlier_turn_keeps_its_place_and_this_turn_follows_it(
        self, tier: AgentTier, provider: LLMProviderName
    ) -> None:
        messages = await effective_context(
            tier,
            ContextSeed(
                sources=RICH_SOURCES,
                prior_messages=list(STALE_THREAD),
                configurable_overrides=bound_for(provider),
            ),
        )

        texts = [text_of(m) for m in messages]
        earlier_turn = ["stale recall", "an earlier question", "stale clock", "an earlier answer"]
        positions = [texts.index(text) for text in earlier_turn]
        assert positions == sorted(positions)
        assert texts.index("stale bg") == positions[-1] + 1
        this_turn = [i for i, m in enumerate(messages) if slot_of(m) is PromptSlot.MEMORY_RECALL]
        assert this_turn[-1] > texts.index("stale bg")

    @pytest.mark.parametrize("tier", list(AgentTier))
    async def test_the_leading_slots_lead_once_each_with_their_latest_copy(
        self, tier: AgentTier
    ) -> None:
        messages = await effective_context(
            tier, ContextSeed(sources=RICH_SOURCES, prior_messages=list(STALE_THREAD))
        )

        slots = slots_of(messages)
        lead = sum(1 for _ in takewhile(lambda slot: slot in LEADING_SLOTS, slots))
        assert slots[:lead] == [PromptSlot.STATIC, PromptSlot.DYNAMIC_STABLE]
        assert LEADING_SLOTS.isdisjoint(slots[lead:])
        assert not any(text_of(m).startswith("stale ") for m in messages[:lead])


@pytest.mark.unit
class TestStaticPromptIsUserIndependent:
    """The static prefix is byte-identical across users, so the first user of the day warms the cache for everyone after them."""

    @pytest.mark.parametrize("tier", list(AgentTier))
    async def test_two_users_share_a_byte_identical_static_prompt(self, tier: AgentTier) -> None:
        ada = HarnessUser(user_id="user-alpha", name="Ada", timezone="Asia/Kolkata")
        grace = HarnessUser(user_id="user-beta", name="Grace", timezone="America/New_York")

        for_ada = await effective_context(tier, ContextSeed(user=ada, sources=RICH_SOURCES))
        for_grace = await effective_context(tier, ContextSeed(user=grace, sources=RICH_SOURCES))

        assert text_of(message_in_slot(for_ada, PromptSlot.STATIC)) == text_of(
            message_in_slot(for_grace, PromptSlot.STATIC)
        )

    @pytest.mark.parametrize("tier", list(AgentTier))
    async def test_static_prompt_holds_no_per_user_bytes(self, tier: AgentTier) -> None:
        # Values chosen so none can appear as a substring of ordinary prompt
        # prose — "Ada" matches "Adaptation" and would fail for the wrong reason.
        user = HarnessUser(
            name="Zylphara",
            user_id="user-qxv71",
            email="zylphara@example.invalid",
            timezone="Asia/Kolkata",
        )
        messages = await effective_context(tier, ContextSeed(user=user, sources=RICH_SOURCES))

        static = text_of(message_in_slot(messages, PromptSlot.STATIC))
        for leak in (user.name, user.user_id, user.timezone, user.email):
            assert leak not in static, f"{leak!r} leaked into the shared static prompt"

    @pytest.mark.parametrize("tier", list(AgentTier))
    async def test_identity_is_carried_outside_the_static_prompt(self, tier: AgentTier) -> None:
        user = HarnessUser(name="Zylphara", timezone="Asia/Kolkata")
        messages = await effective_context(tier, ContextSeed(user=user, sources=RICH_SOURCES))

        carried = " ".join(
            text_of(m) for m in messages if m.type == "system" and m.content != messages[0].content
        )
        assert user.name in carried
        assert user.timezone in carried


@pytest.mark.unit
class TestClockPlacement:
    """The clock rides a HumanMessage after the turn it dates and stays there, so its tick never rewrites an earlier request."""

    @pytest.mark.parametrize("tier", list(AgentTier))
    async def test_clock_is_the_final_message_and_is_human(self, tier: AgentTier) -> None:
        messages = await effective_context(tier, ContextSeed(sources=RICH_SOURCES))

        assert messages[-1].type == "human"
        assert slots_of(messages)[-1] is PromptSlot.TIME

    @pytest.mark.parametrize("tier", list(AgentTier))
    async def test_no_system_message_carries_a_timestamp(self, tier: AgentTier) -> None:
        messages = await effective_context(tier, ContextSeed(sources=RICH_SOURCES))

        stamp = FIXED_NOW.strftime("%H:%M")
        for message in messages:
            if message.type == "system":
                assert stamp not in text_of(message), (
                    "a minute-ticking byte in the system block resets the cache boundary "
                    "on every call"
                )

    async def test_each_turn_keeps_its_own_clock_and_this_turn_s_is_last(self) -> None:
        messages = await effective_context(
            AgentTier.EXECUTOR, ContextSeed(sources=RICH_SOURCES, prior_messages=list(STALE_THREAD))
        )

        clocks = [text_of(m) for m in messages if m.additional_kwargs.get("time_context")]
        assert clocks[0] == "stale clock"
        assert FIXED_NOW.strftime("%H:%M") in clocks[-1]
        assert messages[-1].additional_kwargs.get("time_context")


@pytest.mark.unit
class TestConversationIsNeverCollapsed:
    async def test_conversation_history_is_preserved_in_order(self) -> None:
        """Lifting the leading slots must never reorder the conversation."""
        messages = await effective_context(
            AgentTier.EXECUTOR, ContextSeed(sources=RICH_SOURCES, prior_messages=list(STALE_THREAD))
        )

        turns = [
            text_of(m)
            for m in messages
            if m.type in ("human", "ai") and not is_gaia_authored_note(m)
        ]
        assert turns[:2] == ["an earlier question", "an earlier answer"]


@pytest.mark.unit
class TestLegacyMarkersStillResolve:
    """Threads checkpointed before the marker split are still replayed."""

    async def test_memory_message_only_resolves_to_the_stable_slot(self) -> None:
        legacy = SystemMessage(content="legacy ctx", additional_kwargs={"memory_message": True})

        assert slot_of(legacy) is PromptSlot.DYNAMIC_STABLE

        messages = await effective_context(
            AgentTier.EXECUTOR, ContextSeed(sources=RICH_SOURCES, prior_messages=[legacy])
        )
        assert legacy not in messages, "the legacy block competes for the stable slot and loses"

    async def test_marker_in_model_extra_resolves(self) -> None:
        """Asserted on the slot directly: a misresolved message would compete for the static slot and lose there too, so the array would look identical either way."""
        legacy = SystemMessage(content="legacy ctx", memory_message=True)

        assert legacy.model_extra == {"memory_message": True}, (
            "precondition: the marker must actually be in model_extra for this "
            "test to be exercising the fallback at all"
        )
        assert slot_of(legacy) is PromptSlot.DYNAMIC_STABLE

        messages = await effective_context(
            AgentTier.EXECUTOR, ContextSeed(sources=RICH_SOURCES, prior_messages=[legacy])
        )
        assert legacy not in messages


@pytest.mark.unit
class TestWorkspaceSessionNeverGuesses:
    """thread_id is the executor_<conv> wrapper — using it as a fallback would point deliverables outside the directory the artifact watcher scans."""

    @pytest.mark.parametrize("tier", [AgentTier.EXECUTOR, AgentTier.SPAWN])
    async def test_absent_vfs_session_id_yields_no_banner(self, tier: AgentTier) -> None:
        messages = await effective_context(
            tier, ContextSeed(sources=RICH_SOURCES, configurable_overrides={"vfs_session_id": None})
        )

        assembled = " ".join(text_of(m) for m in messages if m.type == "system")
        assert "Session directory:" not in assembled

    @pytest.mark.parametrize("tier", [AgentTier.EXECUTOR, AgentTier.SPAWN])
    async def test_it_never_falls_back_to_thread_id(self, tier: AgentTier) -> None:
        messages = await effective_context(
            tier, ContextSeed(sources=RICH_SOURCES, configurable_overrides={"vfs_session_id": None})
        )

        assembled = " ".join(text_of(m) for m in messages if m.type == "system")
        assert f"{tier.value}-thread" not in assembled


#: Each fallible read a comms turn performs, paired with the text only its own
#: section renders — so a survivor can be told apart from the section that failed.
FALLIBLE_SOURCES = [
    ("app.memory.engine.memory_engine.get_core_context", "Prefers short answers"),
    # Comms reads its memories from the fast lane, not the deep recall.
    ("app.memory.fast_recall.fast_recall", "Ships on Fridays"),
    ("app.memory.retrieval.said_before", "I ship from Lisbon"),
    (
        "app.agents.context.fetchers.search_knowledge",
        "GAIA can run scheduled workflows",
    ),
    (
        "app.services.tracked_todo_service.tracked_todo_service.get_active_tracked_summary",
        "ship the context refactor",
    ),
    ("app.agents.context.fetchers.get_connected_integrations_named", "Gmail"),
]

COMMS_CONTEXT = SectionContext(
    tier=AgentTier.COMMS,
    user_id="user-alpha",
    user_name="Ada",
    user_timezone="Asia/Kolkata",
    query="what can GAIA do for what is on my plate?",
)
#: Comms answering an outside app, which gets no voice reminder, so nothing is said every turn.
NO_VOICE_CONTEXT = replace(COMMS_CONTEXT, source=ConversationSource.MCP)


@pytest.mark.unit
class TestOneFailingSourceCostsOnlyItsOwnSection:
    """Sections are gathered concurrently, so one raising instead of degrading takes the whole gather down and serves an empty stable block.

    build_tracked_todos_block was the one fetcher that left its service call unguarded, costing a comms turn every other piece of context on a database blip.
    """

    @pytest.mark.parametrize(("target", "own_text"), FALLIBLE_SOURCES)
    async def test_every_other_section_survives(self, target: str, own_text: str) -> None:
        with (
            fake_context_sources(RICH_SOURCES),
            patch(target, AsyncMock(side_effect=RuntimeError("source down"))),
        ):
            assembled = await assemble_context(COMMS_CONTEXT)

        rendered = "\n".join(text_of(m) for m in assembled.messages())
        survivors = [text for _, text in FALLIBLE_SOURCES if text != own_text]
        for text in ("Ada", "Asia/Kolkata", *survivors):
            assert text in rendered, (
                f"{target} failing erased {text!r}, which it has nothing to do with"
            )

    @pytest.mark.parametrize(("target", "own_text"), FALLIBLE_SOURCES)
    async def test_only_the_failing_section_is_missing(self, target: str, own_text: str) -> None:
        """Guards the test above from passing vacuously if the patched target were not actually on the section's path."""
        with (
            fake_context_sources(RICH_SOURCES),
            patch(target, AsyncMock(side_effect=RuntimeError("source down"))),
        ):
            assembled = await assemble_context(COMMS_CONTEXT)

        rendered = "\n".join(text_of(m) for m in assembled.messages())
        assert own_text not in rendered


@pytest.mark.unit
class TestAnAssemblyDefectDegradesToAByteStableEmptyBlock:
    """The whole-assembly fallback is kept deliberately so a defect in the assembler doesn't cost a user their turn.

    Per-section failures are contained upstream, so this path only fires on a real defect; the fallback block must still hold the stable slot and be byte-identical every time, or a persistent failure would also invalidate the prompt cache.
    """

    @staticmethod
    def _defective_gather() -> AbstractContextManager[AsyncMock]:
        return patch(
            "app.agents.context.assemble._gather_sections",
            AsyncMock(side_effect=RuntimeError("assembler defect")),
        )

    async def test_the_turn_still_gets_a_context_and_it_is_empty(self) -> None:
        with self._defective_gather():
            assembled = await assemble_context(COMMS_CONTEXT)

        assert text_of(assembled.stable) == ""
        assert assembled.volatile is None
        assert assembled.messages() == [assembled.stable]

    async def test_the_empty_block_still_holds_the_stable_slot(self) -> None:
        """Unmarked, the pruning node would leave a stale dynamic block from an earlier turn standing beside it."""
        with self._defective_gather():
            assembled = await assemble_context(COMMS_CONTEXT)

        assert slot_of(assembled.stable) is PromptSlot.DYNAMIC_STABLE
        assert assembled.stable.additional_kwargs[DYNAMIC_CONTEXT_MARKER] is True
        assert assembled.stable.additional_kwargs[LEGACY_DYNAMIC_MARKER] is True

    async def test_a_persistent_failure_produces_identical_bytes_every_call(self) -> None:
        with self._defective_gather():
            first = await assemble_context(COMMS_CONTEXT)
            second = await assemble_context(COMMS_CONTEXT)

        assert text_of(first.stable) == text_of(second.stable)
        assert first.stable.additional_kwargs == second.stable.additional_kwargs

    async def test_the_defect_reaches_the_wide_event_with_the_tier_and_user(self) -> None:
        """An empty context looks exactly like a user with nothing stored, so this error is the only way anyone learns it happened."""
        async with captured_wide_event() as event:
            with self._defective_gather():
                await assemble_context(COMMS_CONTEXT)

        assert event["errors"] == [
            {
                "msg": f"{LogTag.AGENT} Error assembling agent context",
                "error": "assembler defect",
                "error_type": "RuntimeError",
                "tier": COMMS_CONTEXT.tier.value,
                "user_id": COMMS_CONTEXT.user_id,
            }
        ]


@pytest.mark.unit
class TestTheGatherSlotsEachSectionWhereItDeclared:
    """The gather runs every section as one flat list and splits the results back apart by position — nothing about that is self-checking."""

    async def test_stable_and_volatile_content_do_not_cross_over(self) -> None:
        with fake_context_sources(RICH_SOURCES):
            assembled = await assemble_context(COMMS_CONTEXT)

        stable = text_of(assembled.stable)
        volatile = "\n\n".join(text_of(m) for m in (*assembled.deduped, assembled.volatile) if m)
        # The memory core and integrations_manifest declare the deduped tail so
        # consolidation and mid-chat OAuth connects never bust the leading prefix.
        for declared_stable in ("Ada", "Asia/Kolkata"):
            assert declared_stable in stable
            assert declared_stable not in volatile
        for declared_volatile in (
            "Gmail",
            "Prefers short answers",
            "Ships on Fridays",
            "GAIA can run scheduled workflows",
            "ship the context refactor",
        ):
            assert declared_volatile in volatile
            assert declared_volatile not in stable

    async def test_the_whole_memory_core_stays_out_of_the_leading_block(
        self,
    ) -> None:
        """Measured on the real graph: consolidation runs DURING a conversation, so leaving the memory-core documents in the cached prefix evicted the conversation behind them; moving them out trades their own caching for the conversation's, paying comms 46.0% -> 59.3%, executor 64.8% -> 75.8%, total 48.4% -> 59.3%."""
        core = (
            "- Prefers short answers.\n\n"
            "## Current agenda\n- Ship the merge by Friday\n\n"
            "## Recent activity\n- Asked about the invoice at 14:02"
        )
        with fake_context_sources(replace(RICH_SOURCES, core_memory=core)):
            assembled = await assemble_context(COMMS_CONTEXT)

        stable = text_of(assembled.stable)
        volatile = "\n\n".join(text_of(m) for m in (*assembled.deduped, assembled.volatile) if m)
        # Nothing from the memory core may sit in the cached prefix.
        assert "Prefers short answers" not in stable
        assert "Current agenda" not in stable
        assert "Recent activity" not in stable
        # All of it still reaches the model, in the turn's own recall block.
        assert "Prefers short answers" in volatile
        assert "Ship the merge by Friday" in volatile
        assert "Asked about the invoice at 14:02" in volatile

    async def test_an_empty_section_leaves_no_blank_gap(self) -> None:
        """Sections that render nothing are dropped, not joined as empty strings."""
        with fake_context_sources(ContextSources()):
            assembled = await assemble_context(COMMS_CONTEXT)

        assert text_of(assembled.stable) == "User Name: Ada\nUser Timezone: Asia/Kolkata"

    @pytest.mark.regression
    @pytest.mark.parametrize("tier", [AgentTier.COMMS, AgentTier.EXECUTOR])
    async def test_what_was_recalled_survives_a_well_known_users_long_memory(
        self, tier: AgentTier
    ) -> None:
        """One cut through the joined block dropped its middle, the recalled memories, in 861 of 866 prod runs."""
        long_known = (
            f"## About the user\n{'u' * 1_400}\n\n## Assistant conventions\n{'c' * 1_000}\n\n"
            f"## Current agenda\n{'a' * 900}\n\n## Recent activity\n{'r' * 400}"
        )
        sources = replace(
            RICH_SOURCES,
            core_memory=long_known,
            tracked_todos="- ship the refactor\n" * 200,
            gaia_knowledge=["k" * 350] * 5,
        )
        with fake_context_sources(sources):
            assembled = await assemble_context(replace(COMMS_CONTEXT, tier=tier))

        volatile = "\n\n".join(text_of(m) for m in (*assembled.deduped, assembled.volatile) if m)
        assert "Ships on Fridays" in volatile
        assert "I ship from Lisbon" in volatile
        for whole in ("u" * 1_400, "c" * 1_000, "a" * 900, "r" * 400):
            assert whole in volatile

    @staticmethod
    async def _todos_section(text: str) -> tuple[str, list[str]]:
        """Return the deduped tracked-todo block and the sections it names as cut."""
        async with captured_wide_event() as event:
            with fake_context_sources(ContextSources(tracked_todos=text)):
                assembled = await assemble_context(NO_VOICE_CONTEXT)
        todos = next(
            m
            for m in assembled.deduped
            if m.additional_kwargs.get(SECTION_DEDUPE_MARKER) == SectionId.TRACKED_TODOS.value
        )
        return text_of(todos), event["dynamic_context"]["clipped_sections"]

    async def test_a_section_past_its_length_is_cut_at_its_end_and_named(self) -> None:
        limit = next(s for s in SECTIONS if s.id is SectionId.TRACKED_TODOS).max_chars

        assert await self._todos_section("T" * limit) == ("T" * limit, [])
        assert await self._todos_section("T" * limit + "X") == (
            "T" * limit + SECTION_CLIPPED_MARKER,
            ["tracked_todos"],
        )

    async def test_nothing_per_turn_to_say_means_no_volatile_message_at_all(self) -> None:
        """An empty volatile block would still occupy its slot and cost bytes; empty clear sentinels drop on turn 1."""
        from app.agents.core.nodes.manage_system_prompts import build_request

        with fake_context_sources(ContextSources()):
            assembled = await assemble_context(NO_VOICE_CONTEXT)

        assert assembled.volatile is None
        assert all(text_of(m) == "" for m in assembled.deduped)
        assert build_request(list[AnyMessage](assembled.messages())).messages == [assembled.stable]


@pytest.mark.unit
class TestTheAssemblyIsRecordedOnTheWideEvent:
    """A wrong dynamic_context field does not break a prompt, so nothing else would ever catch it — it just makes every later investigation quietly lie."""

    async def test_it_records_what_each_slot_received(self) -> None:
        async with captured_wide_event() as event:
            with fake_context_sources(RICH_SOURCES):
                assembled = await assemble_context(COMMS_CONTEXT)

        assert event["dynamic_context"] == {
            "tier": "comms",
            # A context built with no surface records none, not a guessed "web".
            "source": None,
            "has_core_memory": True,
            "has_memories": True,
            "has_gaia_knowledge": True,
            # Comms holds no file or shell tools, so it is given no skills.
            "has_skills": False,
            "has_active_todo": False,
            "execution_mode": "interactive",
            "stable_chars": len(text_of(assembled.stable)),
            "memory_recall_chars": sum(
                len(text_of(m)) for m in (*assembled.deduped, assembled.volatile) if m
            ),
            "has_memory_recall": True,
            "clipped_sections": [],
        }

    async def test_an_empty_assembly_is_recorded_as_empty(self) -> None:
        async with captured_wide_event() as event:
            with fake_context_sources(ContextSources()):
                await assemble_context(NO_VOICE_CONTEXT)

        record = event["dynamic_context"]
        assert record["has_core_memory"] is False
        assert record["has_memories"] is False
        assert record["has_gaia_knowledge"] is False
        assert record["has_memory_recall"] is False
        assert record["memory_recall_chars"] == 0
        assert record["stable_chars"] > 0

    async def test_the_real_channel_is_recorded_when_there_is_one(self) -> None:
        """Web is the default for a turn with no channel, not a label stamped on every turn."""
        async with captured_wide_event() as event:
            with fake_context_sources(ContextSources()):
                await assemble_context(replace(COMMS_CONTEXT, source="slack"))

        assert event["dynamic_context"]["source"] == "slack"

    async def test_a_background_run_bound_to_a_todo_is_recorded_as_such(self) -> None:
        async with captured_wide_event() as event:
            with fake_context_sources(ContextSources()):
                await assemble_context(
                    replace(COMMS_CONTEXT, execution_mode="background", active_todo_id="todo-7")
                )

        record = event["dynamic_context"]
        assert record["execution_mode"] == "background"
        assert record["has_active_todo"] is True


@pytest.mark.unit
class TestEachBlockDeclaresItsOwnSlot:
    """manage_system_prompts_node resolves a message to a slot by its marker, not by where it sits, so an unmarked block's stale copy is never replaced."""

    async def test_the_stable_block_declares_the_stable_slot(self) -> None:
        with fake_context_sources(RICH_SOURCES):
            assembled = await assemble_context(COMMS_CONTEXT)

        assert slot_of(assembled.stable) is PromptSlot.DYNAMIC_STABLE
        assert assembled.stable.additional_kwargs[DYNAMIC_CONTEXT_MARKER] is True

    async def test_the_stable_block_also_answers_to_the_pre_split_marker(self) -> None:
        """Threads checkpointed before the stable/volatile split carry only the legacy key."""
        with fake_context_sources(RICH_SOURCES):
            assembled = await assemble_context(COMMS_CONTEXT)

        assert assembled.stable.additional_kwargs[LEGACY_DYNAMIC_MARKER] is True

    async def test_the_volatile_block_declares_the_recall_slot(self) -> None:
        with fake_context_sources(RICH_SOURCES):
            assembled = await assemble_context(COMMS_CONTEXT)

        assert assembled.volatile is not None
        assert slot_of(assembled.volatile) is PromptSlot.MEMORY_RECALL
        assert assembled.volatile.additional_kwargs[MEMORY_RECALL_MARKER] is True


@pytest.mark.unit
class TestAWorkerTierRecordsItsOwnSections:
    """Comms is given no skills section, so the skills field can only be proven true on a tier that has one."""

    async def test_the_executor_records_the_skills_it_was_given(self) -> None:
        async with captured_wide_event() as event:
            with fake_context_sources(RICH_SOURCES):
                await assemble_context(replace(COMMS_CONTEXT, tier=AgentTier.EXECUTOR))

        assert event["dynamic_context"]["tier"] == "executor"
        assert event["dynamic_context"]["has_skills"] is True

    async def test_comms_is_recorded_as_having_no_skills(self) -> None:
        async with captured_wide_event() as event:
            with fake_context_sources(RICH_SOURCES):
                await assemble_context(COMMS_CONTEXT)

        assert event["dynamic_context"]["has_skills"] is False


@pytest.mark.unit
class TestCrossTurnMemoryCoreDeduplication:
    """Unchanged core_memory / agenda_activity messages stay in checkpoint but are skipped from later turns."""

    @staticmethod
    def _core(body: str, msg_id: str, key: str = "core_memory") -> SystemMessage:
        import hashlib

        return SystemMessage(
            id=msg_id,
            content=body,
            additional_kwargs={
                MEMORY_RECALL_MARKER: True,
                SECTION_DEDUPE_MARKER: key,
                SECTION_DIGEST_MARKER: hashlib.blake2b(body.encode(), digest_size=4).hexdigest(),
            },
        )

    def test_unchanged_second_turn_is_omitted_without_pruning_checkpoint(self) -> None:
        from app.agents.core.nodes.manage_system_prompts import build_request

        thread: list[AnyMessage] = [
            SystemMessage(content="static"),
            self._core("Memory core: A", "c1"),
            HumanMessage(content="turn 1"),
            AIMessage(content="reply 1"),
            self._core("Memory core: A", "c2"),
            HumanMessage(content="turn 2"),
        ]
        req = build_request(thread)
        assert [m.id for m in req.messages if m.id in {"c1", "c2"}] == ["c1"]
        assert "c2" not in req.pruned_ids

    def test_changed_third_turn_emits_fresh_core_memory(self) -> None:
        from app.agents.core.nodes.manage_system_prompts import build_request

        thread: list[AnyMessage] = [
            SystemMessage(content="static"),
            self._core("Memory core: A", "c1"),
            HumanMessage(content="turn 1"),
            self._core("Memory core: A", "c2"),
            HumanMessage(content="turn 2"),
            self._core("Memory core: B", "c3"),
            HumanMessage(content="turn 3"),
        ]
        req = build_request(thread)
        assert [m.id for m in req.messages if m.id in {"c1", "c2", "c3"}] == ["c1", "c3"]

    def test_after_fold_removes_first_copy_second_copy_resurfaces(self) -> None:
        from app.agents.core.nodes.manage_system_prompts import build_request

        # Turn 1 (c1) was folded away; c2 remains in checkpoint and must emit again.
        thread: list[AnyMessage] = [
            SystemMessage(content="static"),
            HumanMessage(
                content="Summary of turn 1", additional_kwargs={"lc_source": "summarization"}
            ),
            self._core("Memory core: A", "c2"),
            HumanMessage(content="turn 2"),
        ]
        req = build_request(thread)
        assert [m.id for m in req.messages if m.id == "c2"] == ["c2"]

    def test_reverting_to_an_earlier_version_emits_it_again(self) -> None:
        from app.agents.core.nodes.manage_system_prompts import build_request

        thread: list[AnyMessage] = [
            SystemMessage(content="static"),
            self._core("Memory core: A", "c1"),
            self._core("Memory core: B", "c2"),
            self._core("Memory core: A", "c3"),
        ]
        req = build_request(thread)
        assert [m.id for m in req.messages if m.id in {"c1", "c2", "c3"}] == ["c1", "c2", "c3"]

    async def test_assemble_emits_dedupe_markers_for_core_and_agenda(self) -> None:
        core = "## About the user\nAda\n\n## Current agenda\n- Ship"
        with fake_context_sources(replace(RICH_SOURCES, core_memory=core)):
            assembled = await assemble_context(COMMS_CONTEXT)

        by_key = {m.additional_kwargs.get(SECTION_DEDUPE_MARKER): m for m in assembled.deduped}
        assert list(by_key) == [
            "integrations_manifest",
            "core_memory",
            "agenda",
            "tracked_todos",
            "open_items",
        ]
        assert by_key["open_items"].additional_kwargs.get(SECTION_DIGEST_MARKER) == ""
        for populated in ("core_memory", "agenda", "tracked_todos"):
            assert by_key[populated].additional_kwargs.get(SECTION_DIGEST_MARKER)
        assert all(slot_of(m) is PromptSlot.MEMORY_CORE for m in assembled.deduped)

    async def test_executor_status_is_deduped_across_unchanged_turns(self) -> None:
        from app.agents.core.nodes.manage_system_prompts import build_request
        from app.models.executor_activity_models import ExecutorActivity, ExecutorActivitySnapshot

        idle = ExecutorActivitySnapshot(activity=ExecutorActivity.IDLE, task_id="", holder="")
        live = MagicMock()
        live.live = AsyncMock(return_value=[])
        with (
            fake_context_sources(ContextSources()),
            patch(
                "app.agents.context.live_work.read_executor_activity",
                AsyncMock(return_value=idle),
            ),
            patch("app.agents.context.live_work.RunningSubagents", return_value=live),
        ):
            t1 = await assemble_context(replace(NO_VOICE_CONTEXT, conversation_id="conv-1"))
            t2 = await assemble_context(replace(NO_VOICE_CONTEXT, conversation_id="conv-1"))

        s1 = [
            m.model_copy(update={"id": "s1"})
            for m in t1.deduped
            if m.additional_kwargs.get(SECTION_DEDUPE_MARKER) == "executor_status"
        ]
        s2 = [
            m.model_copy(update={"id": "s2"})
            for m in t2.deduped
            if m.additional_kwargs.get(SECTION_DEDUPE_MARKER) == "executor_status"
        ]
        assert len(s1) == 1 and len(s2) == 1
        assert s1[0].additional_kwargs.get(SECTION_DIGEST_MARKER)
        req = build_request(
            [
                SystemMessage(content="static"),
                *s1,
                HumanMessage(content="turn 1"),
                *s2,
                HumanMessage(content="turn 2"),
            ]
        )
        assert [m.id for m in req.messages if m.id in {"s1", "s2"}] == ["s1"]

    def test_clearable_dedupe_section_emits_cleared_note_once_on_transition(self) -> None:
        """Empty -> active -> unchanged -> empty (cleared once) -> still empty (skipped)."""
        from app.agents.context.assemble import CLEARED_DEDUPE_TEXT
        from app.agents.core.nodes.manage_system_prompts import build_request

        def empty_sentinel(msg_id: str, key: str) -> SystemMessage:
            return SystemMessage(
                id=msg_id,
                content="",
                additional_kwargs={
                    SECTION_DEDUPE_MARKER: key,
                    SECTION_DIGEST_MARKER: "",
                },
            )

        for key in ("tracked_todos", "open_items"):
            thread: list[AnyMessage] = [
                SystemMessage(content="static"),
                empty_sentinel("e1", key),
                HumanMessage(content="turn 1"),
                self._core("Active item 1", "a1", key=key),
                HumanMessage(content="turn 2"),
                self._core("Active item 1", "a2", key=key),
                HumanMessage(content="turn 3"),
                empty_sentinel("e2", key),
                HumanMessage(content="turn 4"),
                empty_sentinel("e3", key),
                HumanMessage(content="turn 5"),
            ]
            req = build_request(thread)
            emitted = [m for m in req.messages if m.id in {"e1", "a1", "a2", "e2", "e3"}]
            assert [m.id for m in emitted] == ["a1", "e2"]
            assert text_of(emitted[0]) == "Active item 1"
            assert text_of(emitted[1]) == CLEARED_DEDUPE_TEXT[key]
            assert "e1" not in req.pruned_ids
            assert "e3" not in req.pruned_ids
