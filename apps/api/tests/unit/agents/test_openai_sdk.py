"""The calls made on OpenAI's own SDK: what each sends, and the row its answer leaves."""

from collections.abc import Iterator
from typing import get_args

from openai.types.responses import ResponseCompletedEvent
import pytest

from app.agents.llm.openai_sdk import (
    AudioClip,
    OpenAIAccess,
    ResponseRequest,
    create_image,
    stream_response,
    transcribe,
)
from app.agents.llm.prompt_shape import PromptShape
from app.constants.llm_ledger import LlmStep
from app.services.llm_attribution import CallSubject
from app.services.llm_metering import CallOwner
from tests.model_wire import REPLY_TEXT, USAGE, LedgerRecorder, ModelWire, served

USER = "6a40d2f0c1b2a3d4e5f60718"
REQUEST = ResponseRequest(
    model="gpt-6-luna",
    instructions="i" * 300,
    model_input="n" * 100,
    reasoning_effort="low",
    max_output_tokens=9_000,
    prompt_cache_key="artifact",
)


@pytest.fixture
def wire() -> Iterator[ModelWire]:
    with ModelWire(USAGE._replace(cache_write_12h_tokens=1_000)) as server:
        yield server


def _access(wire: ModelWire) -> OpenAIAccess:
    return OpenAIAccess("sk-test", wire.base_url)


async def _stream(wire: ModelWire) -> list[str]:
    owner = CallOwner(user_id=USER, charged=True)
    async with stream_response(
        _access(wire), REQUEST, CallSubject("create_artifact"), owner
    ) as events:
        return [event.type async for event in events]


async def test_a_streamed_response_is_one_row_of_all_it_reported(
    wire: ModelWire, llm_ledger: LedgerRecorder
) -> None:
    seen = await _stream(wire)

    assert seen[-1] == get_args(ResponseCompletedEvent.model_fields["type"].annotation)[0]
    [(_path, body)] = wire.requests
    assert (body["model"], body["max_output_tokens"], body["prompt_cache_key"]) == (
        "gpt-6-luna",
        9_000,
        "artifact",
    )
    row = await llm_ledger.row()
    assert (row.generation_id, row.model_served, row.finish_reason) == (
        "resp_1",
        served("gpt-6-luna"),
        "completed",
    )
    assert (row.input_tokens, row.cached_tokens, row.cache_write_tokens) == (
        USAGE.input_tokens,
        USAGE.cached_tokens,
        USAGE.cache_write_tokens,
    )
    assert (row.output_tokens, row.reasoning_tokens) == (
        USAGE.output_tokens,
        USAGE.reasoning_tokens,
    )
    # 500 plain, 1,500 cached, 2,000 written for 30 minutes and 1,000 for 12 hours, 70 out.
    assert row.cost_usd == pytest.approx(
        (500 * 0.10 + 1_500 * 0.01 + 2_000 * 0.125 + 1_000 * 0.25 + 70 * 0.50) / 1_000_000
    )
    assert (row.static_prompt_tokens, row.new_content_tokens, row.tool_schema_tokens) == (
        3_750,
        1_250,
        0,
    )
    assert (row.user_id, row.charge_to_budget) == (USER, True)


async def test_a_model_that_reports_no_cache_writes_wrote_none(
    wire: ModelWire, llm_ledger: LedgerRecorder
) -> None:
    wire.states_writes = False

    await _stream(wire)

    row = await llm_ledger.row()
    assert row.cache_write_tokens == 0
    assert row.cost_usd == pytest.approx((3_500 * 0.10 + 1_500 * 0.01 + 70 * 0.50) / 1_000_000)


async def test_writes_kept_for_the_default_time_are_all_at_the_default_rate(
    wire: ModelWire, llm_ledger: LedgerRecorder
) -> None:
    wire.usage = USAGE

    await _stream(wire)

    assert (await llm_ledger.row()).cost_usd == pytest.approx(
        (500 * 0.10 + 1_500 * 0.01 + 3_000 * 0.125 + 70 * 0.50) / 1_000_000
    )


async def test_the_prompt_is_measured_under_the_requests_own_model_and_cache_key(
    wire: ModelWire, llm_ledger: LedgerRecorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    measured: list[PromptShape] = []
    split = PromptShape.split

    def noted(shape: PromptShape, input_tokens: int) -> object:
        measured.append(shape)
        return split(shape, input_tokens)

    monkeypatch.setattr(PromptShape, "split", noted)

    await _stream(wire)
    await llm_ledger.rows()

    assert measured == [
        PromptShape.of_text(
            static="i" * 300, new="n" * 100, model="gpt-6-luna", cache_key="artifact"
        )
    ]


async def test_an_image_is_a_row_of_its_users_and_never_charged(
    wire: ModelWire, llm_ledger: LedgerRecorder
) -> None:
    assert await create_image(_access(wire), "a cat", user_id=USER) == "aW1n"

    row = await llm_ledger.row()
    assert (row.step, row.agent_name, row.user_id, row.charge_to_budget) == (
        LlmStep.IMAGE,
        "image_generation",
        USER,
        False,
    )
    assert (row.input_tokens, row.output_tokens, row.cached_tokens, row.reasoning_tokens) == (
        USAGE.input_tokens,
        USAGE.output_tokens,
        0,
        0,
    )


async def test_a_transcript_is_a_row_of_the_seconds_it_billed(
    wire: ModelWire, llm_ledger: LedgerRecorder
) -> None:
    clip = AudioClip(filename="v.ogg", content=b"opus", content_type="audio/ogg")

    assert await transcribe(_access(wire), clip, user_id=USER) == REPLY_TEXT

    row = await llm_ledger.row()
    assert (row.step, row.agent_name, row.user_id, row.charge_to_budget) == (
        LlmStep.TRANSCRIPTION,
        "audio_transcription",
        USER,
        False,
    )
    assert (row.audio_seconds, row.cost_usd) == (12.0, 0.0012)
