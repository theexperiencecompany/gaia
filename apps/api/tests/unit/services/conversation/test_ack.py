"""The instant reaction: one JEV call decides whether a user's message gets an emoji tap, and which."""

import asyncio
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
import json
from typing import cast
from unittest.mock import AsyncMock, Mock, patch

import httpx
from prometheus_client import REGISTRY
from pydantic import ValidationError
import pytest
import respx

from app.constants.chat import ConversationSource
from app.constants.reactions import (
    OFFENSIVE_REACTION_EMOJI,
    REACTION_CONTEXT_MAX_CHARS,
    REACTION_EMOJI_INSTRUCTIONS,
    REACTION_EMOJI_QUESTION_KEY,
    REACTION_KIND_CRITERIA,
    REACTION_KIND_INSTRUCTIONS,
    REACTION_KIND_QUESTION_KEY,
    REACTION_PALETTE,
    REACTION_TIMEOUT_SECONDS,
    REACTION_UPSET_CRITERIA,
    REACTION_UPSET_INSTRUCTIONS,
    REACTION_UPSET_QUESTION_KEY,
    TELEGRAM_BOT_REACTION_EMOJI,
    ReactionReason,
)
from app.models.jev_models import JevDecisionsResponse
from app.services.conversation import ack
from app.services.conversation.ack import (
    ReactionDecision,
    decide_reaction,
    reaction_request,
    read_reaction,
)
from app.services.hil.jev_client import JevUnconfiguredError, decisions_url
from app.services.providers.provider_credentials_service import ProviderConfig
from tests.helpers import captured_wide_event, reaction_answers

_POST = "app.services.conversation.ack.post_decisions"
SEARCH = "🔎"


def _body(
    *,
    upset: float = 0.0,
    task: float = 1.0,
    sign_off: float = 0.0,
    emoji: str = SEARCH,
) -> JevDecisionsResponse:
    return JevDecisionsResponse.model_validate(
        reaction_answers(upset=upset, task=task, sign_off=sign_off, emoji=emoji)
    )


def _kind_answer(probabilities: dict[str, float]) -> JevDecisionsResponse:
    body = _body()
    body.answers[REACTION_KIND_QUESTION_KEY] = JevDecisionsResponse.model_validate(
        {
            "answers": {
                "k": {"type": "choice", "choice": "needs_words", "probabilities": probabilities}
            }
        }
    ).answers["k"]
    return body


def _failures(event: Mapping[str, object]) -> list[dict[str, object]]:
    warnings = event.get("warnings", [])
    assert isinstance(warnings, list)
    return [
        w
        for w in cast("list[dict[str, object]]", warnings)
        if w["msg"] == "reaction_ack.jev_failed"
    ]


class TestPlatformPalette:
    async def test_a_telegram_message_is_offered_only_emoji_telegram_lets_a_bot_set(self) -> None:
        post = AsyncMock(return_value=_body(emoji="👀"))
        with patch(_POST, post):
            decision = await decide_reaction(
                "find my flight email", "", ConversationSource.TELEGRAM
            )

        assert post.await_args is not None
        _, questions = post.await_args.args
        offered = questions[REACTION_EMOJI_QUESTION_KEY]["criteria"]
        assert isinstance(offered, dict)
        assert set(offered) == TELEGRAM_BOT_REACTION_EMOJI - OFFENSIVE_REACTION_EMOJI
        assert decision.emoji == "👀"

    async def test_a_telegram_answer_outside_telegrams_set_is_no_reaction(self) -> None:
        with patch(_POST, AsyncMock(return_value=_body(emoji=SEARCH))):
            decision = await decide_reaction(
                "find my flight email", "", ConversationSource.TELEGRAM
            )

        assert decision.reason is ReactionReason.MALFORMED
        assert decision.emoji is None

    async def test_a_web_message_keeps_the_full_palette(self) -> None:
        post = AsyncMock(return_value=_body())
        with patch(_POST, post):
            await decide_reaction("find my flight email", "", ConversationSource.WEB)

        assert post.await_args is not None
        assert post.await_args.args == reaction_request("find my flight email", "")


class TestReactionRequest:
    def test_the_request_is_byte_stable(self) -> None:
        state, questions = reaction_request("find my flight email", "Sure, what's next?")

        assert state == {
            "user_message": "find my flight email",
            "assistant_previous_message": "Sure, what's next?",
        }
        assert questions == {
            "upset": {
                "type": "noul",
                "instructions": REACTION_UPSET_INSTRUCTIONS,
                "criteria": dict(REACTION_UPSET_CRITERIA),
            },
            "kind": {
                "type": "choice",
                "instructions": REACTION_KIND_INSTRUCTIONS,
                "criteria": {str(k): v for k, v in REACTION_KIND_CRITERIA.items()},
            },
            "emoji": {
                "type": "choice",
                "instructions": REACTION_EMOJI_INSTRUCTIONS,
                "criteria": dict(REACTION_PALETTE),
            },
        }
        sent = json.dumps(questions, ensure_ascii=False)
        assert sent.index('"upset"') < sent.index('"kind"') < sent.index('"emoji"')
        assert sent.index('"task"') < sent.index('"sign_off"') < sent.index('"needs_words"')

    def test_the_previous_assistant_text_is_capped(self) -> None:
        state, _ = reaction_request("them too", "a" * 1000)

        assert state["assistant_previous_message"] == "a" * REACTION_CONTEXT_MAX_CHARS

    def test_an_empty_previous_assistant_text_is_sent_as_empty(self) -> None:
        state, _ = reaction_request("hi", "")

        assert state["assistant_previous_message"] == ""


class TestReadReaction:
    def test_exactly_at_the_threshold_reacts(self) -> None:
        decision = read_reaction(_body(upset=0.5, task=1.0))

        assert decision.reason is ReactionReason.REACTED
        assert decision.emoji == SEARCH

    def test_task_and_sign_off_add_up_to_the_threshold(self) -> None:
        decision = read_reaction(_body(task=0.25, sign_off=0.25, emoji="👍"))

        assert decision.emoji == "👍"
        assert (decision.p_task, decision.p_sign_off, decision.upset) == (0.25, 0.25, 0.0)

    def test_just_below_the_threshold_gives_no_reaction(self) -> None:
        decision = read_reaction(_body(upset=0.0, task=0.2499, sign_off=0.25))

        assert decision.emoji is None
        assert decision.reason is ReactionReason.NEEDS_WORDS

    def test_a_high_upset_blocks_a_clear_task(self) -> None:
        decision = read_reaction(_body(upset=0.9, task=1.0))

        assert decision.emoji is None
        assert decision.reason is ReactionReason.UPSET
        assert decision.upset == 0.9

    def test_needs_words_dominant_gives_no_reaction(self) -> None:
        decision = read_reaction(_body(task=0.1, sign_off=0.05))

        assert decision.emoji is None
        assert decision.reason is ReactionReason.NEEDS_WORDS

    def test_two_passing_factors_whose_product_misses_is_below_threshold(self) -> None:
        decision = read_reaction(_body(upset=0.4, task=0.6, sign_off=0.1))

        assert decision.emoji is None
        assert decision.reason is ReactionReason.BELOW_THRESHOLD

    def test_upset_exactly_at_the_threshold_is_not_upset(self) -> None:
        decision = read_reaction(_body(upset=0.5, task=0.8))

        assert decision.emoji is None
        assert decision.reason is ReactionReason.BELOW_THRESHOLD

    def test_wordless_exactly_at_the_threshold_does_not_need_words(self) -> None:
        decision = read_reaction(_body(upset=0.2, task=0.25, sign_off=0.25))

        assert decision.emoji is None
        assert decision.reason is ReactionReason.BELOW_THRESHOLD

    def test_a_certainly_upset_user_gets_no_reaction(self) -> None:
        decision = read_reaction(_body(upset=1.0, task=1.0))

        assert decision.emoji is None
        assert decision.reason is ReactionReason.UPSET

    def test_a_kind_answer_without_sign_off_counts_it_as_zero(self) -> None:
        decision = read_reaction(_kind_answer({"task": 0.4, "needs_words": 0.6}))

        assert (decision.p_task, decision.p_sign_off) == (0.4, 0.0)
        assert decision.reason is ReactionReason.NEEDS_WORDS

    def test_a_kind_answer_without_task_counts_it_as_zero(self) -> None:
        decision = read_reaction(_kind_answer({"sign_off": 0.4, "needs_words": 0.6}))

        assert (decision.p_task, decision.p_sign_off) == (0.0, 0.4)
        assert decision.reason is ReactionReason.NEEDS_WORDS

    def test_an_emoji_outside_the_palette_raises(self) -> None:
        with pytest.raises(ValueError) as raised:
            read_reaction(_body(emoji="🍕"))

        assert str(raised.value) == "unknown JEV reaction emoji choice: '🍕'"

    def test_a_kind_outside_the_rule_raises(self) -> None:
        body = _body()
        body.answers[REACTION_KIND_QUESTION_KEY] = JevDecisionsResponse.model_validate(
            {"answers": {"k": {"type": "choice", "choice": "chat", "probabilities": {"chat": 1.0}}}}
        ).answers["k"]

        with pytest.raises(ValueError) as raised:
            read_reaction(body)

        assert str(raised.value) == "unknown JEV reaction kind choice: 'chat'"

    @pytest.mark.parametrize(
        "question",
        [REACTION_UPSET_QUESTION_KEY, REACTION_KIND_QUESTION_KEY, REACTION_EMOJI_QUESTION_KEY],
    )
    def test_a_missing_answer_raises(self, question: str) -> None:
        body = _body()
        del body.answers[question]

        with pytest.raises(ValueError):
            read_reaction(body)

    def test_a_kind_answer_without_probabilities_raises(self) -> None:
        body = _body()
        body.answers[REACTION_KIND_QUESTION_KEY] = JevDecisionsResponse.model_validate(
            {"answers": {"k": {"type": "choice", "choice": "task"}}}
        ).answers["k"]

        with pytest.raises(ValueError, match="probabilities"):
            read_reaction(body)


class TestReactionDecision:
    def test_an_emoji_without_a_reaction_cannot_be_built(self) -> None:
        with pytest.raises(ValidationError, match="emoji '🔎' contradicts reason 'upset'"):
            ReactionDecision(emoji=SEARCH, reason=ReactionReason.UPSET)

    def test_a_reaction_without_an_emoji_cannot_be_built(self) -> None:
        with pytest.raises(ValidationError):
            ReactionDecision(emoji=None, reason=ReactionReason.REACTED)


class TestDecideReaction:
    async def test_a_clear_task_reacts_and_records_the_decision(self) -> None:
        clock = Mock(perf_counter=Mock(side_effect=[100.0, 102.0]))
        post = AsyncMock(return_value=_body(upset=0.1, task=0.9))
        with patch(_POST, post), patch.object(ack, "time", clock):
            async with captured_wide_event() as event:
                decision = await decide_reaction("find my flight email", "", ConversationSource.WEB)

        assert decision.emoji == SEARCH
        assert post.await_args is not None
        assert post.await_args.args == reaction_request("find my flight email", "")
        assert event["reaction_ack"] == {
            "outcome": "reacted",
            "reason": "reacted",
            "emoji": SEARCH,
            "upset": 0.1,
            "p_task": 0.9,
            "p_sign_off": 0.0,
            "latency_ms": 2000,
        }
        assert _failures(event) == []

    async def test_each_decision_is_counted_under_its_outcome_and_reason(self) -> None:
        labels = {"outcome": "none", "reason": "jev_malformed"}
        before = REGISTRY.get_sample_value("reaction_ack_decision_total", labels) or 0.0

        with patch(_POST, AsyncMock(return_value=_body(emoji="🍕"))):
            await decide_reaction("order pizza", "", ConversationSource.WEB)

        assert REGISTRY.get_sample_value("reaction_ack_decision_total", labels) == before + 1

    @pytest.mark.parametrize(
        ("error", "reason"),
        [
            (httpx.ConnectError("refused"), ReactionReason.ERROR),
            (
                httpx.HTTPStatusError(
                    "502", request=httpx.Request("POST", "http://j"), response=httpx.Response(502)
                ),
                ReactionReason.ERROR,
            ),
            (httpx.ReadTimeout("slow"), ReactionReason.TIMEOUT),
            (ValueError("not json"), ReactionReason.MALFORMED),
            (RuntimeError("boom"), ReactionReason.ERROR),
        ],
    )
    async def test_a_failure_gives_no_reaction_and_warns(
        self, error: Exception, reason: ReactionReason
    ) -> None:
        with patch(_POST, AsyncMock(side_effect=error)):
            async with captured_wide_event() as event:
                decision = await decide_reaction("send it", "Drafted.", ConversationSource.WEB)

        assert decision.emoji is None
        assert decision.reason is reason
        assert event["reaction_ack"]["outcome"] == "none"
        assert event["reaction_ack"]["reason"] == reason.value
        (failure,) = _failures(event)
        assert failure["reason"] == reason.value
        assert failure["error"] == str(error)
        assert failure["error_type"] == type(error).__name__

    async def test_a_long_failure_message_is_cut_to_300_characters(self) -> None:
        with patch(_POST, AsyncMock(side_effect=RuntimeError("x" * 400))):
            async with captured_wide_event() as event:
                await decide_reaction("send it", "", ConversationSource.WEB)

        (failure,) = _failures(event)
        assert failure["error"] == "x" * 300

    async def test_an_out_of_palette_emoji_is_malformed(self) -> None:
        with patch(_POST, AsyncMock(return_value=_body(emoji="🍕"))):
            async with captured_wide_event() as event:
                decision = await decide_reaction("order pizza", "", ConversationSource.WEB)

        assert decision.emoji is None
        assert decision.reason is ReactionReason.MALFORMED
        assert _failures(event)[0]["reason"] == "jev_malformed"

    async def test_an_answer_slower_than_the_budget_times_out(self) -> None:
        async def never_answers(*_: object, **__: object) -> JevDecisionsResponse:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        with patch.object(ack, "REACTION_TIMEOUT_SECONDS", 0.01), patch(_POST, never_answers):
            async with captured_wide_event() as event:
                decision = await decide_reaction("find it", "", ConversationSource.WEB)

        assert decision.reason is ReactionReason.TIMEOUT
        assert decision.emoji is None
        assert _failures(event)[0]["reason"] == "jev_timeout"

    async def test_no_openrouter_key_is_unconfigured_and_does_not_warn(self) -> None:
        with patch(_POST, AsyncMock(side_effect=JevUnconfiguredError("no key"))):
            async with captured_wide_event() as event:
                decision = await decide_reaction("find it", "", ConversationSource.WEB)

        assert decision.reason is ReactionReason.UNCONFIGURED
        assert decision.emoji is None
        assert event["reaction_ack"]["reason"] == "jev_unconfigured"
        assert _failures(event) == []


@asynccontextmanager
async def _silent_jev(reached: asyncio.Event) -> AsyncGenerator[str]:
    """Serve an OpenRouter base whose Decisions route accepts the connection and never answers."""
    held: list[asyncio.StreamWriter] = []

    async def hold(_: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        held.append(writer)
        reached.set()

    server = await asyncio.start_server(hold, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}/api/v1"
    finally:
        for writer in held:
            writer.close()
        server.close()
        await server.wait_closed()


class _Clock:
    """The running loop's clock, which moves only when a test moves it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        loop = asyncio.get_running_loop()
        self.now = loop.time()
        monkeypatch.setattr(loop, "time", lambda: self.now)

    async def move(self, seconds: float) -> None:
        """Let this much time pass, and everything it wakes run."""
        self.now += seconds
        for _ in range(20):
            await asyncio.sleep(0)


async def _ends_at_the_deadline(
    reached: asyncio.Event, monkeypatch: pytest.MonkeyPatch
) -> ReactionDecision:
    """Start a decision and return it, once it has waited out the whole deadline and not a moment more."""
    clock = _Clock(monkeypatch)
    deciding = asyncio.create_task(decide_reaction("find it", "", ConversationSource.WEB))
    waiting = asyncio.create_task(reached.wait())
    await asyncio.wait({deciding, waiting}, return_when=asyncio.FIRST_COMPLETED)
    if deciding.done():
        waiting.cancel()
        return deciding.result()
    await clock.move(REACTION_TIMEOUT_SECONDS - 0.01)
    assert not deciding.done()
    await clock.move(0.02)
    assert deciding.done()
    return deciding.result()


class TestTheDeadlineIsAWallClockBound:
    @pytest.fixture(autouse=True)
    def _keyed(self) -> object:
        key = ProviderConfig(api_key="or-key")  # pragma: allowlist secret
        with patch("app.services.hil.jev_client.resolve", AsyncMock(return_value=key)):
            yield

    async def test_the_call_builds_no_http_client(self) -> None:
        with (
            respx.mock(assert_all_called=True) as router,
            patch("httpx.AsyncClient", side_effect=AssertionError("client built on the call")),
        ):
            router.post(decisions_url(None)).respond(json=reaction_answers())
            decision = await decide_reaction("find my flight email", "", ConversationSource.WEB)

        assert decision.reason is ReactionReason.REACTED

    async def test_a_connection_that_never_comes_times_out_on_time(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reached = asyncio.Event()

        async def never_connects(_: httpx.Request) -> httpx.Response:
            reached.set()
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        with respx.mock(assert_all_called=False) as router:
            router.post(decisions_url(None)).mock(side_effect=never_connects)
            decision = await _ends_at_the_deadline(reached, monkeypatch)

        assert decision.reason is ReactionReason.TIMEOUT
        assert decision.emoji is None

    async def test_a_server_that_never_answers_times_out_on_time(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reached = asyncio.Event()
        async with _silent_jev(reached) as base_url:
            silent = ProviderConfig(api_key="or-key", base_url=base_url)  # pragma: allowlist secret
            with patch("app.services.hil.jev_client.resolve", AsyncMock(return_value=silent)):
                decision = await _ends_at_the_deadline(reached, monkeypatch)

        assert decision.reason is ReactionReason.TIMEOUT
        assert decision.emoji is None
