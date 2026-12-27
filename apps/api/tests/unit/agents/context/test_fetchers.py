"""The section bodies behind the context table.

Every one of these degrades to "" rather than raising, so the failure path
is the important half: a recall timeout must cost the user a thinner prompt, not
their whole turn. Each also declines to render at all when the context it needs
is absent — that precondition lives with the read rather than at the call site,
so no caller can forget it.
"""

import asyncio
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, TypedDict
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
from tests._harness.context_sources import knowledge, memory
from tests._harness.waits import quiet
from tests.helpers import captured_wide_event, present
from tests.integration_account_factories import (
    EXPIRED_AT,
    make_integration_account,
    make_integration_record,
)

from app.agents.context.fetchers import (
    NEW_USER_CONVERSATION_LIMIT,
    _dedupe_by_provider,
    _split_core_context,
    _split_off_section,
    build_active_todo_banner,
    build_agenda_block,
    build_background_banner,
    build_connected_integrations_manifest,
    build_core_memory_block,
    build_fast_recall_block,
    build_gaia_knowledge_block,
    build_memory_recall_block,
    build_new_user_guidance_block,
    build_open_items_block,
    build_provider_metadata_block,
    build_recent_activity_block,
    build_said_before_block,
    build_tracked_todos_block,
    build_workspace_session_banner,
    format_active_todo_banner,
)
from app.agents.context.section_context import ExecutionMode, SectionContext
from app.agents.context.text import (
    CORE_MEMORY_HEADER,
    GAIA_KNOWLEDGE_HEADER,
    MEMORY_IS_PAST_NOTE,
    MEMORY_RECALL_HEADER,
    MULTI_ACCOUNT_INSTRUCTION,
    SAID_BEFORE_HEADER,
)
from app.agents.context.tiers import AgentTier
from app.agents.prompts.new_user_prompts import (
    NEED_PLAYBOOKS,
    NEW_USER_GUIDANCE_TEMPLATE,
    SEEDED_CHIPS_RULE,
    TARGET_REPLY_EXAMPLE,
    NewUserFacts,
    build_new_user_guidance,
)
from app.agents.workspace.paths import session_dir
from app.config.oauth_config import get_integration_by_id
from app.constants.hil import OPEN_ITEMS_SHOWN
from app.constants.integrations import IntegrationStatus
from app.constants.log_tags import LogTag
from app.constants.todos import GAIA_TRACKED_LABEL
from app.db.repositories import cache
from app.db.repositories.todos import todo_repository
from app.db.vector.memory_chats import ChatPassage
from app.memory.context import AGENDA_HEADING, RECENT_ACTIVITY_HEADING
from app.models.integration_models import IntegrationAccount, UserIntegrationDocument
from app.models.memory_models import MemorySearchResult
from app.models.todo_models import TodoDocument
from app.models.user_models import (
    NEEDS_MAX_SELECTION,
    BioStatus,
    OnboardingNeed,
    OnboardingPreferences,
    OnboardingSubdocument,
)
from app.services.hil.open_items import OpenItem, OpenItemKind
from app.services.hil.prompts import (
    OPEN_ITEMS_ANSWER_LINE,
    OPEN_ITEMS_HEADER,
    OPEN_ITEMS_REVOKE_LINE,
)
from app.services.integrations.user_integrations import ConnectedIntegration
from app.services.onboarding.first_message import NEED_PHRASES
from app.utils.artifact_utils import FILE_LINKS


class _Missing(TypedDict, total=False):
    user_id: None
    query: None


def ctx(
    *,
    user_id: str | None = "user1",
    query: str | None = "q",
    active_todo_id: str | None = None,
    execution_mode: ExecutionMode = "interactive",
    user_preferences: dict[str, Any] | None = None,
    source: str | None = None,
) -> SectionContext:
    """Build a comms context carrying everything these sections read, minus overrides."""
    return SectionContext(
        tier=AgentTier.COMMS,
        user_id=user_id,
        query=query,
        active_todo_id=active_todo_id,
        execution_mode=execution_mode,
        user_preferences=user_preferences,
        source=source,
    )


_FAST_RECALL = "app.memory.fast_recall.fast_recall"


@pytest.mark.unit
class TestFastRecallBlock:
    async def test_renders_the_turns_memories_recalled_for_this_user_and_conversation(
        self,
    ) -> None:
        recall = AsyncMock(
            return_value=[
                memory("User likes coffee", mentioned="2026-01-05"),
                memory("User prefers dark mode", mentioned="2026-02-11"),
            ]
        )
        turn = replace(ctx(user_id="user-7", query="coffee?"), conversation_id="conv-1")
        with patch(_FAST_RECALL, recall):
            async with captured_wide_event() as event:
                block = await build_fast_recall_block(turn)

        assert block == (
            f"{MEMORY_RECALL_HEADER}\n"
            "- User likes coffee [mentioned 2026-01-05]\n"
            "- User prefers dark mode [mentioned 2026-02-11]"
        )
        recall.assert_awaited_once_with("user-7", "coffee?", conversation_id="conv-1")
        assert event["memory_fast_recall"] == {"count": 2}

    @pytest.mark.parametrize("turn", [ctx(query=None), ctx(user_id=None)])
    async def test_renders_nothing_without_both_a_user_and_a_query(
        self, turn: SectionContext
    ) -> None:
        recall = AsyncMock(return_value=[memory("never shown")])
        with patch(_FAST_RECALL, recall):
            assert await build_fast_recall_block(turn) == ""

        recall.assert_not_awaited()

    async def test_renders_nothing_when_nothing_matched(self) -> None:
        with patch(_FAST_RECALL, AsyncMock(return_value=[])):
            async with captured_wide_event() as event:
                assert await build_fast_recall_block(ctx()) == ""

        assert event["memory_fast_recall"] == {"count": 0}

    async def test_a_failed_lane_costs_only_its_section_and_is_logged(self) -> None:
        with patch(_FAST_RECALL, AsyncMock(side_effect=RuntimeError("pg down"))):
            async with captured_wide_event() as event:
                assert await build_fast_recall_block(ctx(user_id="user-7")) == ""

        assert event["errors"] == [
            {
                "msg": "Memory fast lane failed",
                "user_id": "user-7",
                "error_type": "RuntimeError",
                "error": "pg down",
            }
        ]


_SAID_BEFORE = "app.memory.retrieval.said_before"


def _said(content: str, *, hour: int = 9, closest: str = "") -> ChatPassage:
    return ChatPassage(("old", date(2026, 3, 4)), time(hour, 5), 0, content, closest)


@pytest.mark.unit
class TestSaidBeforeBlock:
    async def test_renders_the_users_past_words_oldest_first_and_cut_short(self) -> None:
        from app.constants.memory import (
            COMMS_SAID_BEFORE,
            COMMS_SAID_BEFORE_MAX_CHARS,
            COMMS_SAID_BEFORE_MIN_SIMILARITY,
        )

        long = "a" * (COMMS_SAID_BEFORE_MAX_CHARS + 1)
        lookup = AsyncMock(return_value=[_said(long, hour=18), _said("I make my own oat milk")])
        turn = replace(ctx(user_id="user-7", query="coffee?"), conversation_id="conv-1")
        with patch(_SAID_BEFORE, lookup):
            async with captured_wide_event() as event:
                block = await build_said_before_block(turn)

        assert block == (
            f"{SAID_BEFORE_HEADER}\n"
            "- (2026-03-04 09:05) I make my own oat milk\n"
            f"- (2026-03-04 18:05) {'a' * COMMS_SAID_BEFORE_MAX_CHARS}"
        )
        lookup.assert_awaited_once_with(
            "user-7",
            "coffee?",
            conversation_id="conv-1",
            limit=COMMS_SAID_BEFORE,
            min_similarity=COMMS_SAID_BEFORE_MIN_SIMILARITY,
        )
        assert event["said_before"] == {"count": 2}

    @pytest.mark.regression
    async def test_an_aside_past_the_cut_is_still_shown(self) -> None:
        """What made the message worth showing was the part cut off."""
        from app.constants.memory import COMMS_SAID_BEFORE_MAX_CHARS

        long = "a" * (COMMS_SAID_BEFORE_MAX_CHARS + 1)
        said = _said(long, closest="By the way, I moved to Goa.")
        with patch(_SAID_BEFORE, AsyncMock(return_value=[said])):
            block = await build_said_before_block(ctx())

        assert block.endswith(
            f"{'a' * COMMS_SAID_BEFORE_MAX_CHARS} ... By the way, I moved to Goa."
        )

    async def test_a_worker_looks_up_the_users_request_and_not_its_brief(self) -> None:
        lookup = AsyncMock(return_value=[])
        turn = replace(ctx(query="a long brief"), request_query="find me a hotel")
        with patch(_SAID_BEFORE, lookup):
            assert await build_said_before_block(turn) == ""

        assert lookup.await_args is not None
        assert lookup.await_args.args[1] == "find me a hotel"

    @pytest.mark.parametrize("turn", [ctx(query=None), ctx(user_id=None)])
    async def test_renders_nothing_without_both_a_user_and_a_request(
        self, turn: SectionContext
    ) -> None:
        lookup = AsyncMock(return_value=[_said("never shown")])
        with patch(_SAID_BEFORE, lookup):
            assert await build_said_before_block(turn) == ""

        lookup.assert_not_awaited()

    async def test_a_failed_lookup_costs_only_its_section_and_is_logged(self) -> None:
        with patch(_SAID_BEFORE, AsyncMock(side_effect=RuntimeError("pg down"))):
            async with captured_wide_event() as event:
                assert await build_said_before_block(ctx(user_id="user-7")) == ""

        assert event["errors"] == [
            {
                "msg": "Past chats lookup failed",
                "user_id": "user-7",
                "error_type": "RuntimeError",
                "error": "pg down",
            }
        ]


@pytest.mark.unit
class TestMemoryRecallBlock:
    async def test_renders_every_memory_with_its_date(self) -> None:
        """Asserted as the exact block, not substrings — the header and bullets are what keep two memories from reading as one sentence."""
        results = MemorySearchResult(
            memories=[
                memory("User likes coffee", mentioned="2026-01-05"),
                memory("User prefers dark mode", mentioned="2026-02-11"),
            ],
            total_count=2,
        )
        with patch("app.memory.engine.memory_engine.recall", AsyncMock(return_value=results)):
            block = await build_memory_recall_block(ctx(query="coffee"))

        assert block == (
            f"{MEMORY_RECALL_HEADER}\n"
            "- User likes coffee [mentioned 2026-01-05]\n"
            "- User prefers dark mode [mentioned 2026-02-11]"
        )

    async def test_it_recalls_against_this_turn_for_this_user(self) -> None:
        """Recalling on the wrong user or ignoring the query returns someone else's memories."""
        recall = AsyncMock(return_value=MemorySearchResult(memories=[], total_count=0))
        with patch("app.memory.engine.memory_engine.recall", recall):
            await build_memory_recall_block(ctx(user_id="user-7", query="what did I promise?"))

        recall.assert_awaited_once_with("user-7", "what did I promise?", limit=5)

    async def test_a_failed_shared_recall_falls_back_to_the_executors_own_query(self) -> None:
        found = MemorySearchResult(
            memories=[memory("User's manager is Priya")], total_count=1, has_confident_match=True
        )
        recall = AsyncMock(side_effect=[RuntimeError("cache down"), found])
        executor = SectionContext(
            tier=AgentTier.EXECUTOR, user_id="user-7", query="the brief", request_query="yes"
        )
        with patch("app.memory.engine.memory_engine.recall", recall):
            block = await build_memory_recall_block(executor)

        assert "User's manager is Priya" in block
        assert recall.await_args_list[-1].args == ("user-7", "the brief")

    async def test_a_confident_recall_on_the_request_is_reused_instead_of_recalling_the_brief(
        self,
    ) -> None:
        """Comms already recalled on what the user said; the brief's own recall would only add noise its template words match."""
        found = MemorySearchResult(
            memories=[memory("User's manager is Priya")], total_count=1, has_confident_match=True
        )
        recall = AsyncMock(return_value=found)
        executor = SectionContext(
            tier=AgentTier.EXECUTOR,
            user_id="user-7",
            query="the brief",
            request_query="who is Priya",
        )
        async with captured_wide_event() as event:
            with patch("app.memory.engine.memory_engine.recall", recall):
                block = await build_memory_recall_block(executor)

        assert "User's manager is Priya" in block
        recall.assert_awaited_once_with("user-7", "who is Priya", limit=5)
        assert event["dynamic_context"]["memory_recall_reused"] is True

    async def test_a_request_that_matched_nothing_confidently_earns_the_brief_its_own_recall(
        self,
    ) -> None:
        """A bare "yes do it" recalls nothing useful; the brief carries the real subject, so it recalls on that."""
        weak = MemorySearchResult(
            memories=[memory("User said yes once")], total_count=1, has_confident_match=False
        )
        own = MemorySearchResult(
            memories=[memory("User's manager is Priya")], total_count=1, has_confident_match=True
        )
        recall = AsyncMock(side_effect=[weak, own])
        executor = SectionContext(
            tier=AgentTier.EXECUTOR, user_id="user-7", query="the brief", request_query="yes do it"
        )
        async with captured_wide_event() as event:
            with patch("app.memory.engine.memory_engine.recall", recall):
                block = await build_memory_recall_block(executor)

        assert "User's manager is Priya" in block
        assert "User said yes once" not in block
        assert [c.args for c in recall.await_args_list] == [
            ("user-7", "yes do it"),
            ("user-7", "the brief"),
        ]
        assert event["dynamic_context"]["memory_recall_reused"] is False

    async def test_no_memories_yields_no_block(self) -> None:
        with patch(
            "app.memory.engine.memory_engine.recall",
            AsyncMock(return_value=MemorySearchResult(memories=[], total_count=0)),
        ):
            assert await build_memory_recall_block(ctx()) == ""

    async def test_a_failed_recall_costs_the_block_not_the_turn(self) -> None:
        with patch(
            "app.memory.engine.memory_engine.recall",
            AsyncMock(side_effect=RuntimeError("vector store down")),
        ):
            assert await build_memory_recall_block(ctx()) == ""

    async def test_a_failed_recall_is_visible_in_the_wide_event(self) -> None:
        async with captured_wide_event() as event:
            with patch(
                "app.memory.engine.memory_engine.recall",
                AsyncMock(side_effect=RuntimeError("vector store down")),
            ):
                await build_memory_recall_block(ctx(user_id="user-7"))

        assert event["warnings"] == [
            {
                "msg": "Error retrieving memories",
                "error": "vector store down",
                "error_type": "RuntimeError",
                "user_id": "user-7",
            }
        ]


@pytest.mark.unit
class TestCoreMemoryBlock:
    async def test_renders_the_core_context(self) -> None:
        with patch(
            "app.memory.engine.memory_engine.get_core_context",
            AsyncMock(return_value="- Ships on Fridays"),
        ):
            block = await build_core_memory_block(ctx())

        assert block == f"{CORE_MEMORY_HEADER}\n- Ships on Fridays"

    async def test_it_reads_the_core_for_this_user(self) -> None:
        core = AsyncMock(return_value="")
        with patch("app.memory.engine.memory_engine.get_core_context", core):
            await build_core_memory_block(ctx(user_id="user-7"))

        core.assert_awaited_once_with("user-7")

    async def test_empty_core_context_yields_no_block(self) -> None:
        with patch("app.memory.engine.memory_engine.get_core_context", AsyncMock(return_value="")):
            assert await build_core_memory_block(ctx()) == ""

    async def test_failure_yields_no_block(self) -> None:
        with patch(
            "app.memory.engine.memory_engine.get_core_context",
            AsyncMock(side_effect=RuntimeError("redis down")),
        ):
            assert await build_core_memory_block(ctx()) == ""

    async def test_failure_is_visible_in_the_wide_event(self) -> None:
        async with captured_wide_event() as event:
            with patch(
                "app.memory.engine.memory_engine.get_core_context",
                AsyncMock(side_effect=RuntimeError("redis down")),
            ):
                await build_core_memory_block(ctx(user_id="user-7"))

        assert event["warnings"] == [
            {
                "msg": "Error retrieving core memory context",
                "error": "redis down",
                "error_type": "RuntimeError",
                "user_id": "user-7",
            }
        ]


@pytest.mark.unit
class TestGaiaKnowledgeBlock:
    async def test_renders_each_result(self) -> None:
        """Two results, not one: with a single item the \\n joining them would be unobservable."""
        with patch(
            "app.agents.context.fetchers.search_knowledge",
            AsyncMock(
                return_value=[
                    knowledge("Gaia can manage calendar"),
                    knowledge("Gaia can run scheduled workflows"),
                ]
            ),
        ):
            block = await build_gaia_knowledge_block(ctx(query="what can gaia do with calendar?"))

        assert block == (
            f"{GAIA_KNOWLEDGE_HEADER}\n"
            "- Gaia can manage calendar\n"
            "- Gaia can run scheduled workflows"
        )

    async def test_it_searches_on_this_turns_query(self) -> None:
        search = AsyncMock(return_value=[])
        with patch("app.agents.context.fetchers.search_knowledge", search):
            await build_gaia_knowledge_block(ctx(query="what can you do?"))

        search.assert_awaited_once_with("what can you do?", limit=5)

    async def test_it_prefers_request_query_over_executor_brief(self) -> None:
        search = AsyncMock(return_value=[])
        with patch("app.agents.context.fetchers.search_knowledge", search):
            await build_gaia_knowledge_block(
                replace(ctx(query="Detailed executor brief..."), request_query="what can you do?")
            )

        search.assert_awaited_once_with("what can you do?", limit=5)

    async def test_no_results_yields_no_block(self) -> None:
        with patch(
            "app.agents.context.fetchers.search_knowledge",
            AsyncMock(return_value=[]),
        ):
            assert await build_gaia_knowledge_block(ctx(query="what can you do?")) == ""

    async def test_failure_yields_no_block(self) -> None:
        with patch(
            "app.agents.context.fetchers.search_knowledge",
            AsyncMock(side_effect=RuntimeError("knowledge fail")),
        ):
            assert await build_gaia_knowledge_block(ctx(query="gaia privacy")) == ""

    async def test_failure_is_visible_in_the_wide_event(self) -> None:
        async with captured_wide_event() as event:
            with patch(
                "app.agents.context.fetchers.search_knowledge",
                AsyncMock(side_effect=RuntimeError("knowledge fail")),
            ):
                await build_gaia_knowledge_block(ctx(query="gaia privacy"))

        assert event["warnings"] == [
            {
                "msg": "Error retrieving GAIA knowledge",
                "error": "knowledge fail",
                "error_type": "RuntimeError",
            }
        ]


def _can_do(integration_id: str) -> str:
    integration = get_integration_by_id(integration_id)
    assert integration is not None
    assert integration.subagent_config is not None
    return integration.subagent_config.capabilities


def _tool(name: str) -> MagicMock:
    tool = MagicMock()
    tool.name = name
    return tool


@pytest.mark.unit
class TestConnectedIntegrationsManifest:
    @pytest.fixture(autouse=True)
    def no_tools_by_default(self) -> Iterator[AsyncMock]:
        """Pin the bare shape; the tool summary has its own tests."""
        with patch(
            "app.agents.context.fetchers.get_integration_tool_list", AsyncMock(return_value=[])
        ) as lister:
            yield lister

    @pytest.fixture(autouse=True)
    def single_accounts_by_default(self) -> Iterator[AsyncMock]:
        with patch(
            "app.agents.context.fetchers.list_account_records", AsyncMock(return_value=[])
        ) as lister:
            yield lister

    async def test_a_row_lists_the_accounts_when_there_are_several(
        self, single_accounts_by_default: AsyncMock
    ) -> None:
        single_accounts_by_default.return_value = [
            UserIntegrationDocument(
                user_id="u1",
                integration_id="gmail",
                accounts=[
                    IntegrationAccount(
                        id="ca_1", connected_account_id="ca_1", label="work@acme.com"
                    ),
                    IntegrationAccount(
                        id="ca_2",
                        connected_account_id="ca_2",
                        label="me@gmail.com",
                        expired_at=EXPIRED_AT,
                    ),
                ],
                primary_account_id="ca_1",
            )
        ]
        with patch(
            "app.agents.context.fetchers.get_connected_integrations_named",
            AsyncMock(
                return_value=[{"id": "gmail", "name": "Gmail"}, {"id": "github", "name": "GitHub"}]
            ),
        ):
            manifest = await build_connected_integrations_manifest(
                "u1", header="HEADER:", account_guidance="GUIDE"
            )

        assert manifest == (
            "HEADER:\n"
            '- Gmail (gmail) [accounts: "work@acme.com" (id ca_1, default), '
            f'"me@gmail.com" (id ca_2, expired)]: {_can_do("gmail")}\n'
            f"- GitHub (github): {_can_do('github')}\n"
            "GUIDE"
        )
        single_accounts_by_default.assert_awaited_once_with("u1")

    async def test_an_account_listing_failure_keeps_the_rows_and_is_logged(
        self, single_accounts_by_default: AsyncMock
    ) -> None:
        single_accounts_by_default.side_effect = RuntimeError("database down")
        with (
            patch(
                "app.agents.context.fetchers.get_connected_integrations_named",
                AsyncMock(return_value=[{"id": "gmail", "name": "Gmail"}]),
            ),
            patch("app.agents.context.fetchers.log") as mock_log,
        ):
            manifest = await build_connected_integrations_manifest(
                "u1", header="HEADER:", account_guidance="GUIDE"
            )

        assert manifest == f"HEADER:\n- Gmail (gmail): {_can_do('gmail')}"
        mock_log.warning.assert_called_once_with(
            "Could not list integration accounts; manifest rows omit them",
            user_id="u1",
            error="database down",
            error_type="RuntimeError",
        )

    async def test_a_known_apps_row_says_what_it_can_do(
        self, no_tools_by_default: AsyncMock
    ) -> None:
        """Regression: Gmail's first tools ("marking as read, archiving") told the model it cannot draft or read mail."""
        no_tools_by_default.return_value = [_tool("GMAIL_MARK_AS_READ")]
        with patch(
            "app.agents.context.fetchers.get_connected_integrations_named",
            AsyncMock(return_value=[{"id": "gmail", "name": "Gmail"}]),
        ):
            manifest = await build_connected_integrations_manifest(
                "u1", header="HEADER:", account_guidance="GUIDE"
            )

        assert manifest == f"HEADER:\n- Gmail (gmail): {_can_do('gmail')}"
        assert "managing drafts" in manifest
        no_tools_by_default.assert_not_awaited()

    async def test_a_row_of_an_app_with_no_description_samples_its_tools(
        self, no_tools_by_default: AsyncMock
    ) -> None:
        """The row Acme (acme) tells the model nothing it can act on; a sample of its tools does."""
        no_tools_by_default.return_value = [
            _tool("ACME_CREATE_AN_ISSUE"),
            _tool("ACME_LIST_PULL_REQUESTS"),
            _tool("ACME_GET_A_COMMIT"),
        ]
        with patch(
            "app.agents.context.fetchers.get_connected_integrations_named",
            AsyncMock(return_value=[{"id": "acme", "name": "Acme"}]),
        ):
            manifest = await build_connected_integrations_manifest(
                "u1", header="HEADER:", account_guidance="GUIDE"
            )

        assert manifest == (
            "HEADER:\n- Acme (acme): e.g. create an issue, list pull requests, get a commit"
        )
        no_tools_by_default.assert_awaited_once_with("acme")

    async def test_a_toolkit_an_admin_added_samples_its_tools_not_its_providers_own_text(
        self, no_tools_by_default: AsyncMock
    ) -> None:
        gmail = present(get_integration_by_id("gmail"))
        no_tools_by_default.return_value = [_tool("GMAIL_SEND_EMAIL")]
        with (
            patch(
                "app.agents.context.fetchers.get_integration_by_id",
                return_value=gmail.model_copy(update={"origin": "instance"}),
            ),
            patch(
                "app.agents.context.fetchers.get_connected_integrations_named",
                AsyncMock(return_value=[{"id": "gmail", "name": "Gmail"}]),
            ),
        ):
            manifest = await build_connected_integrations_manifest(
                "u1", header="HEADER:", account_guidance="GUIDE"
            )

        assert manifest == "HEADER:\n- Gmail (gmail): e.g. sending the email"

    @pytest.mark.regression
    async def test_a_row_stays_the_same_as_the_integrations_tools_register(
        self, no_tools_by_default: AsyncMock
    ) -> None:
        """Regression: the row counted tools, which grow when a run activates the app, so the relay read 0 cached."""
        with patch(
            "app.agents.context.fetchers.get_connected_integrations_named",
            AsyncMock(return_value=[{"id": "acme", "name": "Acme"}]),
        ):
            rows = set()
            for registered in (12, 13):
                no_tools_by_default.return_value = [
                    _tool(f"ACME_ACTION_{i}") for i in range(registered)
                ]
                rows.add(
                    await build_connected_integrations_manifest(
                        "u1", header="HEADER:", account_guidance="GUIDE"
                    )
                )

        assert rows == {
            "HEADER:\n- Acme (acme): e.g. action 0, action 1, action 2, action 3, action 4"
        }

    async def test_a_tool_listing_failure_keeps_the_bare_row_and_is_logged(
        self, no_tools_by_default: AsyncMock
    ) -> None:
        no_tools_by_default.side_effect = RuntimeError("registry cold")
        with (
            patch(
                "app.agents.context.fetchers.get_connected_integrations_named",
                AsyncMock(return_value=[{"id": "acme", "name": "Acme"}]),
            ),
            patch("app.agents.context.fetchers.log") as mock_log,
        ):
            manifest = await build_connected_integrations_manifest(
                "u1", header="HEADER:", account_guidance="GUIDE"
            )

        assert manifest == "HEADER:\n- Acme (acme)"
        assert mock_log.warning.call_args.args == (
            "Could not list tools for a connected integration; manifest row stays bare",
        )
        assert mock_log.warning.call_args.kwargs == {
            "integration_id": "acme",
            "error": "registry cold",
            "error_type": "RuntimeError",
        }

    async def test_one_line_per_integration_with_its_handoff_id(self) -> None:
        with patch(
            "app.agents.context.fetchers.get_connected_integrations_named",
            AsyncMock(return_value=[{"id": "gmail", "name": "Gmail"}]),
        ):
            manifest = await build_connected_integrations_manifest(
                "u1", header="HEADER:", account_guidance="GUIDE"
            )

        assert manifest == f"HEADER:\n- Gmail (gmail): {_can_do('gmail')}"

    async def test_a_name_equal_to_its_id_is_not_rendered_twice(self) -> None:
        with patch(
            "app.agents.context.fetchers.get_connected_integrations_named",
            AsyncMock(return_value=[{"id": "notion-mcp", "name": "notion-mcp"}]),
        ):
            manifest = await build_connected_integrations_manifest(
                "u1", header="HEADER:", account_guidance="GUIDE"
            )

        assert manifest == "HEADER:\n- notion-mcp"

    async def test_no_integrations_yields_no_manifest_not_a_bare_header(self) -> None:
        """A lone header would read like a fetch failure, not an empty list."""
        with patch(
            "app.agents.context.fetchers.get_connected_integrations_named",
            AsyncMock(return_value=[]),
        ):
            assert (
                await build_connected_integrations_manifest(
                    "u1", header="HEADER:", account_guidance="GUIDE"
                )
                == ""
            )

    async def test_failure_yields_no_manifest(self) -> None:
        with patch(
            "app.agents.context.fetchers.get_connected_integrations_named",
            AsyncMock(side_effect=RuntimeError("database down")),
        ):
            assert (
                await build_connected_integrations_manifest(
                    "u1", header="HEADER:", account_guidance="GUIDE"
                )
                == ""
            )

    async def test_a_connected_task_provider_does_not_mask_the_builtin_todo_list(self) -> None:
        """Prod bug: with Todoist connected, the executor read "the user's todo list" as Todoist and reported GAIA todos as done in Todoist."""
        with patch(
            "app.agents.context.fetchers.get_connected_integrations_named",
            AsyncMock(return_value=[{"id": "todoist", "name": "Todoist"}]),
        ):
            manifest = await build_connected_integrations_manifest(
                "u1", header="HEADER:", account_guidance="GUIDE"
            )

        assert manifest == (
            "HEADER:\n- Todos: GAIA's own todo list, not Todoist (todos)\n"
            f"- Todoist (todoist): {_can_do('todoist')}"
        )

    async def test_the_builtin_row_names_every_provider_it_is_confused_with(self) -> None:
        with patch(
            "app.agents.context.fetchers.get_connected_integrations_named",
            AsyncMock(
                return_value=[
                    {"id": "googletasks", "name": "Google Tasks"},
                    {"id": "todoist", "name": "Todoist"},
                ]
            ),
        ):
            manifest = await build_connected_integrations_manifest(
                "u1", header="HEADER:", account_guidance="GUIDE"
            )

        assert "- Todos: GAIA's own todo list, not Google Tasks or Todoist (todos)" in manifest

    async def test_no_overlapping_provider_means_no_builtin_row(self) -> None:
        """A built-in is spelled out only where something connected could be mistaken for it."""
        with patch(
            "app.agents.context.fetchers.get_connected_integrations_named",
            AsyncMock(return_value=[{"id": "gmail", "name": "Gmail"}]),
        ) as named:
            manifest = await build_connected_integrations_manifest(
                "u1", header="HEADER:", account_guidance="GUIDE"
            )

        assert manifest == f"HEADER:\n- Gmail (gmail): {_can_do('gmail')}"
        named.assert_awaited_once_with("u1")

    async def test_two_ids_for_one_provider_render_once_under_the_resolved_name(self) -> None:
        """A stale google_calendar beside today's googlecalendar rendered both, one a bare id resolving to no subagent."""
        with patch(
            "app.agents.context.fetchers.get_connected_integrations_named",
            AsyncMock(
                return_value=[
                    {"id": "google_calendar", "name": "google_calendar"},
                    {"id": "googlecalendar", "name": "Google Calendar"},
                ]
            ),
        ):
            manifest = await build_connected_integrations_manifest(
                "u1", header="HEADER:", account_guidance="GUIDE"
            )

        assert (
            manifest == f"HEADER:\n- Google Calendar (googlecalendar): {_can_do('googlecalendar')}"
        )


@pytest.mark.unit
class TestDedupeByProvider:
    def test_a_real_name_already_held_is_never_displaced_by_an_id_named_duplicate(
        self,
    ) -> None:
        """A later id-only entry for the same provider must not clobber an earlier resolved display name."""
        items: list[ConnectedIntegration] = [
            {"id": "slack", "name": "Slack Workspace"},
            {"id": "sl_ack", "name": "sl_ack"},
        ]

        assert _dedupe_by_provider(items) == [{"id": "slack", "name": "Slack Workspace"}]

    def test_an_id_named_entry_held_first_is_replaced_once_a_real_name_arrives(self) -> None:
        items: list[ConnectedIntegration] = [
            {"id": "slack", "name": "slack"},
            {"id": "sl_ack", "name": "Slack Workspace"},
        ]

        assert _dedupe_by_provider(items) == [{"id": "sl_ack", "name": "Slack Workspace"}]

    def test_the_first_real_name_wins_over_a_second_equally_real_name(self) -> None:
        """Once a provider has resolved to ANY display name, a second row for it must not overwrite it, even with another real name."""
        items: list[ConnectedIntegration] = [
            {"id": "calendar", "name": "Calendar One"},
            {"id": "cal_endar", "name": "Calendar Two"},
        ]

        assert _dedupe_by_provider(items) == [{"id": "calendar", "name": "Calendar One"}]

    def test_distinct_providers_are_all_kept_in_first_seen_order(self) -> None:
        items: list[ConnectedIntegration] = [
            {"id": "gmail", "name": "Gmail"},
            {"id": "slack", "name": "Slack"},
            {"id": "notion", "name": "Notion"},
        ]

        assert _dedupe_by_provider(items) == items


@pytest.mark.unit
class TestProviderMetadataBlock:
    INTEGRATION_ID = "gmail"

    @staticmethod
    def _record(*accounts: IntegrationAccount, primary: str = "ca_1") -> UserIntegrationDocument:
        return make_integration_record(*accounts, user_id="user1", primary=primary)

    async def test_it_names_who_the_user_is_on_that_provider(self) -> None:
        """Two fields, not one: with a single entry the \\n joining them would be unobservable."""
        record = self._record(
            make_integration_account("ca_1", identity={"email": "ada@example.com", "login": "ada"})
        )
        with patch(
            "app.agents.context.fetchers.get_account_record", AsyncMock(return_value=record)
        ):
            rendered = await build_provider_metadata_block(self.INTEGRATION_ID, "user1")

        assert rendered == "USER CONTEXT FOR GMAIL:\n- email: ada@example.com\n- login: ada"

    async def test_several_accounts_are_listed_with_the_primary_and_the_rule_for_choosing(
        self,
    ) -> None:
        record = self._record(
            make_integration_account("ca_1", label="work@acme.com"),
            make_integration_account("ca_2", label="me@gmail.com", nickname="Personal"),
            make_integration_account(
                "ca_3", label="old@acme.com", status=IntegrationStatus.EXPIRED
            ),
            primary="ca_2",
        )
        with patch(
            "app.agents.context.fetchers.get_account_record", AsyncMock(return_value=record)
        ):
            rendered = await build_provider_metadata_block(self.INTEGRATION_ID, "user1")

        assert rendered == (
            "USER'S GMAIL ACCOUNTS:\n"
            '- "work@acme.com" (id ca_1)\n'
            '- "Personal" or "me@gmail.com" (id ca_2, default)\n'
            '- "old@acme.com" (id ca_3, expired)\n' + MULTI_ACCOUNT_INSTRUCTION
        )

    async def test_it_asks_about_this_user_on_this_integration(self) -> None:
        lookup = AsyncMock(return_value=None)
        with patch("app.agents.context.fetchers.get_account_record", lookup):
            await build_provider_metadata_block(self.INTEGRATION_ID, "user1")

        lookup.assert_awaited_once_with("user1", self.INTEGRATION_ID)

    async def test_an_unregistered_integration_is_never_looked_up(self) -> None:
        """An id that resolves to no integration has no accounts to ask about."""
        lookup = AsyncMock(
            return_value=self._record(make_integration_account("ca_1", identity={"email": "a@b.c"}))
        )
        with patch("app.agents.context.fetchers.get_account_record", lookup):
            rendered = await build_provider_metadata_block("not-a-real-integration", "user1")

        assert rendered == ""
        lookup.assert_not_awaited()

    async def test_one_account_without_an_identity_yields_no_block(self) -> None:
        record = self._record(make_integration_account("ca_1"))
        with patch(
            "app.agents.context.fetchers.get_account_record", AsyncMock(return_value=record)
        ):
            assert await build_provider_metadata_block(self.INTEGRATION_ID, "user1") == ""

    async def test_a_failed_lookup_is_visible_in_the_wide_event(self) -> None:
        async with captured_wide_event() as event:
            with patch(
                "app.agents.context.fetchers.get_account_record",
                AsyncMock(side_effect=RuntimeError("database down")),
            ):
                rendered = await build_provider_metadata_block(self.INTEGRATION_ID, "user1")

        assert rendered == ""
        (warning,) = event["warnings"]
        assert warning["msg"] == f"{LogTag.AGENT} Failed to read the integration's accounts"
        assert warning["integration_id"] == self.INTEGRATION_ID
        assert warning["user_id"] == "user1"
        assert warning["error"] == "database down"
        assert warning["error_type"] == "RuntimeError"


@pytest.mark.unit
class TestTrackedTodosBlock:
    async def test_the_requesting_user_and_bound_todo_reach_the_summary(self) -> None:
        """The user and this run's bound todo reach the summary; a dropped id pins nothing."""
        summary = AsyncMock(return_value="Tracked: ship the refactor")
        with patch(
            "app.services.tracked_todo_service.tracked_todo_service.get_active_tracked_summary",
            summary,
        ):
            block = await build_tracked_todos_block(
                ctx(user_id="user-7", active_todo_id="24156073041e8d168ed83fd2")
            )

        assert block == "Tracked: ship the refactor"
        summary.assert_awaited_once_with("user-7", active_todo_id="24156073041e8d168ed83fd2")

    async def test_failure_yields_no_block(self) -> None:
        with patch(
            "app.services.tracked_todo_service.tracked_todo_service.get_active_tracked_summary",
            AsyncMock(side_effect=RuntimeError("database down")),
        ):
            assert await build_tracked_todos_block(ctx()) == ""

    async def test_a_pinned_view_failing_yields_no_block(self) -> None:
        with patch(
            "app.services.tracked_todo_service.tracked_todo_service.get_active_tracked_summary",
            AsyncMock(side_effect=RuntimeError("database down")),
        ):
            assert (
                await build_tracked_todos_block(ctx(active_todo_id="24156073041e8d168ed83fd2"))
                == ""
            )


def _tracked_doc(todo_id: str, title: str) -> TodoDocument:
    now = datetime.now(UTC)
    return TodoDocument(
        id=todo_id,
        user_id="user1",
        title=title,
        labels=[GAIA_TRACKED_LABEL],
        created_at=now - timedelta(days=2),
        updated_at=now - timedelta(hours=1),
    )


@pytest.fixture
def repo_reads() -> Iterator[AsyncMock]:
    """Fake the repository's Postgres read with the cached_query cache seams faked.

    The active-tracked finder is generation-cached; these fakes stand in for the
    two Redis round trips (generation + query store) so the real decorator runs
    without Redis. Returns the _find spy, whose await count is the Postgres reads.
    """
    find = AsyncMock(return_value=[])
    generation = {"value": 1}
    store: dict[str, object] = {}

    async def _read_generation(_policy: object, _scope: str) -> int:
        return generation["value"]

    async def _get(key: str, model: object = None) -> object:
        return store.get(key)

    async def _set(key: str, value: object, ttl: int = 0, model: object = None) -> None:
        store[key] = value

    async def _bump(_policy: object, _scope: str) -> None:
        generation["value"] += 1

    with (
        patch.object(todo_repository, "_find", find),
        # The open sub-todo counts are an aggregation: no sub-todos here.
        patch.object(todo_repository, "_rows", AsyncMock(return_value=[])),
        patch("app.db.repositories.cache.read_generation", _read_generation),
        patch("app.db.repositories.cache.get_cache", _get),
        patch("app.db.repositories.cache.set_cache", _set),
        patch("app.db.repositories.cache.bump_generation", _bump),
    ):
        yield find


@pytest.mark.unit
class TestTrackedTodosListIsTheCachedRead:
    """Pin that the active-tracked list is the cached read.

    A bound turn reads the database once per generation instead of once per assembly, and
    the bound todo is still pinned in memory after the (possibly cached) fetch.
    """

    async def test_two_bound_turns_read_the_database_once_and_still_pin(
        self, repo_reads: AsyncMock
    ) -> None:
        repo_reads.return_value = [
            _tracked_doc("b75e015f04bde75854281e55", "Second"),
            _tracked_doc("24156073041e8d168ed83fd2", "Bound"),
        ]

        first = await build_tracked_todos_block(ctx(active_todo_id="24156073041e8d168ed83fd2"))
        second = await build_tracked_todos_block(ctx(active_todo_id="24156073041e8d168ed83fd2"))

        assert repo_reads.await_count == 1
        assert first == second
        lines = second.split("\n")
        assert lines[0] == "ACTIVE TRACKED TODOS:"
        assert lines[1].startswith('  ⭐ ACTIVE "Bound"')

    async def test_a_write_bumps_the_generation_and_the_next_turn_requeries(
        self, repo_reads: AsyncMock
    ) -> None:
        repo_reads.return_value = [_tracked_doc("24156073041e8d168ed83fd2", "Bound")]

        await build_tracked_todos_block(ctx(active_todo_id="24156073041e8d168ed83fd2"))
        await build_tracked_todos_block(
            ctx(active_todo_id="24156073041e8d168ed83fd2")
        )  # cached — no database read
        assert repo_reads.await_count == 1

        await cache.bump_generation(todo_repository.cache_policy, "user1")  # every write does
        await build_tracked_todos_block(ctx(active_todo_id="24156073041e8d168ed83fd2"))

        assert repo_reads.await_count == 2


@pytest.mark.unit
class TestCoreContextSingleFlight:
    """Pin that the two core-memory sections share one in-flight core fetch.

    They run in the same asyncio.gather, so they share rather than race; the
    registry's own eviction and loop-binding are pinned in test_request_coalescing.
    """

    async def test_both_core_sections_share_one_fetch(self) -> None:
        calls = 0

        async def _core(user_id: str) -> str:
            nonlocal calls
            calls += 1
            await quiet()
            return f"Docs.\n\n{AGENDA_HEADING}\n- ship it\n\n{RECENT_ACTIVITY_HEADING}\n- reviewed"

        with patch("app.memory.engine.memory_engine.get_core_context", _core):
            core_block, agenda_block, activity_block = await asyncio.gather(
                build_core_memory_block(ctx()),
                build_agenda_block(ctx()),
                build_recent_activity_block(ctx()),
            )

        assert calls == 1
        assert core_block == f"{CORE_MEMORY_HEADER}\nDocs."
        assert agenda_block == f"{AGENDA_HEADING}\n- ship it"
        assert activity_block == f"{RECENT_ACTIVITY_HEADING}\n{MEMORY_IS_PAST_NOTE}\n- reviewed"

    async def test_different_users_do_not_share_a_fetch(self) -> None:
        """Keyed by user, not just by loop, so one user's core never reaches another."""
        seen: list[str] = []

        async def _core(user_id: str) -> str:
            seen.append(user_id)
            await quiet()
            return f"docs-for-{user_id}"

        with patch("app.memory.engine.memory_engine.get_core_context", _core):
            block_a, block_b = await asyncio.gather(
                build_core_memory_block(ctx(user_id="user-a")),
                build_core_memory_block(ctx(user_id="user-b")),
            )

        assert sorted(seen) == ["user-a", "user-b"]
        assert "docs-for-user-a" in block_a
        assert "docs-for-user-b" in block_b

    async def test_sequential_assemblies_each_read_afresh(self) -> None:
        """Once the in-flight fetch resolves it is gone, so the next assembly reads afresh."""
        calls = 0

        async def _core(user_id: str) -> str:
            nonlocal calls
            calls += 1
            return "Docs."

        with patch("app.memory.engine.memory_engine.get_core_context", _core):
            await build_core_memory_block(ctx())
            await build_core_memory_block(ctx())

        assert calls == 2

    async def test_cancelling_one_waiter_leaves_the_shared_fetch_running(self) -> None:
        """A cancelled assembly must not abort the sibling awaiting the same core fetch."""
        started = asyncio.Event()

        async def _core(user_id: str) -> str:
            started.set()
            await quiet()
            return "Docs."

        with patch("app.memory.engine.memory_engine.get_core_context", _core):
            first = asyncio.ensure_future(build_core_memory_block(ctx()))
            second = asyncio.ensure_future(build_core_memory_block(ctx()))
            await started.wait()
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            assert await second == f"{CORE_MEMORY_HEADER}\nDocs."


@pytest.mark.unit
class TestNewUserGuidanceBlock:
    """The first-conversation playbooks: present only while the user is new, carrying only the needs they picked."""

    #: A ceiling, not a measurement — an edit that doubles the block should fail
    #: here rather than show up as a bill. Raised 3,400 -> 4,700 -> 6,600 -> 7,500
    #: as playbooks, persona-eval writing rules, and the connect-handoff line were added.
    MAX_BLOCK_CHARS = 7_500

    @staticmethod
    def _count(value: int) -> AsyncMock:
        return AsyncMock(return_value=value)

    def _patch_count(self, counter: AsyncMock) -> Any:
        return patch(
            "app.agents.context.fetchers.conversation_repository.count_non_onboarding", counter
        )

    async def test_renders_the_picked_needs_and_the_profession(self) -> None:
        with self._patch_count(self._count(1)):
            block = await build_new_user_guidance_block(
                ctx(user_preferences={"profession": "Founder", "needs": ["inbox"]})
            )
        assert NEED_PLAYBOOKS[OnboardingNeed.INBOX] in block
        assert "Founder" in block

    async def test_a_need_they_did_not_pick_never_reaches_the_model(self) -> None:
        """A user who ticked one box carries one playbook, not the catalogue they'd have to be told to ignore."""
        with self._patch_count(self._count(1)):
            block = await build_new_user_guidance_block(
                ctx(user_preferences={"profession": "Student", "needs": ["calendar"]})
            )
        assert NEED_PLAYBOOKS[OnboardingNeed.CALENDAR] in block
        assert NEED_PLAYBOOKS[OnboardingNeed.INBOX] not in block

    async def test_one_need_alone_is_enough_to_render(self) -> None:
        with self._patch_count(self._count(0)):
            assert await build_new_user_guidance_block(
                ctx(user_preferences={"profession": "Founder", "needs": ["grunt_work"]})
            )

    async def test_the_typed_need_reaches_the_model_in_their_words(self) -> None:
        with self._patch_count(self._count(1)):
            block = await build_new_user_guidance_block(
                ctx(
                    user_preferences={
                        "profession": "Founder",
                        "needs": ["inbox"],
                        "other_need": "chasing invoices",
                    }
                )
            )
        assert '"chasing invoices"' in block
        assert NEED_PLAYBOOKS[OnboardingNeed.INBOX] in block

    async def test_a_typed_need_alone_is_enough_to_render(self) -> None:
        with self._patch_count(self._count(1)):
            block = await build_new_user_guidance_block(
                ctx(user_preferences={"profession": "Founder", "other_need": "chasing invoices"})
            )
        assert block == build_new_user_guidance(NewUserFacts("Founder", [], "chasing invoices"))

    async def test_a_non_string_typed_need_is_ignored(self) -> None:
        with self._patch_count(self._count(1)):
            block = await build_new_user_guidance_block(
                ctx(user_preferences={"profession": "Founder", "needs": ["inbox"], "other_need": 7})
            )
        assert block == build_new_user_guidance(NewUserFacts("Founder", [OnboardingNeed.INBOX]))

    async def test_a_non_string_typed_need_is_passed_as_none_not_empty(self) -> None:
        """The playbook builder gets None, so it never renders an empty quote."""
        with (
            self._patch_count(self._count(1)),
            patch(
                "app.agents.context.fetchers.build_new_user_guidance", return_value="block"
            ) as build,
        ):
            await build_new_user_guidance_block(
                ctx(user_preferences={"profession": "Founder", "needs": ["inbox"], "other_need": 7})
            )
        build.assert_called_once_with(NewUserFacts("Founder", [OnboardingNeed.INBOX], None))

    async def test_past_the_first_conversations_one_line_keeps_what_they_came_for(self) -> None:
        with self._patch_count(self._count(NEW_USER_CONVERSATION_LIMIT + 1)):
            block = await build_new_user_guidance_block(
                ctx(
                    user_preferences={
                        "profession": "Founder",
                        "needs": ["inbox"],
                        "other_need": "chasing invoices",
                    }
                )
            )
        came_for = f'{NEED_PHRASES[OnboardingNeed.INBOX]}; in their own words, "chasing invoices"'
        assert came_for in block
        assert NEED_PLAYBOOKS[OnboardingNeed.INBOX] not in block

    async def test_the_last_new_conversation_still_renders(self) -> None:
        """Pins the boundary: an off-by-one here silently drops the block a conversation early."""
        with self._patch_count(self._count(NEW_USER_CONVERSATION_LIMIT)):
            assert await build_new_user_guidance_block(
                ctx(user_preferences={"profession": "Founder", "needs": ["inbox"]})
            )

    async def test_no_needs_means_no_block_and_no_lookup(self) -> None:
        """Users who predate the signup questions must not pay for the count."""
        counter = self._count(0)
        with self._patch_count(counter):
            assert (
                await build_new_user_guidance_block(ctx(user_preferences={"profession": "Founder"}))
                == ""
            )
        counter.assert_not_awaited()

    async def test_no_preferences_at_all_means_no_block(self) -> None:
        assert await build_new_user_guidance_block(ctx()) == ""

    async def test_an_unknown_need_is_skipped_rather_than_dropping_the_block(self) -> None:
        with self._patch_count(self._count(1)):
            block = await build_new_user_guidance_block(
                ctx(user_preferences={"profession": "Founder", "needs": ["telepathy", "reminders"]})
            )
        assert NEED_PLAYBOOKS[OnboardingNeed.REMINDERS] in block

    async def test_a_skipped_need_names_itself_in_the_wide_event(self) -> None:
        """The warning is the only trace that a rename left users unserved — silently dropping looks identical to never picking it."""
        async with captured_wide_event() as event:
            with self._patch_count(self._count(1)):
                await build_new_user_guidance_block(
                    ctx(
                        user_preferences={
                            "profession": "Founder",
                            "needs": ["telepathy", "reminders"],
                        }
                    )
                )

        assert event["warnings"] == [
            {
                "msg": "Unknown onboarding need in preferences",
                "need": "telepathy",
                "error_type": "ValueError",
                "error": ANY,
            }
        ]

    async def test_a_user_with_no_profession_still_gets_their_playbooks(self) -> None:
        """The profession is optional; its absence must not leak a placeholder into the prompt."""
        with self._patch_count(self._count(1)):
            block = await build_new_user_guidance_block(ctx(user_preferences={"needs": ["inbox"]}))
        assert block == build_new_user_guidance(NewUserFacts("", [OnboardingNeed.INBOX]))

    async def test_a_failed_count_yields_no_block(self) -> None:
        with self._patch_count(AsyncMock(side_effect=RuntimeError("database down"))):
            assert (
                await build_new_user_guidance_block(
                    ctx(user_preferences={"profession": "Founder", "needs": ["inbox"]})
                )
                == ""
            )

    async def test_a_failed_count_is_visible_in_the_wide_event(self) -> None:
        async with captured_wide_event() as event:
            with self._patch_count(AsyncMock(side_effect=RuntimeError("database down"))):
                await build_new_user_guidance_block(
                    ctx(
                        user_id="user-9",
                        user_preferences={"profession": "Founder", "needs": ["inbox"]},
                    )
                )

        assert event["warnings"] == [
            {
                "msg": "Error counting conversations for new-user guidance",
                "error": "database down",
                "error_type": "RuntimeError",
                "user_id": "user-9",
            }
        ]

    async def test_the_conversation_count_is_scoped_to_this_user(self) -> None:
        """Counting someone else's conversations would keep the block alive past the point this user stopped being new."""
        counter = self._count(1)
        with self._patch_count(counter):
            await build_new_user_guidance_block(
                ctx(
                    user_id="user-9", user_preferences={"profession": "Founder", "needs": ["inbox"]}
                )
            )
        counter.assert_awaited_once_with("user-9")

    async def test_every_need_has_a_playbook(self) -> None:
        assert set(NEED_PLAYBOOKS) == set(OnboardingNeed)

    async def test_each_playbook_is_its_own_bullet_line(self) -> None:
        """Two needs are two lines; run together, the model reads one malformed bullet instead of two instructions."""
        with self._patch_count(self._count(1)):
            block = await build_new_user_guidance_block(
                ctx(user_preferences={"profession": "Founder", "needs": ["inbox", "reminders"]})
            )
        assert (
            f"- {NEED_PLAYBOOKS[OnboardingNeed.INBOX]}\n- {NEED_PLAYBOOKS[OnboardingNeed.REMINDERS]}"
            in block
        )

    async def test_a_user_who_skipped_the_profession_is_addressed_as_a_person(self) -> None:
        """The template interpolates the profession twice; an unset Q1 must render a plain noun, not an empty hole."""
        with self._patch_count(self._count(1)):
            block = await build_new_user_guidance_block(ctx(user_preferences={"needs": ["inbox"]}))
        assert block.startswith("SOMEONE NEW (you just met this person)")
        assert "the way a person talks" in block

    async def test_no_needs_renders_nothing_rather_than_a_headerless_block(self) -> None:
        """A block with an empty playbook list is the generic coaching this section exists to replace, so it must be empty string."""
        assert build_new_user_guidance(NewUserFacts("Founder", [])) == ""

    CHIPS = ("Find investors", "Hire someone")

    def _patch_seeded(self, chips: tuple[str, ...] | None = None) -> Any:
        return patch(
            "app.agents.context.fetchers.seeded_chips",
            AsyncMock(return_value=list(chips or ())),
        )

    @staticmethod
    def _in_thread(**overrides: Any) -> SectionContext:
        """Build a comms turn inside the user's welcome thread, conv-1."""
        prefs = {"profession": "Founder", "needs": ["inbox"]}
        onboarding = overrides.pop(
            "onboarding",
            OnboardingSubdocument(
                getting_started_conversation_id="conv-1",
                preferences=OnboardingPreferences(
                    profession="Founder", needs=[OnboardingNeed.INBOX]
                ),
            ),
        )
        base = ctx(user_id="user-9", user_preferences=prefs)
        return replace(base, **{"conversation_id": "conv-1", "onboarding": onboarding, **overrides})

    async def test_the_welcome_thread_quotes_back_the_jobs_it_offered(self) -> None:
        """Read through the one reader the paywall uses too, with the stored answers."""
        with self._patch_count(self._count(1)), self._patch_seeded(self.CHIPS) as read:
            turn = self._in_thread()
            block = await build_new_user_guidance_block(turn)

        assert turn.onboarding is not None
        read.assert_awaited_once_with("user-9", turn.onboarding.preferences)
        assert 'offering these jobs as chips: "Find investors", "Hire someone"' in block

    async def test_any_other_thread_carries_no_chips_rule_and_reads_nothing(self) -> None:
        with self._patch_count(self._count(2)), self._patch_seeded(self.CHIPS) as read:
            block = await build_new_user_guidance_block(self._in_thread(conversation_id="conv-2"))

        assert block
        assert "offering these jobs as chips" not in block
        read.assert_not_awaited()

    async def test_a_failed_chips_read_keeps_the_block_and_names_the_cause(self) -> None:
        async with captured_wide_event() as event:
            with (
                self._patch_count(self._count(1)),
                patch(
                    "app.agents.context.fetchers.seeded_chips",
                    AsyncMock(side_effect=RuntimeError("database down")),
                ),
            ):
                block = await build_new_user_guidance_block(self._in_thread())

        assert NEED_PLAYBOOKS[OnboardingNeed.INBOX] in block
        assert event["warnings"] == [
            {
                "msg": "Error reading the welcome chips for new-user guidance",
                "error": "database down",
                "error_type": "RuntimeError",
                "user_id": "user-9",
            }
        ]

    async def test_what_their_mail_said_reaches_the_prompt_once_the_pipeline_finished(
        self,
    ) -> None:
        onboarding = OnboardingSubdocument(
            bio_status=BioStatus.COMPLETED,
            user_bio="  Runs his inbox like a control tower.  ",
            triage_summary={"summary": "Mostly vendor alerts and two investor threads."},
        )
        with self._patch_count(self._count(1)), self._patch_seeded():
            block = await build_new_user_guidance_block(self._in_thread(onboarding=onboarding))

        assert block.endswith(
            "never recite it:\n"
            "- Their inbox: Mostly vendor alerts and two investor threads.\n"
            "- How they work, from their sent mail: Runs his inbox like a control tower."
        )

    async def test_a_portrait_alone_still_renders_under_the_header(self) -> None:
        """An inbox the pipeline could not summarise must not take the portrait down with it."""
        block = build_new_user_guidance(
            NewUserFacts(
                "Founder", [OnboardingNeed.INBOX], mail_portrait="Answers in numbered steps."
            )
        )

        assert block.endswith(
            "What their mail already told you (read when they connected Gmail). Use it to make "
            "offers specific to them; never recite it:\n"
            "- How they work, from their sent mail: Answers in numbered steps."
        )

    @pytest.mark.parametrize("status", [BioStatus.PENDING, BioStatus.NO_GMAIL, None])
    async def test_mail_facts_wait_for_the_pipeline_to_finish(
        self, status: BioStatus | None
    ) -> None:
        """A pending or placeholder bio is not something their mail said."""
        onboarding = OnboardingSubdocument(
            bio_status=status, user_bio="placeholder", triage_summary={"summary": "partial"}
        )
        with self._patch_count(self._count(1)), self._patch_seeded():
            block = await build_new_user_guidance_block(self._in_thread(onboarding=onboarding))

        assert "What their mail already told you" not in block

    async def test_the_block_is_the_template_filled_with_every_one_of_its_slots(self) -> None:
        """Asserted whole rather than by substring: a slot filled with the wrong value still renders a plausible-looking block."""
        block = build_new_user_guidance(
            NewUserFacts("Founder", [OnboardingNeed.INBOX], seeded_chips=self.CHIPS)
        )

        assert block == NEW_USER_GUIDANCE_TEMPLATE.format(
            profession="Founder",
            playbooks=f"- {NEED_PLAYBOOKS[OnboardingNeed.INBOX]}",
            target=TARGET_REPLY_EXAMPLE,
            mail="",
            seeded=SEEDED_CHIPS_RULE.format(chips='"Find investors", "Hire someone"'),
        )

    async def test_no_chips_closes_the_slot_up_entirely(self) -> None:
        """Any residue of the rule reads to the model as a choice it offered."""
        block = build_new_user_guidance(NewUserFacts("Founder", [OnboardingNeed.INBOX]))

        assert block == NEW_USER_GUIDANCE_TEMPLATE.format(
            profession="Founder",
            playbooks=f"- {NEED_PLAYBOOKS[OnboardingNeed.INBOX]}",
            target=TARGET_REPLY_EXAMPLE,
            mail="",
            seeded="",
        )

    async def test_the_worst_case_block_stays_within_budget(self) -> None:
        """The longest playbooks at the pick cap, a typed need, four chips and both mail facts."""
        longest = sorted(OnboardingNeed, key=lambda n: len(NEED_PLAYBOOKS[n]), reverse=True)
        block = build_new_user_guidance(
            NewUserFacts(
                "Founder",
                longest[:NEEDS_MAX_SELECTION],
                "chasing invoices",
                seeded_chips=(
                    "Find investors",
                    "Fix my marketing",
                    "Hire someone",
                    "Write my pitch",
                ),
                inbox_summary="x" * 300,
                mail_portrait="y" * 300,
            )
        )
        assert len(block) <= self.MAX_BLOCK_CHARS, f"guidance block grew to {len(block)} chars"


@pytest.mark.unit
class TestWorkspaceSessionBanner:
    async def test_states_both_the_directory_and_the_public_url(self) -> None:
        """Missing either the directory or the URL base makes the agent guess, and a wrong path is a silent failure."""
        banner = await build_workspace_session_banner(
            SectionContext(tier=AgentTier.EXECUTOR, vfs_session_id="sess-1")
        )

        assert banner == (
            f"Session directory: {session_dir('sess-1')}\n"
            "Public artifact URL: a file at `artifacts/<name>` is served at "
            f"{FILE_LINKS.artifact_base('sess-1')}/<name>"
        )

    async def test_no_vfs_session_id_never_guesses_a_directory(self) -> None:
        """A fallback to thread_id would name executor_<conv>, outside the directory the artifact watcher scans."""
        banner = await build_workspace_session_banner(
            SectionContext(tier=AgentTier.EXECUTOR, vfs_session_id=None)
        )

        assert banner == ""


@pytest.mark.unit
class TestActiveTodoBanner:
    async def test_it_states_the_binding_the_write_target_and_the_escape_hatch(self) -> None:
        """Asserting only two substrings let the rest rot into nonsense unnoticed."""
        todo = TodoDocument(
            id="66f838cc8829054e5f10e407", user_id="user1", title="Ship the refactor"
        )
        with patch("app.db.repositories.todos.todo_repository.get", AsyncMock(return_value=todo)):
            banner = await build_active_todo_banner(ctx(active_todo_id=todo.id))

        assert banner == format_active_todo_banner(todo)
        assert banner == (
            "🎯 ACTIVE TODO (this run is bound to this todo)\n"
            "   id: 66f838cc8829054e5f10e407\n"
            "   title: Ship the refactor\n"
            "   files: /workspace/gaia-tasks/ship-the-refactor-5f10e407/canvas.md, "
            "/workspace/gaia-tasks/ship-the-refactor-5f10e407/activity.md\n"
            "\n"
            "   Default write target for this turn: this todo's files.\n"
            "   - Read canvas.md first. Its Standing rules are the user's instructions for this "
            "todo: obey every one over your own defaults.\n"
            "   - Record progress and outcomes as a dated entry at the end "
            "of activity.md; keep Current State in canvas.md true; learnings go in canvas.md.\n"
            "   - Use `add_memory(...)` ONLY for durable cross-cutting facts unrelated to this "
            "todo (rare).\n"
            "   - To work on a different todo, you must reference it explicitly by id."
        )

    def test_a_todo_keeping_observations_names_that_file_too(self) -> None:
        todo = TodoDocument(
            id="66f838cc8829054e5f10e407",
            user_id="user1",
            title="Inbox desk",
            observations_content="# Observations\n",
        )

        assert (
            "   files: /workspace/gaia-tasks/inbox-desk-5f10e407/canvas.md, "
            "/workspace/gaia-tasks/inbox-desk-5f10e407/activity.md, "
            "/workspace/gaia-tasks/inbox-desk-5f10e407/observations.md\n"
        ) in format_active_todo_banner(todo)

    def test_an_untitled_todo_still_renders_a_usable_banner(self) -> None:
        """A blank title would leave the line dangling; the agent still needs the id, the part it acts on."""
        banner = format_active_todo_banner(
            TodoDocument(id="cadd8afa5e959dcca4cf5e96", user_id="user1", title="")
        )

        assert "   id: cadd8afa5e959dcca4cf5e96\n" in banner
        assert "   title: Untitled\n" in banner

    async def test_it_reads_the_bound_todo_scoped_to_its_owner(self) -> None:
        """Unscoped, a guessed id would surface another user's todo."""
        get = AsyncMock(return_value=None)
        with patch("app.db.repositories.todos.todo_repository.get", get):
            await build_active_todo_banner(
                ctx(user_id="user-7", active_todo_id="24156073041e8d168ed83fd2")
            )

        get.assert_awaited_once_with("24156073041e8d168ed83fd2", user_id="user-7")

    async def test_a_missing_todo_yields_no_banner(self) -> None:
        with patch("app.db.repositories.todos.todo_repository.get", AsyncMock(return_value=None)):
            assert await build_active_todo_banner(ctx(active_todo_id="gone")) == ""

    async def test_failure_yields_no_banner(self) -> None:
        with patch(
            "app.db.repositories.todos.todo_repository.get",
            AsyncMock(side_effect=RuntimeError("database down")),
        ):
            assert (
                await build_active_todo_banner(ctx(active_todo_id="24156073041e8d168ed83fd2")) == ""
            )

    async def test_failure_is_visible_in_the_wide_event(self) -> None:
        async with captured_wide_event() as event:
            with patch(
                "app.db.repositories.todos.todo_repository.get",
                AsyncMock(side_effect=RuntimeError("database down")),
            ):
                await build_active_todo_banner(ctx(active_todo_id="24156073041e8d168ed83fd2"))

        assert event["warnings"] == [
            {"msg": "active_todo_banner_fetch_failed", "error": "database down"}
        ]


@pytest.mark.unit
class TestBackgroundBanner:
    async def test_a_background_run_is_told_no_human_is_reading(self) -> None:
        banner = await build_background_banner(ctx(execution_mode="background"))

        assert "BACKGROUND EXECUTION" in banner

    async def test_an_interactive_run_gets_no_banner(self) -> None:
        assert await build_background_banner(ctx()) == ""


@pytest.mark.unit
class TestASectionDeclinesWhenItsContextIsAbsent:
    """Every source below is patched to return real content on purpose: left unpatched, a broken precondition would raise and be swallowed into the same "" these tests assert, passing whether the guard worked or not."""

    async def test_no_user_means_no_core_memory(self) -> None:
        with patch(
            "app.memory.engine.memory_engine.get_core_context",
            AsyncMock(return_value="- Ships on Fridays"),
        ):
            assert await build_core_memory_block(ctx(user_id=None)) == ""

    @pytest.mark.parametrize("missing", [{"user_id": None}, {"query": None}])
    async def test_recall_needs_both_a_user_and_a_query(self, missing: _Missing) -> None:
        results = MemorySearchResult(memories=[memory("User likes coffee")], total_count=1)
        with patch("app.memory.engine.memory_engine.recall", AsyncMock(return_value=results)):
            assert await build_memory_recall_block(ctx(**missing)) == ""

    async def test_no_query_means_no_knowledge_lookup(self) -> None:
        with patch(
            "app.agents.context.fetchers.search_knowledge",
            AsyncMock(return_value=[knowledge("Gaia can manage calendar")]),
        ):
            assert await build_gaia_knowledge_block(ctx(query=None)) == ""

    async def test_no_user_means_no_tracked_todos(self) -> None:
        with patch(
            "app.services.tracked_todo_service.tracked_todo_service.get_active_tracked_summary",
            AsyncMock(return_value="Tracked: ship the refactor"),
        ):
            assert await build_tracked_todos_block(ctx(user_id=None)) == ""

    @pytest.mark.parametrize("missing", ["user_id", "active_todo_id"])
    async def test_the_active_todo_banner_needs_both_ids(self, missing: str) -> None:
        todo = TodoDocument(
            id="24156073041e8d168ed83fd2", user_id="user1", title="Ship the refactor"
        )
        ids: dict[str, str | None] = {
            "user_id": "user1",
            "active_todo_id": "24156073041e8d168ed83fd2",
            missing: None,
        }
        with patch("app.db.repositories.todos.todo_repository.get", AsyncMock(return_value=todo)):
            banner = await build_active_todo_banner(
                ctx(user_id=ids["user_id"], active_todo_id=ids["active_todo_id"])
            )
            assert banner == ""


@pytest.mark.unit
class TestSplitOffSection:
    """How the memory core is divided into its stable and churning halves."""

    def test_a_heading_splits_the_body_off_the_documents(self) -> None:
        before, body = _split_off_section(
            f"Loves espresso.\n\n{AGENDA_HEADING}\n- ship it", AGENDA_HEADING
        )

        assert before == "Loves espresso."
        assert body == "\n- ship it"

    def test_a_heading_that_opens_the_core_leaves_nothing_stable(self) -> None:
        """Requiring the blank line ahead of the heading previously filed a churning first section as stable."""
        before, body = _split_off_section(f"{AGENDA_HEADING}\n- ship it", AGENDA_HEADING)

        assert before == ""
        assert body == "\n- ship it"

    def test_a_heading_quoted_again_inside_the_body_splits_at_the_first_one(self) -> None:
        """Section bodies are user memory text and can repeat a heading; the split takes the first occurrence only."""
        before, body = _split_off_section(
            f"Loves espresso.\n\n{AGENDA_HEADING}\n- ship it\n\n{AGENDA_HEADING}\n- and again",
            AGENDA_HEADING,
        )

        assert before == "Loves espresso."
        assert body == f"\n- ship it\n\n{AGENDA_HEADING}\n- and again"

    def test_an_absent_heading_leaves_the_core_whole(self) -> None:
        before, body = _split_off_section("Loves espresso.", AGENDA_HEADING)

        assert before == "Loves espresso."
        assert body == ""


@pytest.mark.unit
class TestTheMemoryCoreSplit:
    """get_core_context renders documents, agenda and journal as one string; only the documents are byte-stable, so the three split across two slots."""

    @staticmethod
    def _core(core: str) -> Any:
        return patch(
            "app.memory.engine.memory_engine.get_core_context", AsyncMock(return_value=core)
        )

    async def test_the_documents_alone_are_the_stable_block(self) -> None:
        core = (
            "Loves espresso."
            f"\n\n{AGENDA_HEADING}\n- ship the cache work"
            f"\n\n{RECENT_ACTIVITY_HEADING}\n- reviewed a PR"
        )
        with self._core(core):
            assert await build_core_memory_block(ctx()) == f"{CORE_MEMORY_HEADER}\nLoves espresso."

    async def test_the_agenda_and_the_journal_are_the_volatile_block(self) -> None:
        core = (
            "Loves espresso."
            f"\n\n{AGENDA_HEADING}\n- ship the cache work"
            f"\n\n{RECENT_ACTIVITY_HEADING}\n- reviewed a PR"
        )
        with self._core(core):
            agenda = await build_agenda_block(ctx())
            activity = await build_recent_activity_block(ctx())

        assert agenda == f"{AGENDA_HEADING}\n- ship the cache work"
        assert activity == f"{RECENT_ACTIVITY_HEADING}\n{MEMORY_IS_PAST_NOTE}\n- reviewed a PR"

    async def test_a_core_with_no_documents_still_yields_its_volatile_half(self) -> None:
        """Filling the stable slot from "whatever came first" put a churning section in the cached prefix for unconsolidated users."""
        with self._core(f"{RECENT_ACTIVITY_HEADING}\n- reviewed a PR"):
            assert await build_core_memory_block(ctx()) == ""
            assert "- reviewed a PR" in await build_recent_activity_block(ctx())

    def test_the_agenda_does_not_swallow_the_journal(self) -> None:
        """Split from the back: get_core_context emits the agenda before the journal, so splitting on the agenda first would swallow the journal into it."""
        core = (
            "Loves espresso."
            f"\n\n{AGENDA_HEADING}\n- ship the cache work"
            f"\n\n{RECENT_ACTIVITY_HEADING}\n- reviewed a PR"
        )

        documents, agenda, activity = _split_core_context(core)

        assert documents == "Loves espresso."
        assert agenda == "\n- ship the cache work"
        assert activity == "\n- reviewed a PR"

    async def test_the_stable_documents_are_never_capped(self) -> None:
        """Truncating them would churn the cached prefix every time the core grew."""
        documents = "\n".join(f"- fact {i}" for i in range(500))
        with self._core(documents):
            block = await build_core_memory_block(ctx())

        assert block == f"{CORE_MEMORY_HEADER}\n{documents}"

    async def test_a_failed_core_read_costs_both_halves_and_nothing_else(self) -> None:
        with patch(
            "app.memory.engine.memory_engine.get_core_context",
            AsyncMock(side_effect=RuntimeError("redis down")),
        ):
            assert await build_core_memory_block(ctx()) == ""
            assert await build_agenda_block(ctx()) == ""
            assert await build_recent_activity_block(ctx()) == ""

    async def test_an_empty_core_yields_no_blocks_at_all(self) -> None:
        """Both halves of the split come back empty, rather than one manufacturing a header over nothing."""
        with self._core(""):
            assert await build_core_memory_block(ctx()) == ""
            assert await build_agenda_block(ctx()) == ""
            assert await build_recent_activity_block(ctx()) == ""

    async def test_a_long_agenda_and_journal_both_survive_whole(self) -> None:
        """No section is clipped: what a provider caches is decided by where the volatile block sits, not by how long it is."""
        agenda = "\n".join(f"- commitment {i}" for i in range(200))
        journal = "\n".join(f"- did thing {i}" for i in range(200))
        core = (
            f"Loves espresso.\n\n{AGENDA_HEADING}\n{agenda}\n\n{RECENT_ACTIVITY_HEADING}\n{journal}"
        )
        with self._core(core):
            agenda_block = await build_agenda_block(ctx())
            activity_block = await build_recent_activity_block(ctx())

        assert agenda_block == f"{AGENDA_HEADING}\n{agenda}"
        assert activity_block == f"{RECENT_ACTIVITY_HEADING}\n{MEMORY_IS_PAST_NOTE}\n{journal}"


@pytest.mark.unit
class TestNoVolatileSectionIsClipped:
    """Every fetched section reaches the model whole — the prompt cache is won by slot ordering, not by shortening what the agent sees."""

    async def test_a_long_recall_keeps_every_memory(self) -> None:
        memories = [memory("m" * 200, mentioned="2026-02-01") for _ in range(10)]
        with patch(
            "app.memory.engine.memory_engine.recall",
            AsyncMock(return_value=MemorySearchResult(memories=memories)),
        ):
            block = await build_memory_recall_block(ctx())

        notes = "\n".join("- " + "m" * 200 + " [mentioned 2026-02-01]" for _ in range(10))
        assert block == f"{MEMORY_RECALL_HEADER}\n{notes}"

    async def test_a_long_knowledge_result_is_rendered_whole(self) -> None:
        with patch(
            "app.agents.context.fetchers.search_knowledge",
            AsyncMock(return_value=[knowledge("k" * 400)]),
        ):
            block = await build_gaia_knowledge_block(ctx(query="what can you do?"))

        assert block == f"{GAIA_KNOWLEDGE_HEADER}\n- {'k' * 400}"

    async def test_ordinary_queries_and_trivial_acks_skip_knowledge_and_recall(self) -> None:
        search = AsyncMock(return_value=[knowledge("irrelevant")])
        fast = AsyncMock(return_value=[])
        with (
            patch("app.agents.context.fetchers.search_knowledge", search),
            patch("app.agents.context.fetchers.fast_recall.fast_recall", fast),
        ):
            for ordinary in ("email Priya", "what's on my calendar", "book flights to Tokyo"):
                assert await build_gaia_knowledge_block(ctx(query=ordinary)) == ""
            for ack in ("ok", "thanks!", "👍"):
                assert await build_fast_recall_block(ctx(query=ack)) == ""
                assert await build_said_before_block(ctx(query=ack)) == ""
                assert await build_gaia_knowledge_block(ctx(query=ack)) == ""
        search.assert_not_awaited()
        fast.assert_not_awaited()

    async def test_tracked_todos_strip_workspace_paths_for_comms_only(self) -> None:
        raw = "- Ship launch | ID: t1 | files: /workspace/gaia-tasks/t1-ship/ | active"
        with patch(
            "app.services.tracked_todo_service.tracked_todo_service.get_active_tracked_summary",
            AsyncMock(return_value=raw),
        ):
            comms = await build_tracked_todos_block(ctx(active_todo_id="t1"))
            worker = await build_tracked_todos_block(
                replace(ctx(active_todo_id="t1"), tier=AgentTier.EXECUTOR)
            )
        assert "/workspace/gaia-tasks/" not in comms
        assert comms == "- Ship launch | ID: t1 | active"
        assert "/workspace/gaia-tasks/t1-ship/" in worker

    async def test_a_long_todo_summary_is_rendered_whole(self) -> None:
        with patch(
            "app.services.tracked_todo_service.tracked_todo_service.get_active_tracked_summary",
            AsyncMock(return_value="t" * 400),
        ):
            block = await build_tracked_todos_block(ctx(active_todo_id="todo-1"))

        assert block == "t" * 400


@pytest.mark.unit
class TestOpenItemsBlock:
    def _item(
        self,
        item_id: str = "ap_1",
        summary: str = "Send it",
        created_at: datetime | None = None,
        number: int | None = 1,
        kind: OpenItemKind = OpenItemKind.APPROVAL,
    ) -> OpenItem:
        return OpenItem(
            id=item_id,
            kind=kind,
            owner="this chat",
            summary=summary,
            created_at=datetime.now(UTC) - timedelta(days=3) if created_at is None else created_at,
            expires_at=None,
            number=number,
        )

    def _ctx(
        self, conversation_id: str | None = "c1", tier: AgentTier = AgentTier.EXECUTOR
    ) -> SectionContext:
        return SectionContext(tier=tier, user_id="u1", conversation_id=conversation_id)

    async def _render(self, items: list[OpenItem], tier: AgentTier = AgentTier.EXECUTOR) -> str:
        with patch(
            "app.agents.context.fetchers.open_items", new=AsyncMock(return_value=items)
        ) as read:
            text = await build_open_items_block(self._ctx(tier=tier))
        read.assert_awaited_once_with("u1", "c1")
        return text

    async def test_a_worker_reads_each_item_with_its_number_age_and_the_revoke_rule(self) -> None:
        question = self._item("q1", "Which calendar?", number=None, kind=OpenItemKind.QUESTION)
        text = await self._render([self._item(), self._item("ap_2", "File it", number=2), question])

        assert text == (
            f"{OPEN_ITEMS_HEADER}\n"
            "- [1] id=ap_1 | approval | asked 3d | Send it\n"
            "- [2] id=ap_2 | approval | asked 3d | File it\n"
            "- id=q1 | question | asked 3d | Which calendar?\n" + OPEN_ITEMS_REVOKE_LINE
        )

    async def test_an_item_shows_what_it_is_about_and_what_it_offered(self) -> None:
        about = replace(
            self._item("q1", "Was that login you?", number=None, kind=OpenItemKind.QUESTION),
            about="Snapchat",
            choices=("Yes", "No"),
        )
        text = await self._render([about])

        assert text.splitlines()[1] == (
            "- id=q1 | question | asked 3d | about Snapchat | offers Yes / No | Was that login you?"
        )

    async def test_an_approval_shows_its_app_and_its_calls_title_as_its_names(self) -> None:
        named = replace(self._item(), about="Gmail", titles=("Q3",))
        text = await self._render([named])

        assert (
            text.splitlines()[1]
            == "- [1] id=ap_1 | approval | asked 3d | about Gmail / Q3 | Send it"
        )

    async def test_comms_is_told_to_answer_with_the_tool(self) -> None:
        text = await self._render([self._item()], tier=AgentTier.COMMS)

        assert text.splitlines()[-1] == OPEN_ITEMS_ANSWER_LINE
        assert "answer_open_item" in OPEN_ITEMS_ANSWER_LINE

    @pytest.mark.parametrize(
        ("age", "bucket"),
        [
            (timedelta(hours=1), "today"),
            (timedelta(days=1, hours=1), "1d"),
            (timedelta(days=4, hours=2), "4d"),
        ],
    )
    async def test_age_is_bucketed_to_the_day(self, age: timedelta, bucket: str) -> None:
        text = await self._render([self._item(created_at=datetime.now(UTC) - age)])

        assert f"- [1] id=ap_1 | approval | asked {bucket} | Send it" in text.splitlines()

    async def test_caps_at_the_limit_with_overflow_count(self) -> None:
        items = [self._item(f"ap_{i}", f"s{i}", number=i + 1) for i in range(OPEN_ITEMS_SHOWN + 2)]

        lines = (await self._render(items)).splitlines()

        assert lines[-2:] == ["(+2 more open)", OPEN_ITEMS_REVOKE_LINE]
        assert [line.split(" | ")[0] for line in lines[1 : OPEN_ITEMS_SHOWN + 1]] == [
            f"- [{i + 1}] id=ap_{i}" for i in range(OPEN_ITEMS_SHOWN)
        ]

    async def test_exactly_the_limit_carries_no_overflow_line(self) -> None:
        items = [self._item(f"ap_{i}") for i in range(OPEN_ITEMS_SHOWN)]

        lines = (await self._render(items)).splitlines()

        assert len(lines) == OPEN_ITEMS_SHOWN + 2
        assert not any("more open" in line for line in lines)

    async def test_empty_and_missing_conversation_render_empty(self) -> None:
        with patch(
            "app.agents.context.fetchers.open_items", new=AsyncMock(return_value=[])
        ) as read:
            assert await build_open_items_block(self._ctx()) == ""
            assert await build_open_items_block(self._ctx(None)) == ""
            read.assert_awaited_once()

    async def test_a_failed_read_renders_empty_and_is_logged_as_an_error(self) -> None:
        async with captured_wide_event() as event:
            with patch(
                "app.agents.context.fetchers.open_items",
                new=AsyncMock(side_effect=ConnectionError("database down")),
            ):
                text = await build_open_items_block(self._ctx())

        assert text == ""
        assert [error["msg"] for error in event["errors"]] == ["open_items_fetch_failed"]
