"""The extraction request's cacheable prefix must not move when memory grows.

The memory lane is billed against a byte-prefix cache: a request resumes from
cache only up to the first byte that differs from the previous one. Extraction
sends [system prompt, transcript, volatile tail] and the transcript is by far
the largest part (~9.8k of ~11.3k tokens in production), so it only ever gets
cached if everything ahead of it is byte-identical between calls.

The folder tree used to sit at the very end of the system prompt, immediately
ahead of the transcript. It grows as the user's memory accumulates, so filing a
fact into a new folder moved the boundary and the whole transcript re-sent at
full price behind it. It now rides the trailing volatile message instead.

These assert on the assembled messages rather than on a hit rate, because the
hit rate is a provider-side number we cannot observe in a unit test.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from langchain_core.messages import BaseMessage
import pytest

from app.memory.extraction import ExtractionContext, extract_memories
from app.memory.schemas import ExtractedMemoryBatch
from tests.helpers import last_await

pytestmark = pytest.mark.unit

_WHEN = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
_TRANSCRIPT = [
    {"role": "user", "content": "my sister Priya's birthday is in March"},
    {"role": "assistant", "content": "Noted."},
]


async def _messages_for(
    folder_tree: str,
    recent_facts: list[str] | None = None,
    journaled_today: list[str] | None = None,
    user_name: str = "Aryan",
    extraction_hints: str | None = None,
) -> list[BaseMessage]:
    """Build the messages one extraction call would send, for a given memory state."""
    with patch(
        "app.memory.extraction._invoke_structured",
        new=AsyncMock(return_value=ExtractedMemoryBatch()),
    ) as invoke:
        await extract_memories(
            _TRANSCRIPT,
            user_id="u1",
            context=ExtractionContext(
                user_name=user_name,
                folder_tree=folder_tree,
                recent_facts=recent_facts or [],
                journaled_today=journaled_today,
                extraction_hints=extraction_hints,
                current_date=_WHEN,
            ),
        )
    return last_await(invoke).args[1]


def _prefix_through_transcript(messages: Sequence[BaseMessage]) -> str:
    """Return the prefix through the transcript, which must stay byte-identical between calls."""
    return "".join(str(m.content) for m in messages[:2])


class TestTheCacheablePrefixSurvivesMemoryGrowth:
    async def test_a_new_folder_does_not_move_the_prefix(self) -> None:
        """Filing one fact into a new folder must not re-send the transcript."""
        before = await _messages_for("relationships\npreferences")
        after = await _messages_for("relationships\npreferences\nwork/gaia")

        assert _prefix_through_transcript(before) == _prefix_through_transcript(after), (
            "the folder tree moved the cacheable prefix, so the whole transcript "
            "re-sends uncached whenever the user's memory gains a folder"
        )

    async def test_newly_stored_facts_do_not_move_the_prefix(self) -> None:
        """Same guarantee for the other per-call input that grows."""
        before = await _messages_for("relationships", recent_facts=["likes oat milk"])
        after = await _messages_for(
            "relationships", recent_facts=["likes oat milk", "sister is Priya"]
        )

        assert _prefix_through_transcript(before) == _prefix_through_transcript(after)

    async def test_the_tail_itself_caches_through_the_journal_while_facts_churn(self) -> None:
        """Journal must sit ahead of the rolling facts window, or one new fact re-sends the whole journal."""
        journal = ["went for a run", "met Priya for lunch"]
        before = str(
            (
                await _messages_for(
                    "relationships",
                    recent_facts=["fact one", "fact two"],
                    journaled_today=journal,
                )
            )[-1].content
        )
        after = str(
            (
                await _messages_for(
                    "relationships",
                    # the window rolled: oldest dropped, newest arrived
                    recent_facts=["fact two", "fact three"],
                    journaled_today=[*journal, "shipped the release"],
                )
            )[-1].content
        )

        shared = 0
        for a, b in zip(before, after):
            if a != b:
                break
            shared += 1
        common = before[:shared]
        # The heading is part of the shared bytes AND a model-facing dedup
        # directive — its emphasis ("do NOT repeat") is written that way on
        # purpose, so it is asserted verbatim rather than case-insensitively.
        assert "## Today's journal so far (do NOT repeat these events, even reworded)" in common
        assert "went for a run" in common and "met Priya for lunch" in common, (
            "the rolling facts window sits ahead of the append-only journal, so "
            f"the shared tail prefix ends before the journal (only {shared} chars "
            "survive) and the whole journal re-sends on every extraction"
        )

    async def test_the_folder_tree_is_still_actually_sent(self) -> None:
        """Moving it must not drop it: the model still files facts by folder."""
        messages = await _messages_for("relationships\nwork/gaia")

        assert "work/gaia" in str(messages[-1].content), (
            "the folder tree left the system prompt but never arrived in the tail"
        )

    async def test_a_user_with_no_folders_yet_still_gets_a_readable_section(self) -> None:
        """An empty tree must still render a readable section, not an empty heading or literal "None"."""
        tail = str((await _messages_for(""))[-1].content)

        assert "## Existing memory folders\n\n(no folders yet)" in tail, (
            f"the empty-tree placeholder did not render as written, got: {tail[-120:]!r}"
        )

    async def test_every_extraction_carries_the_user_s_memory_session_key(self) -> None:
        """Asserted at the client-call boundary, where the real config builder adds the sticky-routing key."""
        with patch(
            "app.memory.extraction.ainvoke_structured_gemini",
            new=AsyncMock(return_value=ExtractedMemoryBatch()),
        ) as invoke:
            await extract_memories(
                _TRANSCRIPT,
                user_id="u1",
                context=ExtractionContext(
                    user_name="Aryan",
                    folder_tree="relationships",
                    recent_facts=[],
                    current_date=_WHEN,
                ),
            )

        config = last_await(invoke).kwargs["config"]
        assert config["configurable"]["session_id"] == "memory-u1"
        # The key must never displace the spend attribution it merges beside.
        assert config["configurable"]["user_id"] == "u1"
        assert "memory_internal" in config["tags"]

    async def test_the_folder_guidance_stays_in_the_stable_prompt(self) -> None:
        """Only the mutable tree moves; the usage instructions stay byte-stable in the cached prefix."""
        messages = await _messages_for("relationships")

        assert "category_path" in str(messages[0].content)

    async def test_the_stable_prompt_is_byte_identical_across_users(self) -> None:
        """The name used to open the prompt, so no user warmed another's cache: 87% read zero cached tokens."""
        for_aryan = await _messages_for("relationships", user_name="Aryan")
        for_dhruv = await _messages_for("relationships", user_name="Dhruv")

        assert str(for_aryan[0].content) == str(for_dhruv[0].content), (
            "the system prompt differs between users, so the shared prefix "
            "dies at the first occurrence of the name and no user's calls can "
            "warm the cache for anyone else's"
        )

    async def test_the_user_s_name_rides_the_tail_ahead_of_the_date(self) -> None:
        """The name rides the tail ahead of the date, since it never changes but the date churns daily."""
        tail = str((await _messages_for("relationships"))[-1].content)

        # Verbatim: this sentence is the instruction that makes facts use the
        # real name instead of "the user" — its wording is load-bearing, not
        # decoration (the CI mutation gate proved looser asserts let it rot).
        assert (
            "The user in this transcript (`user:`) is Aryan. "
            "Write every fact using this real name." in tail
        )
        assert tail.index("Aryan") < tail.index("Today is"), (
            "the name churns less than the date, so placing it behind the "
            "date re-sends it uncached every day for no reason"
        )

    async def test_a_missing_name_never_renders_as_the_literal_none(self) -> None:
        messages = await _messages_for("relationships", user_name="the user")

        assert "None's" not in str(messages[0].content)
        assert "None's" not in str(messages[-1].content)
        assert "Write every fact using this real name." not in str(messages[-1].content)
        assert 'using "The user" as the subject.' in str(messages[-1].content)


_JOURNAL_HEADING = "## Today's journal so far (do NOT repeat these events, even reworded)\n"
_FACTS_HEADING = "\n## Recently stored facts (do NOT re-extract these)\n"


@pytest.mark.unit
class TestVolatileTailSections:
    async def test_stored_facts_are_listed_one_per_line(self) -> None:
        tail = str(
            (await _messages_for("work", recent_facts=["likes tea", "lives in Pune"]))[-1].content
        )

        assert tail.endswith(f"{_FACTS_HEADING}- likes tea\n- lives in Pune")

    async def test_no_stored_facts_reads_none_yet(self) -> None:
        tail = str((await _messages_for("work"))[-1].content)

        assert tail.endswith(f"{_FACTS_HEADING}(none yet)")

    async def test_journaled_events_are_listed_one_per_line(self) -> None:
        tail = str(
            (await _messages_for("work", journaled_today=["went for a run", "met Priya"]))[
                -1
            ].content
        )

        assert (
            f"{_JOURNAL_HEADING}- went for a run\n- met Priya\n## Existing memory folders" in tail
        )

    async def test_an_empty_journal_reads_empty(self) -> None:
        tail = str((await _messages_for("work", journaled_today=[]))[-1].content)

        assert f"{_JOURNAL_HEADING}(empty)\n## Existing memory folders" in tail

    async def test_extraction_hints_close_the_tail_on_their_own_lines(self) -> None:
        tail = str(
            (await _messages_for("work", extraction_hints="Prefer first names."))[-1].content
        )

        assert tail.endswith(f"{_FACTS_HEADING}(none yet)\nPrefer first names.\n")
