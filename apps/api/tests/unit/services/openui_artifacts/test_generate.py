"""generate.py: what the artifact model is asked, how its stream is read and what the call is billed as."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from openai.types.responses import (
    ResponseCompletedEvent,
    ResponseIncompleteEvent,
    ResponseRefusalDeltaEvent,
    ResponseTextDeltaEvent,
    ResponseUsage,
)
from openai.types.responses.response_usage import InputTokensDetails, OutputTokensDetails
import pytest

from app.agents.llm.openai_sdk import OpenAIAccess
from app.config.settings import settings
from app.constants.llm import (
    ARTIFACT_MODEL_NAME,
    ARTIFACT_REASONING_EFFORT,
    SIM_STUB_API_KEY,
    SIM_STUB_BASE_URL,
)
from app.constants.openui_artifacts import (
    ARTIFACT_MAX_OUTPUT_TOKENS,
    ARTIFACT_PROMPTS_DIR,
    ARTIFACT_REPAIR_INSTRUCTION,
)
from app.constants.providers import CredentialProviderName
from app.db.repositories.llm_calls import llm_calls_repository
from app.models.llm_call_models import LLMCallDocument
from app.models.openui_artifact_models import ArtifactKind
from app.services import llm_metering
from app.services.openui_artifacts import generate
from app.services.openui_artifacts.generate import (
    ARTIFACT_PROMPTS,
    ArtifactModelNotConfiguredError,
    ArtifactRefusedError,
    ArtifactRequest,
    ArtifactTruncatedError,
    dated_brief,
    generate_reply,
    repair_input,
    repair_program,
    write_program,
)
from tests.helpers import last_await

_GEN = "app.services.openui_artifacts.generate"
_SDK = "app.agents.llm.openai_sdk"
USER_ID = "6ad86cdfb9e7ae0b43a0efea"
REQUEST = ArtifactRequest(
    kind=ArtifactKind.REPORT,
    brief="Sign-ups 1,840",
    user_id=USER_ID,
    conversation_id="conv-1",
    today=date(2026, 11, 4),
)


def _delta(text: str) -> ResponseTextDeltaEvent:
    return ResponseTextDeltaEvent.model_construct(delta=text)


def _usage(input_tokens: int, output_tokens: int, cached: int, reasoning: int) -> ResponseUsage:
    return ResponseUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
        # The cache-write counts ride as extras: the SDK's type is older than they are.
        input_tokens_details=InputTokensDetails.model_validate(
            {
                "cached_tokens": cached,
                "cache_write_tokens": 20,
                "cache_write_tokens_details": {"ttl_30m_tokens": 20, "ttl_12h_tokens": 0},
            }
        ),
        output_tokens_details=OutputTokensDetails(reasoning_tokens=reasoning),
    )


def _response(usage: ResponseUsage, status: str = "completed", **fields: object) -> SimpleNamespace:
    return SimpleNamespace(
        id="resp_1", model=ARTIFACT_MODEL_NAME, status=status, usage=usage, **fields
    )


def _completed(
    input_tokens: int = 100, output_tokens: int = 40, cached: int = 30, reasoning: int = 5
) -> ResponseCompletedEvent:
    usage = _usage(input_tokens, output_tokens, cached, reasoning)
    return ResponseCompletedEvent.model_construct(response=_response(usage))


def _incomplete(reason: str | None) -> ResponseIncompleteEvent:
    response = _response(
        _usage(900, ARTIFACT_MAX_OUTPUT_TOKENS, 0, 2_000),
        status="incomplete",
        incomplete_details=SimpleNamespace(reason=reason),
    )
    return ResponseIncompleteEvent.model_construct(response=response)


def _stream(*events: object) -> AsyncIterator[object]:
    async def run() -> AsyncIterator[object]:
        for event in events:
            yield event

    return run()


class Calls:
    def __init__(self) -> None:
        self.create = AsyncMock()
        self.ledger = AsyncMock(side_effect=lambda doc: doc)

    async def row(self) -> LLMCallDocument:
        """Return the one row the call wrote."""
        for _ in range(3):
            await asyncio.sleep(0)
        self.ledger.assert_awaited_once()
        return last_await(self.ledger).args[0]


@pytest.fixture
def model() -> Iterator[Calls]:
    calls = Calls()
    client = MagicMock()
    client.responses.create = calls.create
    with (
        patch(f"{_GEN}._access", AsyncMock(return_value=OpenAIAccess("sk-test"))),
        patch(f"{_SDK}.AsyncOpenAI", return_value=client),
        patch.object(llm_calls_repository, "create", calls.ledger),
        patch.object(llm_metering, "record_model_call_usage", AsyncMock()),
    ):
        yield calls


async def test_the_request_names_the_artifact_model_its_kind_prompt_and_a_cache_key(
    model: Calls,
) -> None:
    model.create.return_value = _stream(_completed())

    await generate_reply(REQUEST, "the input")

    model.create.assert_awaited_once_with(
        model=ARTIFACT_MODEL_NAME,
        instructions=ARTIFACT_PROMPTS[ArtifactKind.REPORT],
        input="the input",
        reasoning={"effort": ARTIFACT_REASONING_EFFORT},
        max_output_tokens=ARTIFACT_MAX_OUTPUT_TOKENS,
        prompt_cache_key="artifact-openui-report",
        stream=True,
    )


def test_every_kind_has_its_own_prompt_read_from_its_file() -> None:
    assert set(ARTIFACT_PROMPTS) == set(ArtifactKind)
    for kind, prompt in ARTIFACT_PROMPTS.items():
        assert prompt == (ARTIFACT_PROMPTS_DIR / f"{kind.value}.txt").read_text(encoding="utf-8")
        assert prompt.strip()
    assert len(set(ARTIFACT_PROMPTS.values())) == len(ArtifactKind)


async def test_deltas_reach_the_sink_in_order_and_make_the_reply_text(model: Calls) -> None:
    model.create.return_value = _stream(_delta("root = "), _delta("A()\n"), _completed())
    sink = AsyncMock()

    reply = await generate_reply(REQUEST, "in", sink)

    assert [c.args[0] for c in sink.await_args_list] == ["root = ", "A()\n"]
    assert reply.text == "root = A()\n"


async def test_a_reply_needs_no_sink(model: Calls) -> None:
    model.create.return_value = _stream(_delta("x"), _completed())

    assert (await generate_reply(REQUEST, "in")).text == "x"


async def test_the_reply_carries_what_the_call_cost(model: Calls) -> None:
    model.create.return_value = _stream(_delta("x"), _completed(100, 40, 30))

    reply = await generate_reply(REQUEST, "in")

    assert (reply.input_tokens, reply.output_tokens, reply.cached_tokens) == (100, 40, 30)


async def test_a_reply_that_never_completed_reports_nothing_and_its_row_says_so(
    model: Calls,
) -> None:
    """The stream closed without its usage: the money is gone and only an error row shows it."""
    model.create.return_value = _stream(_delta("x"))

    reply = await generate_reply(REQUEST, "in")

    assert (reply.input_tokens, reply.output_tokens, reply.cached_tokens) == (0, 0, 0)
    row = await model.row()
    assert (row.status, row.error_family) == ("error", "no_usage")


async def test_the_first_component_is_timed_when_the_second_line_completes(
    model: Calls,
) -> None:
    model.create.return_value = _stream(_delta("root = A\n"), _delta("b = B\n"), _completed())
    with patch(f"{_GEN}.time.perf_counter", side_effect=[1.0, 1.25]):
        reply = await generate_reply(REQUEST, "in")

    assert reply.first_component_ms == 250.0


async def test_a_reply_that_stops_after_one_line_has_no_first_component_time(
    model: Calls,
) -> None:
    model.create.return_value = _stream(_delta("root = A\n"), _completed())

    assert (await generate_reply(REQUEST, "in")).first_component_ms is None


async def test_the_call_is_billed_to_the_user_under_the_artifact_tool(model: Calls) -> None:
    model.create.return_value = _stream(_delta("x"), _completed(100, 40, 30, 5))

    await generate_reply(REQUEST, "in")

    row = await model.row()
    assert (row.user_id, row.conversation_id, row.model_requested) == (
        USER_ID,
        "conv-1",
        ARTIFACT_MODEL_NAME,
    )
    assert (row.input_tokens, row.cached_tokens, row.cache_write_tokens) == (100, 30, 20)
    assert (row.output_tokens, row.reasoning_tokens) == (40, 5)
    assert (row.agent_name, row.step, row.background, row.charge_to_budget) == (
        "create_artifact",
        "artifact",
        False,
        True,
    )


async def test_a_call_with_no_cache_detail_bills_zero_cached_and_reasoning_tokens(
    model: Calls,
) -> None:
    bare = ResponseUsage.model_construct(
        input_tokens=7, output_tokens=3, input_tokens_details=None, output_tokens_details=None
    )
    model.create.return_value = _stream(
        _delta("x"), ResponseCompletedEvent.model_construct(response=_response(bare))
    )

    reply = await generate_reply(REQUEST, "in")

    row = await model.row()
    assert (row.input_tokens, row.cached_tokens, row.reasoning_tokens) == (7, 0, 0)
    assert reply.cached_tokens == 0


async def test_a_refusal_in_the_stream_fails_loud_and_the_call_is_still_closed(
    model: Calls,
) -> None:
    model.create.return_value = _stream(_delta("x"), ResponseRefusalDeltaEvent.model_construct())

    with pytest.raises(ArtifactRefusedError) as refused:
        await generate_reply(REQUEST, "in")

    assert refused.value.message == "the artifact model refused the request"
    assert (await model.row()).status == "error"


@pytest.mark.parametrize("reason", ["max_output_tokens", None])
async def test_a_reply_cut_off_before_it_finished_fails_as_truncated_and_is_still_billed(
    model: Calls, reason: str | None
) -> None:
    model.create.return_value = _stream(_delta("root = Artifact("), _incomplete(reason))

    with pytest.raises(ArtifactTruncatedError) as truncated:
        await generate_reply(REQUEST, "in")

    assert truncated.value.message == "the artifact reply stopped before the program was finished"
    assert truncated.value.meta == {"reason": reason}
    row = await model.row()
    assert (row.input_tokens, row.output_tokens, row.reasoning_tokens) == (
        900,
        ARTIFACT_MAX_OUTPUT_TOKENS,
        2_000,
    )


async def test_a_reply_its_content_filter_stopped_is_a_refusal_and_is_still_billed(
    model: Calls,
) -> None:
    model.create.return_value = _stream(_delta("root = "), _incomplete("content_filter"))

    with pytest.raises(ArtifactRefusedError) as refused:
        await generate_reply(REQUEST, "in")

    assert refused.value.message == "the artifact model's content filter stopped the reply"
    assert (await model.row()).status == "ok"


@pytest.mark.parametrize("key", [None, ""])
async def test_without_an_openai_key_the_error_says_where_to_set_one(key: str | None) -> None:
    config = None if key is None else SimpleNamespace(api_key=key)
    with patch(f"{_GEN}.resolve", AsyncMock(return_value=config)) as resolver:
        with pytest.raises(ArtifactModelNotConfiguredError) as refused:
            await generate._access()

    resolver.assert_awaited_once_with(CredentialProviderName.OPENAI)
    assert refused.value.message == "artifacts need an OpenAI key"
    assert refused.value.fix == (
        "set OPENAI_API_KEY or add an OpenAI credential in Settings > Providers"
    )


async def test_a_configured_key_is_the_one_the_call_runs_on() -> None:
    with patch(f"{_GEN}.resolve", AsyncMock(return_value=SimpleNamespace(api_key="sk-test"))):
        assert await generate._access() == OpenAIAccess("sk-test")


async def test_under_sim_mode_the_artifact_model_is_the_local_stub(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The analytics e2e drives artifacts under GAIA_SIM_MODE; it must never reach OpenAI."""
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", True)
    monkeypatch.setattr(settings, "OPENROUTER_BASE_URL", None)
    with patch(f"{_GEN}.resolve", AsyncMock()) as resolver:
        access = await generate._access()

    resolver.assert_not_awaited()
    assert access == OpenAIAccess(SIM_STUB_API_KEY, SIM_STUB_BASE_URL)


async def test_a_first_draft_is_asked_for_with_the_users_date_above_the_brief(
    model: Calls,
) -> None:
    model.create.return_value = _stream(_delta("root = A"), _completed())
    sink = AsyncMock()

    await write_program(REQUEST, sink)

    assert (
        last_await(model.create).kwargs["input"] == "Today is 04 November 2026.\n\nSign-ups 1,840"
    )
    sink.assert_awaited_once_with("root = A")


def test_the_dated_brief_is_the_users_date_above_the_brief() -> None:
    assert dated_brief(REQUEST) == "Today is 04 November 2026.\n\nSign-ups 1,840"


async def test_a_repair_is_asked_for_with_the_program_and_each_problem(model: Calls) -> None:
    model.create.return_value = _stream(_completed())

    await repair_program(REQUEST, "root = A", ["p1", "p2"])

    assert last_await(model.create).kwargs["input"] == (
        "Today is 04 November 2026.\n\nSign-ups 1,840\n\nYour program:\nroot = A\n\n"
        f"Problems:\n- p1\n- p2\n{ARTIFACT_REPAIR_INSTRUCTION}."
    )


def test_the_repair_input_lists_one_problem_per_line() -> None:
    text: Any = repair_input("brief", "prog", ["a", "b"])

    assert (
        text
        == f"brief\n\nYour program:\nprog\n\nProblems:\n- a\n- b\n{ARTIFACT_REPAIR_INSTRUCTION}."
    )
