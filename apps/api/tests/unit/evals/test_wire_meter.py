"""The bench's own meter and its before/after verdict."""

import json
from pathlib import Path

import httpx
import pytest
from scripts.evals.core.cost import EvalCostTracker
from scripts.evals.core.journal import RunJournal
from scripts.evals.core.spend import NothingToCompareError, compare, load_side
from scripts.evals.core.wire_meter import (
    UnpricedModelError,
    WireCall,
    WireMeter,
    WirePrice,
    cost_of,
    summarize,
)

PRICES = {
    "gpt-6-luna": WirePrice(
        input=0.10,
        cached=0.01,
        written=0.125,
        written_12h=0.25,
        output=0.50,
        long_above=272_000,
        long_input_x=2.0,
        long_output_x=1.5,
    )
}
USAGE = {
    "input_tokens": 1000,
    "input_tokens_details": {
        "cached_tokens": 600,
        "cache_write_tokens": 300,
        "cache_write_tokens_details": {"ttl_12h_tokens": 200},
    },
    "output_tokens": 50,
    "output_tokens_details": {"reasoning_tokens": 20},
}
BODY = {
    "model": "gpt-6-luna",
    "input": [{"role": "developer", "content": "rules"}, {"role": "user", "content": "hi"}],
    "tools": [{"type": "function", "name": "look_up"}],
}


def _stream(_request: httpx.Request) -> httpx.Response:
    events = [
        {"type": "response.created", "response": {"usage": None}},
        {"type": "response.completed", "response": {"usage": USAGE}},
    ]
    text = "".join(f"event: x\ndata: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=text.encode())


@pytest.fixture
def meter(monkeypatch: pytest.MonkeyPatch) -> WireMeter:
    monkeypatch.setattr(httpx.AsyncClient, "send", httpx.AsyncClient.send)
    installed = WireMeter()
    installed.install()
    return installed


@pytest.mark.unit
class TestWireMeter:
    async def test_a_streamed_call_no_callback_saw_is_metered_under_its_case(
        self, meter: WireMeter
    ) -> None:
        tracker = EvalCostTracker({}, 0)
        async with httpx.AsyncClient(transport=httpx.MockTransport(_stream)) as client:
            with tracker.case_scope("case-1"):
                async with client.stream(
                    "POST", "https://api.openai.com/v1/responses", json=BODY
                ) as reply:
                    seen = b"".join([part async for part in reply.aiter_bytes()])

        (call,) = meter.of_case("case-1")
        assert (call.input, call.cached, call.output) == (1000, 600, 50)
        assert (call.written, call.written_12h) == (300, 200)
        assert (call.reasoning, call.tools, call.status) == (20, 1, 200)
        assert b"response.completed" in seen
        assert tracker.case_totals("case-1") == (0, 0)

    async def test_a_whole_reply_is_metered_and_other_traffic_is_not(
        self, meter: WireMeter
    ) -> None:
        reply = httpx.Response(200, json={"usage": {"prompt_tokens": 7, "completion_tokens": 3}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: reply)) as client:
            with EvalCostTracker({}, 0).case_scope("case-2"):
                await client.post("https://openrouter.ai/api/v1/chat/completions", json=BODY)
                await client.get("https://gmail.googleapis.com/gmail/v1/users/me/messages")

        assert [(c.input, c.output) for c in meter.of_case("case-2")] == [(7, 3)]

    async def test_the_prefix_changes_with_the_tools_and_not_with_the_user_message(
        self, meter: WireMeter
    ) -> None:
        other_user = {**BODY, "input": [BODY["input"][0], {"role": "user", "content": "else"}]}
        more_tools = {**BODY, "tools": [*BODY["tools"], {"type": "function", "name": "send"}]}
        async with httpx.AsyncClient(transport=httpx.MockTransport(_stream)) as client:
            with EvalCostTracker({}, 0).case_scope("case-3"):
                for body in (BODY, other_user, more_tools):
                    await client.post("https://api.openai.com/v1/responses", json=body)

        first, same, changed = (c.prefix for c in meter.of_case("case-3"))
        assert first == same != changed


@pytest.mark.unit
class TestCost:
    def test_plain_cached_and_written_tokens_each_pay_their_own_rate(self) -> None:
        call = WireCall(
            None,
            "/responses",
            "openai/gpt-6-luna",
            input=1000,
            cached=600,
            written=300,
            written_12h=200,
            output=50,
        )

        expected = (100 * 0.10 + 600 * 0.01 + 100 * 0.125 + 200 * 0.25 + 50 * 0.50) / 1_000_000
        assert cost_of(call, PRICES) == pytest.approx(expected)

    def test_a_request_past_the_long_tier_pays_it_whole(self) -> None:
        call = WireCall(None, "/responses", "gpt-6-luna", input=272_001, output=100)

        expected = (272_001 * 0.10 * 2 + 100 * 0.50 * 1.5) / 1_000_000
        assert cost_of(call, PRICES) == pytest.approx(expected)

    def test_a_model_without_a_price_is_named_and_the_rest_still_counted(self) -> None:
        """Regression: it raised while the case was being journaled, which ended the whole run."""
        priced = WireCall(None, "/responses", "gpt-6-luna", 1000)

        total = summarize([priced, WireCall(None, "/responses", "gpt-9", 10)], PRICES)

        assert (total["unpriced"], total["calls"]) == (["gpt-9"], 2)
        assert total["usd"] == round(cost_of(priced, PRICES), 6)
        assert total["each"][0]["usd"] == round(cost_of(priced, PRICES), 6)
        assert total["each"][1]["usd"] == 0.0

    async def test_start_ms_and_ttft_ms_capture_overlap_and_first_chunk(
        self, meter: WireMeter
    ) -> None:
        import asyncio
        from collections.abc import AsyncIterator
        from unittest.mock import patch

        now = [100.0]

        class _SlowStream(httpx.AsyncByteStream):
            async def __aiter__(self) -> AsyncIterator[bytes]:
                now[0] += 0.03
                for ev in (
                    {"type": "response.created", "response": {"usage": None}},
                    {"type": "response.completed", "response": {"usage": USAGE}},
                ):
                    yield f"event: x\ndata: {json.dumps(ev)}\n\n".encode()

        async def slow_stream(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=_SlowStream(),
            )

        async def _post_stream(client: httpx.AsyncClient) -> None:
            async with client.stream("POST", "https://api.openai.com/v1/responses", json=BODY) as r:
                async for _ in r.aiter_bytes():
                    pass

        with patch("scripts.evals.core.wire_meter.time.monotonic", side_effect=lambda: now[0]):
            async with httpx.AsyncClient(transport=httpx.MockTransport(slow_stream)) as client:
                with EvalCostTracker({}, 0).case_scope("case-overlap"):
                    await asyncio.gather(_post_stream(client), _post_stream(client))

        first, second = meter.of_case("case-overlap")
        assert first.start_ms == 0
        assert second.start_ms >= 0
        assert first.ttft_ms >= 20
        assert second.ttft_ms >= 20


def _run(root: Path, name: str, outcomes: dict[str, tuple[str, float]]) -> Path:
    journal = RunJournal(root, name)
    for case_id, (status, usd) in outcomes.items():
        wire = {"calls": 4, "input": 100, "cached": 50, "usd": usd}
        journal.append({"case_id": case_id, "status": status, "duration_s": 2.0, "wire": wire})
    return journal.dir


@pytest.mark.unit
class TestSpend:
    def test_a_cheaper_build_that_fails_more_is_refused(self, tmp_path: Path) -> None:
        before = load_side([_run(tmp_path, "a", {"x": ("passed", 0.02), "y": ("passed", 0.02)})])
        after = load_side([_run(tmp_path, "b", {"x": ("passed", 0.001), "y": ("failed", 0.001)})])

        verdict = compare(before, after)

        assert not verdict.ok
        assert verdict.broke == ["y"]

    def test_runs_of_one_build_are_averaged_and_errored_cases_left_out(
        self, tmp_path: Path
    ) -> None:
        before = load_side(
            [
                _run(tmp_path, "a", {"x": ("passed", 0.02)}),
                _run(tmp_path, "b", {"x": ("failed", 0.04), "z": ("errored", 0.9)}),
            ]
        )
        after = load_side([_run(tmp_path, "c", {"x": ("passed", 0.01)})])

        old, new = compare(before, after).cases["x"]

        assert (old.passed, old.usd, new.usd) == (0.5, pytest.approx(0.03), 0.01)
        assert "(-67%)" in compare(before, after).render()

    def test_repeats_of_a_case_are_trials_of_it(self, tmp_path: Path) -> None:
        """Regression: x#3 errored on one side, so the other side's x#3 was left out of the verdict."""
        tries = {"x": ("failed", 0.02), "x#2": ("passed", 0.02), "x#3": ("passed", 0.02)}
        worse = {"x": ("passed", 0.01), "x#2": ("failed", 0.01), "x#3": ("errored", 0.01)}

        verdict = compare(
            load_side([_run(tmp_path, "a", tries)]), load_side([_run(tmp_path, "b", worse)])
        )

        assert (list(verdict.cases), verdict.unshared, verdict.ok) == (["x"], (), False)

    def test_builds_that_pass_equally_often_are_not_refused(self, tmp_path: Path) -> None:
        """Regression: 1/5 + 2/5 summed as floats is more than 3/5 + 0."""

        def side(name: str, x: int, y: int) -> Path:
            tries = [("x", n, n < x) for n in range(5)] + [("y", n, n < y) for n in range(5)]
            return _run(
                tmp_path,
                name,
                {f"{c}#{n}": ("passed" if ok else "failed", 0.01) for c, n, ok in tries},
            )

        assert compare(load_side([side("a", 1, 2)]), load_side([side("b", 3, 0)])).ok

    def test_a_case_that_needs_no_model_any_more_is_compared_at_no_cost(
        self, tmp_path: Path
    ) -> None:
        journal = RunJournal(tmp_path, "b")
        free = {"calls": 0, "input": 0, "cached": 0, "usd": 0.0}
        journal.append({"case_id": "x", "status": "passed", "duration_s": 0.1, "wire": free})

        verdict = compare(
            load_side([_run(tmp_path, "a", {"x": ("passed", 0.02)})]), load_side([journal.dir])
        )

        assert verdict.cases["x"][1].usd == 0.0

    def test_a_run_whose_cost_is_not_known_is_not_compared(self, tmp_path: Path) -> None:
        journal = RunJournal(tmp_path, "a")
        wire = {"calls": 1, "input": 9, "cached": 0, "usd": 0.0, "unpriced": ["gpt-9"]}
        journal.append({"case_id": "x", "status": "passed", "duration_s": 1.0, "wire": wire})

        with pytest.raises(UnpricedModelError, match="gpt-9"):
            load_side([journal.dir])

    def test_sides_with_no_case_in_common_are_an_error(self, tmp_path: Path) -> None:
        before = load_side([_run(tmp_path, "a", {"x": ("passed", 0.02)})])
        after = load_side([_run(tmp_path, "b", {"y": ("passed", 0.02)})])

        with pytest.raises(NothingToCompareError):
            compare(before, after)
