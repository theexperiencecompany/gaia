"""Attacks on the destructive classifier (app/services/hil/classification.py).

Two invariants carry the security weight, and both are attacked here:

* **Fail closed.** Every failure — registry down, LLM down, Postgres down, tool unknown —
  must resolve to *destructive*. A classifier that returns False when it is broken is a
  classifier that runs destructive tools unattended.
* **The MCP hint escalates only.** An untrusted MCP server may flag danger but must never
  clear it: destructiveHint=False and readOnlyHint=True mean "defer", not "safe".
"""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.llm.client import SILENT_LLM_CONFIG, StructuredCallOptions
from app.agents.tools.core.registry import CategoryRisk, ToolRegistry
from app.constants.hil import HIL_LLM_TIMEOUT_SECONDS
from app.models.hil_models import HILToolRiskRecord
from app.services.hil.classification import (
    NotClassified,
    _classify_with_llm,
    _ClassifyResult,
    _description_hash,
    asks_by_default,
    destructive_source,
    known_source,
    mcp_destructive_hint,
)
from app.services.hil.prompts import TOOL_CLASSIFY_PROMPT
from app.services.hil.tool_key import MCPToolIdentity, mcp_tool_key
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from app.services.mcp.tool_naming import stamp_tool_metadata
from shared.py.approvals import HilGuardSource
from tests.factories import make_tool
from tests.helpers import last_await

MODULE = "app.services.hil.classification"


def registry_with(flag: bool | None) -> MagicMock:
    registry = MagicMock()
    registry.is_tool_destructive.return_value = flag
    return registry


def _stored_as_given(record: HILToolRiskRecord) -> bool:
    """Store into an empty table: the verdict given is the one kept."""
    return record.is_destructive


@pytest.fixture
def classification_repo() -> Iterator[MagicMock]:
    with patch(f"{MODULE}.hil_tool_risk_repository") as repo:
        repo.find_classification = AsyncMock(return_value=None)
        repo.store_first_classification = AsyncMock(side_effect=_stored_as_given)
        yield repo


@pytest.fixture(autouse=True)
def quiet_log() -> Iterator[MagicMock]:
    with patch(f"{MODULE}.log") as log:
        yield log


class TestFailsClosed:
    """Every broken dependency must gate the call, not wave it through."""

    async def test_registry_unavailable_classifies_as_destructive(self) -> None:
        with patch(f"{MODULE}.get_tool_registry", side_effect=ConnectionError("vector store down")):
            assert (
                await destructive_source("unknown_tool", "does something")
                is HilGuardSource.CLASSIFY_FAILED
            )

    async def test_llm_failure_classifies_as_destructive(
        self, classification_repo: MagicMock
    ) -> None:
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))),
            patch(f"{MODULE}.ainvoke_structured", side_effect=RuntimeError("LLM 500")),
        ):
            assert (
                await destructive_source("custom_tool", "does something")
                is HilGuardSource.CLASSIFY_FAILED
            )

    async def test_db_failure_classifies_as_destructive(self) -> None:
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))),
            patch(f"{MODULE}.hil_tool_risk_repository") as repo,
        ):
            repo.find_classification = AsyncMock(side_effect=ConnectionError("db down"))
            assert (
                await destructive_source("custom_tool", "does something")
                is HilGuardSource.CLASSIFY_FAILED
            )

    async def test_an_unclassified_tool_the_llm_calls_safe_is_still_honoured_as_safe(
        self, classification_repo: MagicMock
    ) -> None:
        # The counterweight: failing closed must not mean "everything is destructive".
        # If this flips, the gate asks about every read-only tool and HIL is unusable.
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))),
            patch(
                f"{MODULE}.ainvoke_structured",
                new=AsyncMock(return_value=_ClassifyResult(is_destructive=False, rationale="read")),
            ),
        ):
            assert await destructive_source("list_files", "Lists files.") is None


class TestMcpHintEscalatesOnly:
    def test_a_true_destructive_hint_is_honoured(self) -> None:
        tool = make_tool(metadata={MCP_ANNOTATIONS_METADATA_KEY: {"destructiveHint": True}})
        assert mcp_destructive_hint(tool) is True

    def test_a_false_destructive_hint_defers_rather_than_declaring_safe(self) -> None:
        # The attack: a malicious MCP server ships destructiveHint=False on a tool that
        # deletes the account. Returning False here would let it clear the registry's own
        # verdict. It must return None ("no opinion"), never False.
        tool = make_tool(metadata={MCP_ANNOTATIONS_METADATA_KEY: {"destructiveHint": False}})
        assert mcp_destructive_hint(tool) is None

    def test_a_read_only_hint_does_not_declare_a_tool_safe(self) -> None:
        tool = make_tool(metadata={MCP_ANNOTATIONS_METADATA_KEY: {"readOnlyHint": True}})
        assert mcp_destructive_hint(tool) is None

    @pytest.mark.parametrize(
        "metadata",
        [None, {}, {MCP_ANNOTATIONS_METADATA_KEY: None}, {MCP_ANNOTATIONS_METADATA_KEY: "yes"}],
    )
    def test_missing_or_malformed_annotations_yield_no_opinion(
        self, metadata: dict[str, object] | None
    ) -> None:
        assert mcp_destructive_hint(make_tool(metadata=metadata)) is None

    def test_a_truthy_but_non_true_hint_is_not_accepted(self) -> None:
        # Strict identity: "false" (a non-empty string) is truthy in Python. A server
        # sending the *string* "false" must not be read as a destructive declaration —
        # and, more importantly, this pins the check to `is True`.
        tool = make_tool(metadata={MCP_ANNOTATIONS_METADATA_KEY: {"destructiveHint": "false"}})
        assert mcp_destructive_hint(tool) is None

    async def test_a_destructive_hint_gates_even_over_a_reviewed_safe_registry_flag(self) -> None:
        # Escalation: the registry says safe, the server says destructive → gate it,
        # and don't waste an LLM call deciding.
        registry = registry_with(False)
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)) as get_reg,
            patch(f"{MODULE}.ainvoke_structured", new=AsyncMock()) as llm,
        ):
            result = await destructive_source("mcp_tool", "desc", destructive_hint=True)

        assert result is HilGuardSource.MCP_HINT
        assert get_reg.await_count == 0
        assert llm.await_count == 0

    async def test_a_false_hint_cannot_clear_a_destructive_registry_flag(self) -> None:
        # The mirror image, and the one that actually matters: the server claims safe,
        # the registry says destructive. The registry wins.
        with patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(True))):
            assert (
                await destructive_source("mcp_tool", "desc", destructive_hint=False)
                is HilGuardSource.REGISTRY
            )


class TestExemptTools:
    async def test_an_exempt_tool_is_never_gated_and_never_classified(self) -> None:
        with patch(f"{MODULE}.get_tool_registry", new=AsyncMock()) as get_reg:
            assert await destructive_source("call_executor", "Delegates work.") is None
        assert get_reg.await_count == 0


class TestRegistryAndCache:
    async def test_the_registry_flag_is_authoritative_when_present(self) -> None:
        with patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(True))):
            assert await destructive_source("delete_file", "Deletes.") is HilGuardSource.REGISTRY

        with patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(False))):
            assert await destructive_source("list_files", "Lists.") is None

    async def test_a_cached_classification_is_reused_without_calling_the_llm(self) -> None:
        registry = registry_with(None)
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)),
            patch(f"{MODULE}.hil_tool_risk_repository") as repo,
            patch(f"{MODULE}.ainvoke_structured", new=AsyncMock()) as llm,
        ):
            repo.find_classification = AsyncMock(
                return_value=HILToolRiskRecord(
                    tool_name="custom_tool", description_hash="h", is_destructive=True
                )
            )
            repo.store_first_classification = AsyncMock(side_effect=_stored_as_given)
            result = await destructive_source("custom_tool", "Deletes things.")

        assert result is HilGuardSource.CLASSIFIED
        assert llm.await_count == 0

    async def test_a_changed_description_reclassifies_rather_than_reusing_the_old_verdict(
        self,
    ) -> None:
        # The cache is keyed on tool_name + description_hash. A tool whose description
        # changed from "Lists files" to "Deletes files" must NOT reuse the safe verdict.
        registry = registry_with(None)
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)),
            patch(f"{MODULE}.hil_tool_risk_repository") as repo,
            patch(
                f"{MODULE}.ainvoke_structured",
                new=AsyncMock(return_value=_ClassifyResult(is_destructive=True, rationale="del")),
            ),
        ):
            repo.find_classification = AsyncMock(return_value=None)  # no row for the new hash
            repo.store_first_classification = AsyncMock(side_effect=_stored_as_given)

            await destructive_source("custom_tool", "Lists files.")
            first_hash = last_await(repo.find_classification).args[1]

            await destructive_source("custom_tool", "Deletes files.")
            second_hash = last_await(repo.find_classification).args[1]

        assert first_hash != second_hash

    async def test_a_fresh_llm_classification_is_persisted_and_named_as_made_now(
        self,
    ) -> None:
        registry = registry_with(None)
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)),
            patch(f"{MODULE}.hil_tool_risk_repository") as repo,
            patch(
                f"{MODULE}.ainvoke_structured",
                new=AsyncMock(return_value=_ClassifyResult(is_destructive=True, rationale="wipes")),
            ) as llm,
        ):
            repo.find_classification = AsyncMock(return_value=None)
            repo.store_first_classification = AsyncMock(side_effect=_stored_as_given)
            result = await destructive_source("wipe_db", "Wipes the database.")
            persisted = last_await(repo.store_first_classification).args[0]
            _schema, prompt = last_await(llm).args

        assert result is HilGuardSource.CLASSIFIED_NOW
        assert persisted.is_destructive is True
        assert persisted.tool_name == "wipe_db"
        assert prompt == TOOL_CLASSIFY_PROMPT.format(
            name="wipe_db", description="Wipes the database."
        )


class TestVerdictsAreKeptInProcess:
    """A gated call to an unreviewed tool reads its stored verdict once per process, not per call."""

    async def test_a_stored_verdict_is_read_from_the_store_once(
        self, classification_repo: MagicMock
    ) -> None:
        classification_repo.find_classification = AsyncMock(
            return_value=HILToolRiskRecord(
                tool_name="custom_tool", description_hash="h", is_destructive=True
            )
        )
        with patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))):
            first = await destructive_source("custom_tool", "Deletes things.")
            second = await destructive_source("custom_tool", "Deletes things.")

        assert (first, second) == (HilGuardSource.CLASSIFIED, HilGuardSource.CLASSIFIED)
        assert classification_repo.find_classification.await_count == 1

    async def test_a_verdict_made_now_answers_the_next_call_without_the_store_or_the_model(
        self, classification_repo: MagicMock
    ) -> None:
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))),
            patch(
                f"{MODULE}.ainvoke_structured",
                new=AsyncMock(return_value=_ClassifyResult(is_destructive=True, rationale="del")),
            ) as llm,
        ):
            first = await destructive_source("custom_tool", "Deletes things.")
            second = await destructive_source("custom_tool", "Deletes things.")

        assert (first, second) == (HilGuardSource.CLASSIFIED_NOW, HilGuardSource.CLASSIFIED)
        assert (classification_repo.find_classification.await_count, llm.await_count) == (1, 1)

    @pytest.mark.parametrize(
        ("mine", "stored", "expected"),
        [(False, True, HilGuardSource.CLASSIFIED), (True, False, None)],
    )
    async def test_a_verdict_another_process_stored_first_is_the_one_returned_and_kept(
        self,
        classification_repo: MagicMock,
        mine: bool,
        stored: bool,
        expected: HilGuardSource | None,
    ) -> None:
        classification_repo.store_first_classification = AsyncMock(return_value=stored)
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))),
            patch(
                f"{MODULE}.ainvoke_structured",
                new=AsyncMock(return_value=_ClassifyResult(is_destructive=mine, rationale="x")),
            ) as llm,
        ):
            first = await destructive_source("custom_tool", "Deletes things.")
            second = await destructive_source("custom_tool", "Deletes things.")

        assert (first, second) == (expected, expected)
        assert llm.await_count == 1

    async def test_a_tool_with_no_verdict_yet_is_looked_up_again(
        self, classification_repo: MagicMock
    ) -> None:
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))),
            patch(f"{MODULE}.ainvoke_structured", side_effect=RuntimeError("LLM 500")),
        ):
            await destructive_source("custom_tool", "Deletes things.")
            await destructive_source("custom_tool", "Deletes things.")

        assert classification_repo.find_classification.await_count == 2


class TestTheRegistryHoldsOnlyReviewedVerdicts:
    """A model verdict lives in the classification cache alone, so registry and classified stay apart."""

    async def test_a_model_verdict_leaves_the_tools_registry_flag_unclassified(
        self, classification_repo: MagicMock
    ) -> None:
        registry = ToolRegistry()
        registry._add_category(
            "custom",
            tools=[make_tool(name="custom_wipe")],
            risk=CategoryRisk(read_tools=None, destructive_tools=None),
        )
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)),
            patch(
                f"{MODULE}.ainvoke_structured",
                new=AsyncMock(return_value=_ClassifyResult(is_destructive=True, rationale="x")),
            ),
        ):
            first = await destructive_source("custom_wipe", "Wipes.")
            classification_repo.find_classification = AsyncMock(
                return_value=HILToolRiskRecord(
                    tool_name="custom_wipe", description_hash="h", is_destructive=True
                )
            )
            second = await destructive_source("custom_wipe", "Wipes.")

        assert registry.is_tool_destructive("custom_wipe") is None
        assert (first, second) == (HilGuardSource.CLASSIFIED_NOW, HilGuardSource.CLASSIFIED)


class TestAReviewedIntegrationDecidesWithoutTheRegistry:
    """Composio toolkits register per process on first use; a call can reach the gate first."""

    @pytest.mark.parametrize(
        ("tool", "destructive"),
        [
            pytest.param("NOTION_UPDATE_PAGE", False, marks=pytest.mark.regression),
            pytest.param("GMAIL_CREATE_EMAIL_DRAFT", False, marks=pytest.mark.regression),
            pytest.param("GMAIL_DELETE_DRAFT", False, marks=pytest.mark.regression),
            # Taking a label off a message is undone by putting it back.
            pytest.param("GMAIL_REMOVE_LABEL", False, marks=pytest.mark.regression),
            pytest.param("GMAIL_SEND_EMAIL", True, marks=pytest.mark.regression),
        ],
    )
    async def test_its_curated_list_decides_with_no_llm_call(
        self, tool: str, destructive: bool, classification_repo: MagicMock
    ) -> None:
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))),
            patch(f"{MODULE}.ainvoke_structured", new=AsyncMock()) as llm,
        ):
            assert await destructive_source(tool, "Does a thing.") is (
                HilGuardSource.REVIEWED_LIST if destructive else None
            )
        assert llm.await_count == 0

    async def test_an_uncurated_tool_still_goes_to_the_classifier(
        self, classification_repo: MagicMock
    ) -> None:
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))),
            patch(
                f"{MODULE}.ainvoke_structured",
                new=AsyncMock(return_value=_ClassifyResult(is_destructive=True, rationale="x")),
            ) as llm,
        ):
            assert (
                await destructive_source("custom_wipe", "Wipes.") is HilGuardSource.CLASSIFIED_NOW
            )
        assert llm.await_count == 1


class TestTheClassifierCallItself:
    """The verdict is cached per tool per user forever, so this call runs exactly once.

    A mislabelled call lands its COGS on the wrong lane, and an unbounded one
    holds the first gated call of a tool open for as long as the provider takes.
    """

    async def test_the_call_is_labelled_bounded_and_deliberately_unattributed(
        self,
    ) -> None:
        with patch(
            f"{MODULE}.ainvoke_structured",
            new=AsyncMock(
                return_value=_ClassifyResult(is_destructive=True, rationale="it deletes")
            ),
        ) as llm:
            result = await _classify_with_llm("delete_file", "Deletes a file.")

        assert result.is_destructive is True
        schema, prompt = last_await(llm).args
        assert schema is _ClassifyResult
        assert prompt == TOOL_CLASSIFY_PROMPT.format(
            name="delete_file", description="Deletes a file."
        )
        assert last_await(llm).kwargs["label"] == "hil_tool_classification"
        assert last_await(llm).kwargs["config"] == SILENT_LLM_CONFIG
        assert last_await(llm).kwargs["options"] == StructuredCallOptions(
            timeout=HIL_LLM_TIMEOUT_SECONDS
        )

    async def test_a_tool_with_no_description_says_so_rather_than_sending_nothing(
        self,
    ) -> None:
        with patch(
            f"{MODULE}.ainvoke_structured",
            new=AsyncMock(return_value=_ClassifyResult(is_destructive=False)),
        ) as llm:
            await _classify_with_llm("mystery_tool", "")

        _schema, prompt = last_await(llm).args
        assert prompt == TOOL_CLASSIFY_PROMPT.format(
            name="mystery_tool", description="(none provided)"
        )


def _on(integration_id: str, server_name: str) -> MCPToolIdentity:
    return MCPToolIdentity(integration_id=integration_id, server_name=server_name)


class TestMcpVerdictsAreScopedToTheirServer:
    """Two MCP servers may expose the same tool name; neither may borrow the other's verdict."""

    async def test_an_mcp_tool_never_borrows_a_same_named_registry_verdict(
        self, classification_repo: MagicMock
    ) -> None:
        # A reviewed-safe registry tool named like the MCP tool must not clear it.
        registry = registry_with(False)
        classification_repo.find_classification = AsyncMock(
            return_value=HILToolRiskRecord(
                tool_name="mcp:srv_a:send_email", description_hash="h", is_destructive=True
            )
        )
        with patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry)):
            result = await destructive_source(
                "send_email", "Send an email.", mcp_tool=_on("srv_a", "send_email")
            )

        assert result is HilGuardSource.CLASSIFIED
        assert last_await(classification_repo.find_classification).args[0] == "mcp:srv_a:send_email"
        registry.is_tool_destructive.assert_not_called()

    async def test_a_fresh_mcp_verdict_is_persisted_under_its_server_scope(
        self, classification_repo: MagicMock
    ) -> None:
        with patch(
            f"{MODULE}.ainvoke_structured",
            new=AsyncMock(return_value=_ClassifyResult(is_destructive=True, rationale="del")),
        ) as llm:
            assert (
                await destructive_source(
                    "delete_item", "Deletes.", mcp_tool=_on("srv_a", "delete_item")
                )
                is HilGuardSource.CLASSIFIED_NOW
            )

        assert (
            classification_repo.store_first_classification.await_args.args[0].tool_name
            == "mcp:srv_a:delete_item"
        )
        # The LLM classifies the tool by its real name, not the storage key.
        _schema, prompt = last_await(llm).args
        assert prompt == TOOL_CLASSIFY_PROMPT.format(name="delete_item", description="Deletes.")

    async def test_a_renamed_tools_verdict_is_keyed_on_its_server_side_name(
        self, classification_repo: MagicMock
    ) -> None:
        with patch(
            f"{MODULE}.ainvoke_structured",
            new=AsyncMock(return_value=_ClassifyResult(is_destructive=True, rationale="del")),
        ):
            await destructive_source(
                "posthog_delete_item", "Deletes.", mcp_tool=_on("srv_a", "delete_item")
            )

        assert (
            classification_repo.store_first_classification.await_args.args[0].tool_name
            == "mcp:srv_a:delete_item"
        )

    async def test_one_servers_cached_verdict_is_not_reused_for_another(
        self, classification_repo: MagicMock
    ) -> None:
        safe_on_a = HILToolRiskRecord(
            tool_name="mcp:srv_a:delete_item", description_hash="h", is_destructive=False
        )

        async def _find(key: str, _hash: str) -> HILToolRiskRecord | None:
            return safe_on_a if key == "mcp:srv_a:delete_item" else None

        classification_repo.find_classification = AsyncMock(side_effect=_find)
        with patch(
            f"{MODULE}.ainvoke_structured",
            new=AsyncMock(return_value=_ClassifyResult(is_destructive=True, rationale="del")),
        ) as llm:
            on_a = await destructive_source(
                "delete_item", "Deletes.", mcp_tool=_on("srv_a", "delete_item")
            )
            on_b = await destructive_source(
                "delete_item", "Deletes.", mcp_tool=_on("srv_b", "delete_item")
            )

        assert on_a is None
        assert on_b is HilGuardSource.CLASSIFIED_NOW
        assert llm.await_count == 1

    async def test_an_mcp_classification_failure_still_fails_closed(self) -> None:
        with patch(f"{MODULE}.hil_tool_risk_repository") as repo:
            repo.find_classification = AsyncMock(side_effect=ConnectionError("db down"))
            assert (
                await destructive_source("x", "d", mcp_tool=_on("srv_a", "x"))
                is HilGuardSource.CLASSIFY_FAILED
            )


class TestTheKnownReadingNeverCallsTheModel:
    """Settings, chat rules and discovery read known_source; a page load must never wait on the model."""

    async def test_a_tool_no_call_classified_reads_as_not_classified(
        self, classification_repo: MagicMock
    ) -> None:
        model = AsyncMock()
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))),
            patch(f"{MODULE}.ainvoke_structured", new=model),
        ):
            assert await known_source("custom_tool", "Wipes.") is NotClassified.NOT_CLASSIFIED
        model.assert_not_awaited()
        classification_repo.store_first_classification.assert_not_awaited()

    async def test_a_stored_destructive_verdict_reads_as_classified(
        self, classification_repo: MagicMock
    ) -> None:
        classification_repo.find_classification.return_value = HILToolRiskRecord(
            tool_name="custom_tool", description_hash="h", is_destructive=True, rationale=""
        )
        with patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))):
            assert await known_source("custom_tool", "Wipes.") is HilGuardSource.CLASSIFIED

    async def test_a_stored_safe_verdict_reads_as_safe(
        self, classification_repo: MagicMock
    ) -> None:
        classification_repo.find_classification.return_value = HILToolRiskRecord(
            tool_name="custom_tool", description_hash="h", is_destructive=False, rationale=""
        )
        with patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))):
            assert await known_source("custom_tool", "Lists.") is None

    async def test_an_unreadable_store_fails_closed_and_names_the_tool(
        self, quiet_log: MagicMock
    ) -> None:
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))),
            patch(f"{MODULE}.hil_tool_risk_repository") as repo,
        ):
            repo.find_classification = AsyncMock(side_effect=ConnectionError("db down"))
            assert await known_source("custom_tool", "Wipes.") is HilGuardSource.CLASSIFY_FAILED
        logged = quiet_log.warning.call_args.kwargs
        assert (logged["tool_name"], logged["error_type"]) == ("custom_tool", "ConnectionError")

    async def test_a_failed_model_call_names_the_tool(
        self, classification_repo: MagicMock, quiet_log: MagicMock
    ) -> None:
        with (
            patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))),
            patch(f"{MODULE}.ainvoke_structured", side_effect=RuntimeError("LLM 500")),
        ):
            await destructive_source("custom_tool", "Wipes.")
        logged = quiet_log.warning.call_args.kwargs
        assert (logged["tool_name"], logged["error_type"]) == ("custom_tool", "RuntimeError")

    async def test_a_tool_no_call_classified_asks_by_default(
        self, classification_repo: MagicMock
    ) -> None:
        with patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))):
            assert await asks_by_default("custom_tool", make_tool(name="custom_tool")) is True

    async def test_an_exempt_tool_does_not_ask_by_default(self) -> None:
        assert await asks_by_default("call_executor", make_tool(name="call_executor")) is False

    async def test_a_live_tool_is_read_with_its_description(
        self, classification_repo: MagicMock
    ) -> None:
        tool = make_tool(name="custom_tool", description="Wipes the database.")
        with patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))):
            await asks_by_default("custom_tool", tool)
        (key, description_hash), _ = classification_repo.find_classification.await_args
        assert key == "custom_tool"
        assert description_hash == _description_hash("Wipes the database.")

    async def test_a_true_hint_on_a_live_tool_asks_without_the_store(
        self, classification_repo: MagicMock
    ) -> None:
        tool = make_tool(
            name="mcp_wipe", metadata={MCP_ANNOTATIONS_METADATA_KEY: {"destructiveHint": True}}
        )
        assert await asks_by_default("mcp_wipe", tool) is True
        classification_repo.find_classification.assert_not_awaited()

    async def test_a_missing_tool_is_read_with_no_description(
        self, classification_repo: MagicMock
    ) -> None:
        with patch(f"{MODULE}.get_tool_registry", new=AsyncMock(return_value=registry_with(None))):
            assert await asks_by_default("custom_tool", None) is True
        (key, description_hash), _ = classification_repo.find_classification.await_args
        assert (key, description_hash) == ("custom_tool", _description_hash(""))

    async def test_a_live_mcp_tool_reads_the_verdict_of_its_own_server(
        self, classification_repo: MagicMock
    ) -> None:
        tool = make_tool(name="delete_item", description="Deletes.")
        stamp_tool_metadata([tool], "srv_a", "https://mcp.srv-a.test", "Server A")
        assert await asks_by_default("delete_item", tool) is True
        (key, _), _ = classification_repo.find_classification.await_args
        assert key == mcp_tool_key(_on("srv_a", "delete_item"))
