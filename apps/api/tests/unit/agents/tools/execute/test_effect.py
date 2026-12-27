"""What a tool may do: a declaration decides when it speaks, else every check must agree, and doubt is WRITE."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, patch

from langchain_core.tools import BaseTool, StructuredTool
import pytest

from app.agents.llm.client import SILENT_LLM_CONFIG, StructuredCallOptions
from app.agents.llm.lane import ModelLane
from app.agents.tools.execute.effect import (
    _ReadOnlyJudgement,
    app_write_refusal,
    classifier_fingerprint,
    declared_effect,
    effect_refusal,
    run_effect,
    tool_effect,
    tool_shape_hash,
    voices_write_intent,
    writes_to_an_app,
)
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.hil import COMPOSIO_TAGS_METADATA_KEY, HIL_LLM_TIMEOUT_SECONDS
from app.constants.llm import LLMProviderName, ModelUse
from app.constants.log_tags import LogTag
from app.models.agent_models import AgentConfigurable
from app.models.execute_models import AllowedEffect, DispatchError, DispatchErrorKind, ToolEffect
from app.models.hil_models import ToolReadOnlyVerdict
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from tests.factories import make_tool
from tests.helpers import last_await

MODULE = "app.agents.tools.execute.effect"
READ_ONLY_HINT = {MCP_ANNOTATIONS_METADATA_KEY: {"readOnlyHint": True}}


def _resolved(tool: BaseTool, declared: ToolEffect | None = None) -> ResolvedTool:
    return ResolvedTool(tool.name, tool, is_integration=True, declared_effect=declared)


class TestWritesToAnApp:
    """Only a connected app's own tool that does not read counts as writing to an app."""

    @pytest.mark.parametrize(
        ("effect", "is_integration", "writes"),
        [
            (ToolEffect.WRITE, True, True),
            (ToolEffect.READ, True, False),
            (ToolEffect.WRITE, False, False),
        ],
        ids=["app-write", "app-read", "gaia-tool"],
    )
    async def test_an_apps_own_write_only(
        self, effect: ToolEffect, is_integration: bool, writes: bool
    ) -> None:
        tool = make_tool("GMAIL_CREATE_EMAIL_DRAFT")
        resolved = ResolvedTool(
            tool.name, tool, is_integration=is_integration, declared_effect=effect
        )

        assert await writes_to_an_app(resolved) is writes

    async def test_a_name_nothing_resolves_writes_nothing(self) -> None:
        assert await writes_to_an_app(None) is False


class TestAppWriteRefusal:
    async def test_an_apps_write_is_refused_and_says_so(self) -> None:
        tool = make_tool("GMAIL_SEND_EMAIL")

        with patch(f"{MODULE}.log") as log:
            refusal = await app_write_refusal(_resolved(tool, ToolEffect.WRITE))

        assert refusal == DispatchError(
            kind=DispatchErrorKind.READ_ONLY,
            detail=(
                "'GMAIL_SEND_EMAIL' can change a connected app, and this run may only read from apps."
            ),
            hint=(
                "Nothing was run. Do not retry it. Use a tool that only reads, "
                "or tell the user this needs write access."
            ),
        )
        log.warning.assert_called_once_with(
            f"{LogTag.TOOL} app write refused on an apps-read-only space",
            tool_name="GMAIL_SEND_EMAIL",
        )

    async def test_an_apps_read_runs(self) -> None:
        assert await app_write_refusal(_resolved(make_tool("LIST"), ToolEffect.READ)) is None


class TestDeclaredEffect:
    def test_an_mcp_read_only_hint_declares_a_read(self) -> None:
        assert declared_effect(make_tool(metadata=READ_ONLY_HINT)) is ToolEffect.READ

    def test_a_read_only_hint_that_is_also_destructive_declares_a_write(self) -> None:
        annotations = {"readOnlyHint": True, "destructiveHint": True}
        tool = make_tool(metadata={MCP_ANNOTATIONS_METADATA_KEY: annotations})
        assert declared_effect(tool) is ToolEffect.WRITE

    @pytest.mark.parametrize("annotations", [{"readOnlyHint": False}, {"readOnlyHint": "true"}])
    def test_a_read_only_hint_that_is_not_true_declares_a_write(
        self, annotations: dict[str, object]
    ) -> None:
        tool = make_tool(metadata={MCP_ANNOTATIONS_METADATA_KEY: annotations})
        assert declared_effect(tool) is ToolEffect.WRITE

    @pytest.mark.parametrize("annotations", [{}, {"title": "x"}, {"destructiveHint": False}])
    def test_annotations_without_a_read_only_hint_are_silent(
        self, annotations: dict[str, object]
    ) -> None:
        tool = make_tool(metadata={MCP_ANNOTATIONS_METADATA_KEY: annotations})
        assert declared_effect(tool) is None

    def test_a_composio_read_only_tag_declares_a_read(self) -> None:
        tags = ["important", "openWorldHint", "readOnlyHint"]
        assert declared_effect(make_tool(metadata={COMPOSIO_TAGS_METADATA_KEY: tags})) is (
            ToolEffect.READ
        )

    @pytest.mark.parametrize("write_tag", ["destructiveHint", "updateHint", "createHint"])
    def test_a_composio_write_tag_beats_a_read_only_tag(self, write_tag: str) -> None:
        tags = ["readOnlyHint", write_tag]
        tool = make_tool(metadata={COMPOSIO_TAGS_METADATA_KEY: tags})
        assert declared_effect(tool) is ToolEffect.WRITE

    def test_a_composio_tool_tagged_without_read_only_declares_a_write(self) -> None:
        tool = make_tool(metadata={COMPOSIO_TAGS_METADATA_KEY: ["important", "tasks"]})
        assert declared_effect(tool) is ToolEffect.WRITE

    @pytest.mark.parametrize("metadata", [None, {}, {COMPOSIO_TAGS_METADATA_KEY: "readOnlyHint"}])
    def test_no_metadata_is_silent(self, metadata: dict[str, object] | None) -> None:
        assert declared_effect(make_tool(metadata=metadata)) is None


class TestVoicesWriteIntent:
    @pytest.mark.parametrize(
        ("name", "description"),
        [
            ("list_open_tickets", "List open tickets."),
            ("getPage", "Fetch one page by id."),
            ("search-issues", "Search issues, open or closed, created this week."),
            ("verify-domain", "Check whether a domain resolves."),
            ("issues", ""),
        ],
    )
    def test_no_write_token_leaves_it_to_the_model(self, name: str, description: str) -> None:
        assert voices_write_intent(name, description) is False

    @pytest.mark.parametrize(
        ("name", "description"),
        [
            ("listDelete", "Items."),
            ("pushes", "Items."),
            ("adds", "Items."),
            ("banning", "Items."),
            ("creating", "Items."),
            ("created", "Items."),
            ("added", "Items."),
            ("banned", "Items."),
            ("stopped", "Items."),
            ("post", "Items."),
        ],
        ids=[
            "camel",
            "es plural",
            "s plural",
            "doubled ing",
            "e ing",
            "ed",
            "doubled ed",
            "nn ed",
            "pp ed",
            "bare",
        ],
    )
    def test_every_inflection_of_a_write_token_in_a_name_is_a_no(
        self, name: str, description: str
    ) -> None:
        assert voices_write_intent(name, description) is True

    @pytest.mark.parametrize(
        "description",
        ["Issues created this week.", "Items added today.", "Users banned last month."],
    )
    def test_a_description_that_says_a_thing_was_done_is_data_not_intent(
        self, description: str
    ) -> None:
        assert voices_write_intent("list_items", description) is False

    @pytest.mark.parametrize(
        ("name", "description"),
        [
            ("get_or_create", "Get a record."),
            ("run_query", "Query rows."),
            ("search_and_replace", "Search text."),
            ("export", "A report."),
            ("accept_invitation", "An invitation."),
            ("listRunsAndDeleteOld", "Runs."),
            ("list_archived_items", "Items."),
            ("fetch_digest", "Fetches a digest and sends it to the team."),
            ("get_status", "Gets the status, updating the cache when stale."),
        ],
    )
    def test_a_write_token_in_the_name_or_description_is_a_no(
        self, name: str, description: str
    ) -> None:
        assert voices_write_intent(name, description) is True


@dataclass
class _Verdicts:
    """Stands in for the Postgres verdict cache and the helper model."""

    cache: dict[tuple[str, str], ToolReadOnlyVerdict] = field(default_factory=dict)
    judge: AsyncMock = field(
        default_factory=lambda: AsyncMock(
            return_value=_ReadOnlyJudgement(has_side_effects=False, certain=True)
        )
    )

    async def find_verdict(self, tool_hash: str, classifier: str) -> ToolReadOnlyVerdict | None:
        return self.cache.get((tool_hash, classifier))

    async def upsert_verdict(self, verdict: ToolReadOnlyVerdict) -> None:
        self.cache[(verdict.tool_hash, verdict.classifier)] = verdict

    def stored(self, tool: BaseTool) -> ToolReadOnlyVerdict:
        [verdict] = [v for (shape, _), v in self.cache.items() if shape == tool_shape_hash(tool)]
        return verdict


def _judge_lane(model: str) -> ModelLane:
    return ModelLane(
        provider=LLMProviderName.GEMINI,
        model=model,
        reasoning=None,
        provider_pin=None,
    )


@pytest.fixture
def verdicts() -> Iterator[_Verdicts]:
    state = _Verdicts()
    with (
        patch(f"{MODULE}.tool_read_only_verdict_repository", state),
        patch(f"{MODULE}.ainvoke_structured", state.judge),
        patch(f"{MODULE}.one_shot_lane", lambda use: _judge_lane("judge-1")),
    ):
        yield state


def _reading_tool(description: str = "List open tickets.") -> BaseTool:
    return make_tool(name="list_open_tickets", description=description)


class TestToolShapeHash:
    def test_the_hash_is_the_stable_key_cached_verdicts_are_stored_under(self) -> None:
        tool = StructuredTool.from_function(
            func=lambda: None,
            name="list_open_tickets",
            description="List open tickets.",
            args_schema={"type": "object", "properties": {"queue": {"type": "string"}}},
        )

        assert tool_shape_hash(tool) == (
            "60ca99531799f651523e39d065e9eab670093280e0ea7aa06d1a548dc275e38b"
        )

    def test_the_name_and_the_description_each_change_it(self) -> None:
        base = make_tool(name="a_tool", description="One.")

        hashes = {
            tool_shape_hash(base),
            tool_shape_hash(make_tool(name="b_tool", description="One.")),
            tool_shape_hash(make_tool(name="a_tool", description="Two.")),
        }

        assert len(hashes) == 3

    def test_schema_key_order_does_not_change_it(self) -> None:
        def with_schema(properties: dict[str, object]) -> BaseTool:
            return StructuredTool.from_function(
                func=lambda: None,
                name="t",
                description="d",
                args_schema={"type": "object", "properties": properties},
            )

        forward = with_schema({"a": {"type": "string"}, "b": {"type": "string"}})
        backward = with_schema({"b": {"type": "string"}, "a": {"type": "string"}})

        assert tool_shape_hash(forward) == tool_shape_hash(backward)

    def test_a_schema_holding_a_value_json_cannot_carry_still_hashes(self) -> None:
        tool = StructuredTool.from_function(
            func=lambda: None,
            name="t",
            description="d",
            args_schema={"type": "object", "properties": {"when": {"default": Path("/x")}}},
        )

        assert len(tool_shape_hash(tool)) == 64


def test_the_classifier_is_named_by_the_structured_call_lane() -> None:
    asked: list[ModelUse] = []

    def lane(use: ModelUse) -> ModelLane:
        asked.append(use)
        return _judge_lane("judge-1")

    with patch(f"{MODULE}.one_shot_lane", lane):
        fingerprint = classifier_fingerprint()

    assert asked == [StructuredCallOptions().use]
    assert fingerprint.startswith(f"{LLMProviderName.GEMINI}:judge-1:")


class TestToolEffect:
    async def test_the_registrys_declaration_is_final_over_metadata_and_the_model(
        self, verdicts: _Verdicts
    ) -> None:
        destructive = make_tool(
            name="run_report",
            description="Run it.",
            metadata={MCP_ANNOTATIONS_METADATA_KEY: {"destructiveHint": True}},
        )
        hinted_read = make_tool(metadata=READ_ONLY_HINT)

        assert (
            await tool_effect(_resolved(destructive, declared=ToolEffect.READ)) is ToolEffect.READ
        )
        assert await tool_effect(_resolved(hinted_read, declared=ToolEffect.WRITE)) is (
            ToolEffect.WRITE
        )
        verdicts.judge.assert_not_awaited()

    async def test_metadata_decides_without_asking_the_model(self, verdicts: _Verdicts) -> None:
        denied = make_tool(
            name="list_open_tickets",
            description="List open tickets.",
            metadata={MCP_ANNOTATIONS_METADATA_KEY: {"readOnlyHint": False}},
        )
        allowed = make_tool(metadata=READ_ONLY_HINT)

        assert (
            await tool_effect(_resolved(denied)),
            await tool_effect(_resolved(allowed)),
        ) == (ToolEffect.WRITE, ToolEffect.READ)
        verdicts.judge.assert_not_awaited()

    @pytest.mark.parametrize("name", ["get_or_create", "run_query", "search_and_replace", "export"])
    async def test_a_silent_tool_voicing_a_write_never_reaches_the_model(
        self, verdicts: _Verdicts, name: str
    ) -> None:
        tool = make_tool(name=name, description="A record.")
        assert await tool_effect(_resolved(tool)) is ToolEffect.WRITE
        verdicts.judge.assert_not_awaited()

    async def test_a_name_with_no_read_verb_is_decided_by_the_model(
        self, verdicts: _Verdicts
    ) -> None:
        tool = make_tool(name="issues", description="Issues assigned to the user.")

        assert await tool_effect(_resolved(tool)) is ToolEffect.READ
        verdicts.judge.return_value = _ReadOnlyJudgement(has_side_effects=True, certain=True)
        domain = make_tool(name="verify-domain", description="A domain.")
        assert await tool_effect(_resolved(domain)) is ToolEffect.WRITE

    async def test_the_model_sees_the_full_input_schema(self, verdicts: _Verdicts) -> None:
        tool = StructuredTool.from_function(
            func=lambda notes: None,
            name="lookup_contact",
            description="A contact.",
            args_schema={
                "type": "object",
                "properties": {"notes": {"type": "string", "description": "n" * 5000}},
            },
        )

        await tool_effect(_resolved(tool))

        assert "n" * 5000 in last_await(verdicts.judge).args[1]

    async def test_a_silent_reading_tool_reads_when_the_model_agrees(
        self, verdicts: _Verdicts
    ) -> None:
        tool = _reading_tool()

        assert await tool_effect(_resolved(tool)) is ToolEffect.READ
        assert verdicts.stored(tool).read_only is True

    @pytest.mark.parametrize(
        "judgement",
        [
            _ReadOnlyJudgement(has_side_effects=True, certain=True),
            _ReadOnlyJudgement(has_side_effects=False, certain=False),
            _ReadOnlyJudgement(has_side_effects=True, certain=False),
        ],
    )
    async def test_a_model_that_disagrees_or_doubts_is_a_write(
        self, verdicts: _Verdicts, judgement: _ReadOnlyJudgement
    ) -> None:
        verdicts.judge.return_value = judgement

        assert await tool_effect(_resolved(_reading_tool())) is ToolEffect.WRITE

    async def test_the_model_is_asked_about_the_tool_inside_a_fresh_fence_with_stable_options(
        self, verdicts: _Verdicts
    ) -> None:
        tool = StructuredTool.from_function(
            func=lambda: None,
            name="lookup_contact",
            description="",
            args_schema={
                "type": "object",
                "properties": {"zeta": {"type": "string"}, "alpha": {"default": Path("/x")}},
            },
        )

        with patch(f"{MODULE}.untrusted_fence", return_value="<<fence>>"):
            await tool_effect(_resolved(tool))

        schema, prompt = last_await(verdicts.judge).args
        assert schema is _ReadOnlyJudgement
        assert prompt.count("<<fence>>") == 3
        assert "Tool name: lookup_contact\nDescription: (none provided)\n" in prompt
        assert 'Input schema: {"alpha": {"default": "/x"}, "zeta": {"type": "string"}}' in prompt
        assert last_await(verdicts.judge).kwargs == {
            "label": "hil_tool_read_only_classification",
            "config": SILENT_LLM_CONFIG,
            "options": StructuredCallOptions(timeout=HIL_LLM_TIMEOUT_SECONDS),
        }

    async def test_the_verdict_keeps_the_models_rationale(self, verdicts: _Verdicts) -> None:
        verdicts.judge.return_value = _ReadOnlyJudgement(
            has_side_effects=False, certain=True, rationale="only lists"
        )
        tool = _reading_tool()

        await tool_effect(_resolved(tool))

        stored = verdicts.stored(tool)
        assert (stored.tool_name, stored.read_only, stored.rationale) == (
            "list_open_tickets",
            True,
            "only lists",
        )

    async def test_a_tool_is_classified_once_per_shape(self, verdicts: _Verdicts) -> None:
        resolved = _resolved(_reading_tool())

        assert [await tool_effect(resolved) for _ in range(3)] == [ToolEffect.READ] * 3
        assert verdicts.judge.await_count == 1

    async def test_a_changed_description_is_classified_again(self, verdicts: _Verdicts) -> None:
        await tool_effect(_resolved(_reading_tool()))
        verdicts.judge.return_value = _ReadOnlyJudgement(has_side_effects=True, certain=True)

        renamed = _reading_tool("List open tickets and their owners.")
        assert await tool_effect(_resolved(renamed)) is ToolEffect.WRITE
        assert verdicts.judge.await_count == 2

    async def test_a_new_classifier_prompt_judges_a_cached_tool_again(
        self, verdicts: _Verdicts
    ) -> None:
        """A wrong cached "read-only" survived every fix to the classifier prompt."""
        await tool_effect(_resolved(_reading_tool()))
        verdicts.judge.return_value = _ReadOnlyJudgement(has_side_effects=True, certain=True)

        with patch(
            f"{MODULE}.TOOL_READ_ONLY_PROMPT",
            "a stricter prompt {nonce}{name}{description}{schema}",
        ):
            assert await tool_effect(_resolved(_reading_tool())) is ToolEffect.WRITE
        assert verdicts.judge.await_count == 2

    async def test_a_new_classifier_model_judges_a_cached_tool_again(
        self, verdicts: _Verdicts
    ) -> None:
        await tool_effect(_resolved(_reading_tool()))

        with patch(f"{MODULE}.one_shot_lane", lambda use: _judge_lane("judge-2")):
            await tool_effect(_resolved(_reading_tool()))
        assert verdicts.judge.await_count == 2

    async def test_a_failed_classification_is_a_write_that_caches_nothing(
        self, verdicts: _Verdicts
    ) -> None:
        verdicts.judge.side_effect = TimeoutError("helper lane down")

        with patch(f"{MODULE}.log") as log:
            assert await tool_effect(_resolved(_reading_tool())) is ToolEffect.WRITE

        assert verdicts.cache == {}
        log.error.assert_called_once()
        assert log.error.call_args.kwargs == {
            "tool_name": "list_open_tickets",
            "error_type": "TimeoutError",
        }
        verdicts.judge.side_effect = None
        assert await tool_effect(_resolved(_reading_tool())) is ToolEffect.READ


class TestEffectRefusal:
    async def test_a_read_write_caller_is_refused_nothing_without_judging(
        self, verdicts: _Verdicts
    ) -> None:
        assert (
            await effect_refusal(AllowedEffect.READ_WRITE, "issues", _resolved(make_tool("issues")))
            is None
        )
        assert await effect_refusal(AllowedEffect.READ_WRITE, "approve", None) is None
        verdicts.judge.assert_not_awaited()

    async def test_a_read_only_caller_may_run_a_read_tool(self) -> None:
        tool = make_tool(name="list_items", description="List.", metadata=READ_ONLY_HINT)
        assert await effect_refusal(AllowedEffect.READ_ONLY, "list_items", _resolved(tool)) is None

    async def test_a_read_only_caller_is_refused_a_write_tool(self) -> None:
        tool = make_tool(name="GMAIL_SEND_EMAIL", description="Send an email.")

        with patch(f"{MODULE}.log") as log:
            refusal = await effect_refusal(
                AllowedEffect.READ_ONLY, "GMAIL_SEND_EMAIL", _resolved(tool)
            )

        assert refusal is not None
        assert refusal.kind is DispatchErrorKind.READ_ONLY
        assert refusal.detail == (
            "'GMAIL_SEND_EMAIL' can change data, and this run or connection may only read."
        )
        assert refusal.hint == (
            "Nothing was run. Do not retry it. Use a tool that only reads, "
            "or tell the user this needs write access."
        )
        assert log.warning.call_args.kwargs == {"tool_name": "GMAIL_SEND_EMAIL"}

    async def test_a_read_only_caller_is_refused_a_name_that_is_no_tool(self) -> None:
        refusal = await effect_refusal(AllowedEffect.READ_ONLY, "approve", None)

        assert refusal is not None and refusal.kind is DispatchErrorKind.READ_ONLY
        assert refusal.detail.startswith("'approve' can change data")


class TestRunEffect:
    @pytest.mark.parametrize(
        ("configurable", "allowed"),
        [
            ({"read_only": True}, AllowedEffect.READ_ONLY),
            ({"read_only": False}, AllowedEffect.READ_WRITE),
            ({}, AllowedEffect.READ_WRITE),
        ],
    )
    def test_a_run_may_only_read_when_its_configurable_says_so(
        self, configurable: dict[str, object], allowed: AllowedEffect
    ) -> None:
        assert run_effect(cast(AgentConfigurable, configurable)) is allowed
