"""The rate-limit card: how a blocked call is described to the frontend.

build_rate_limit_card is the one payload shape every limit surface renders
(the tool decorator here, the LLM budget wall, the free memory cap), and
with_rate_limiting is the caller that fills it in from a 429 the tiered
limiter raised. Both are asserted directly — the decorator's consumers only
ever exercise the pass-through path, so nothing else runs this code.
"""

from collections.abc import Generator
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
import pytest

from app.api.v1.middleware.tiered_rate_limiter import (
    CostBudgetExceededException,
    RateLimitExceededException,
)
from app.config.rate_limits import RateLimitPeriod
from app.config.settings import settings
from app.constants.llm import (
    FREE_DAILY_COST_BUDGET_USD,
    PRO_MONTHLY_COST_BUDGET_USD,
)
from app.constants.log_tags import LogTag
from app.decorators import rate_limiting as rl
from app.models.payment_models import PlanType
from app.models.rate_limit_card_models import RateLimitCardData
from app.models.usage_models import UsageInfo
from app.models.user_models import AuthenticatedUser
from app.services.limit_hits import LimitHitOrigin
from app.services.turn_timings import TurnPhase, TurnStep, begin_turn_timings
from shared.py.analytics import UserId
from tests.helpers import last_await, present

RESET_AT = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
USER_ID = "6812f0b3c9a14e2b7d5a91cc"


class TestBuildRateLimitCard:
    """The stream-card payload the frontend's RateLimitCard renders."""

    def test_the_card_is_a_system_rate_limit_tool_payload(self) -> None:
        card = rl.build_rate_limit_card(
            RateLimitCardData(
                feature="generate_image",
                plan_required="pro",
                reset_time="2026-03-01T12:00:00+00:00",
                current_plan="free",
            )
        )

        assert card["tool_data"]["tool_name"] == "rate_limit_data"
        assert card["tool_data"]["tool_category"] == "system"
        assert card["tool_data"]["data"] == {
            "feature": "generate_image",
            "plan_required": "pro",
            "reset_time": "2026-03-01T12:00:00+00:00",
            "current_plan": "free",
            "message": None,
        }

    def test_the_card_is_stamped_with_a_utc_timestamp(self) -> None:
        card = rl.build_rate_limit_card(
            RateLimitCardData(
                feature="generate_image",
                plan_required=None,
                reset_time=None,
                current_plan="free",
            )
        )

        stamped = datetime.fromisoformat(present(card["tool_data"]["timestamp"]))
        assert stamped.utcoffset() is not None  # never a naive local time
        assert present(stamped.utcoffset()).total_seconds() == 0

    def test_an_explicit_message_travels_with_the_card(self) -> None:
        card = rl.build_rate_limit_card(
            RateLimitCardData(
                feature="memory",
                plan_required="pro",
                reset_time=None,
                current_plan="free",
                message="You have reached the free memory cap.",
            )
        )

        assert card["tool_data"]["data"]["message"] == "You have reached the free memory cap."

    def test_no_message_means_a_null_message(self) -> None:
        """The frontend renders its own default copy; an empty string would override it with a blank line."""
        card = rl.build_rate_limit_card(
            RateLimitCardData(
                feature="memory",
                plan_required=None,
                reset_time=None,
                current_plan="free",
            )
        )

        assert card["tool_data"]["data"]["message"] is None


async def _limited_tool(config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run a rate-limited tool body; never reached once the limiter raises."""
    return {"ran": True}


async def _call_blocked_tool(
    exceeded: RateLimitExceededException,
    *,
    plan: PlanType | str = PlanType.FREE,
    writer: MagicMock | None = None,
    in_graph_run: bool = True,
) -> None:
    """Drive the decorated tool with the limiter refusing the call."""
    decorated = rl.with_rate_limiting(feature_key="generate_image")(_limited_tool)
    stream = (
        patch.object(rl, "current_stream_writer", return_value=writer or MagicMock())
        if in_graph_run
        else nullcontext()
    )
    with (
        patch(
            "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
            new=AsyncMock(return_value=plan),
        ),
        patch(
            "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
            new=AsyncMock(side_effect=exceeded),
        ),
        stream,
    ):
        await decorated(config={"metadata": {"user_id": USER_ID}})


class TestBlockedToolStreamsItsCard:
    """A tool refused by the tiered limiter emits the inline card, then raises."""

    async def test_the_card_describes_the_blocked_feature_and_the_users_plan(self) -> None:
        writer = MagicMock()

        with pytest.raises(rl.LangChainRateLimitError):
            await _call_blocked_tool(
                RateLimitExceededException(
                    feature="generate_image",
                    plan_required="pro",
                    reset_time=RESET_AT,
                ),
                plan=PlanType.PRO,
                writer=writer,
            )

        card = writer.call_args.args[0]
        assert card["tool_data"]["data"] == {
            "feature": "generate_image",
            "plan_required": "pro",
            "reset_time": RESET_AT.isoformat(),
            "current_plan": "pro",
            "message": None,
        }

    async def test_a_plain_count_limit_offers_no_upgrade(self) -> None:
        """Nothing to upsell when only the count ran out; an invented plan_required would pitch a pointless upgrade."""
        writer = MagicMock()

        with pytest.raises(rl.LangChainRateLimitError):
            await _call_blocked_tool(
                RateLimitExceededException(feature="generate_image", reset_time=RESET_AT),
                writer=writer,
            )

        card = writer.call_args.args[0]
        assert card["tool_data"]["data"]["plan_required"] is None
        assert card["tool_data"]["data"]["current_plan"] == "free"

    async def test_the_raised_exception_carries_the_limit_details(self) -> None:
        with pytest.raises(rl.LangChainRateLimitError) as raised:
            await _call_blocked_tool(
                RateLimitExceededException(
                    feature="generate_image",
                    plan_required="pro",
                    reset_time=RESET_AT,
                )
            )

        assert raised.value.feature == "generate_image"
        assert raised.value.reset_time == RESET_AT.isoformat()
        assert raised.value.detail["plan_required"] == "pro"

    async def test_the_agent_facing_message_is_pinned_exactly(self) -> None:
        """Every clause (base line, reset, upsell) is pinned so the mutation gate notices if any stops reaching the model."""
        exc = rl.LangChainRateLimitError(
            feature="generate_image",
            detail={"plan_required": "pro", "current_plan": "free"},
            reset_time=RESET_AT.isoformat(),
        )

        assert str(exc) == (
            "Rate limit exceeded for generate_image."
            f" Resets at {RESET_AT.isoformat()}."
            " Upgrade to PRO for higher limits."
            " This user does not have Pro: offer it to them and call"
            " `create_upgrade_link` for a checkout link if they want it."
        )

    async def test_someone_without_pro_is_pointed_at_the_upgrade_tool(self) -> None:
        """A wall with no way past it reads as a dead end, so the agent-facing message names the tool that mints a checkout link."""
        with pytest.raises(rl.LangChainRateLimitError) as raised:
            await _call_blocked_tool(
                RateLimitExceededException(
                    feature="generate_image", reset_time=RESET_AT, current_plan="free"
                )
            )

        assert str(raised.value) == (
            "Rate limit exceeded for generate_image."
            f" Resets at {RESET_AT.isoformat()}."
            " This user does not have Pro: offer it to them and call"
            " `create_upgrade_link` for a checkout link if they want it."
        )

    async def test_a_pro_user_is_not_pitched_an_upgrade(self) -> None:
        with pytest.raises(rl.LangChainRateLimitError) as raised:
            await _call_blocked_tool(
                RateLimitExceededException(
                    feature="generate_image", reset_time=RESET_AT, current_plan="pro"
                )
            )

        assert str(raised.value) == (
            f"Rate limit exceeded for generate_image. Resets at {RESET_AT.isoformat()}."
        )

    async def test_no_streaming_context_still_blocks_the_call(self) -> None:
        """The card is decoration; outside a LangGraph run there is no writer and the refusal must still reach the agent."""
        with pytest.raises(rl.LangChainRateLimitError):
            await _call_blocked_tool(
                RateLimitExceededException(feature="generate_image", reset_time=RESET_AT),
                in_graph_run=False,
            )


class TestAllowedCallRecordsTheContext:
    """The passing path stashes the plan for the response metadata.

    Plans normally arrive as a PlanType, but the fallback branch stringifies
    whatever else the cache hands back, and it must stringify that value.
    """

    @staticmethod
    async def _run_allowed(plan: object) -> rl.RateLimitUsage:
        decorated = rl.with_rate_limiting(feature_key="generate_image")(_limited_tool)
        with (
            patch(
                "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=plan),
            ),
            patch(
                "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
                new=AsyncMock(
                    return_value={"day": SimpleNamespace(used=1, limit=5, reset_time=RESET_AT)}
                ),
            ),
        ):
            await decorated(config={"metadata": {"user_id": USER_ID}})
        return present(rl.rate_limit_context.get())

    async def test_a_non_enum_plan_is_stringified_into_the_context(self) -> None:
        context = await self._run_allowed("legacy_plan")

        assert context["user_plan"] == "legacy_plan"
        assert context["feature_key"] == "generate_image"

    async def test_an_enum_plan_records_its_value(self) -> None:
        context = await self._run_allowed(PlanType.PRO)

        assert context["user_plan"] == PlanType.PRO.value


class TestPlanLabel:
    """One helper feeds both the passing context and the refusal card."""

    def test_an_enum_plan_uses_its_wire_value(self) -> None:
        assert rl.plan_label(PlanType.PRO) == PlanType.PRO.value

    def test_anything_else_stringifies_itself(self) -> None:
        assert rl.plan_label("legacy_plan") == "legacy_plan"
        assert rl.plan_label(None) == "None"


class TestBlockedCallLabelsANonEnumPlan:
    async def test_the_card_carries_the_stringified_plan(self) -> None:
        writer = MagicMock()

        with pytest.raises(rl.LangChainRateLimitError):
            await _call_blocked_tool(
                RateLimitExceededException(
                    feature="generate_image",
                    plan_required="pro",
                    reset_time=RESET_AT,
                ),
                plan="legacy_plan",
                writer=writer,
            )

        assert writer.call_args.args[0]["tool_data"]["data"]["current_plan"] == "legacy_plan"


class TestTokenCounting:
    """With count_tokens on, a dict result's tokens_used is logged."""

    @staticmethod
    async def _run(tokens_used: Any) -> MagicMock:
        async def tool(config: dict[str, Any] | None = None) -> dict[str, Any]:
            return {"ran": True, "tokens_used": tokens_used}

        decorated = rl.with_rate_limiting(feature_key="generate_image", count_tokens=True)(tool)
        with (
            patch(
                "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.FREE),
            ),
            patch(
                "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
                new=AsyncMock(return_value={}),
            ),
            patch("app.decorators.rate_limiting.log") as log,
        ):
            await decorated(config={"metadata": {"user_id": USER_ID}})
        return log

    async def test_a_positive_usage_is_logged_with_its_feature(self) -> None:
        log = await self._run(42)

        log.debug.assert_any_call(
            f"{LogTag.API} Token usage recorded",
            tokens_used=42,
            feature_key="generate_image",
        )

    async def test_zero_usage_logs_no_token_line(self) -> None:
        log = await self._run(0)

        assert all("Token usage recorded" not in str(c.args[0]) for c in log.debug.call_args_list)

    async def test_a_single_token_still_counts(self) -> None:
        log = await self._run(1)

        log.debug.assert_any_call(
            f"{LogTag.API} Token usage recorded",
            tokens_used=1,
            feature_key="generate_image",
        )

    async def test_a_missing_tokens_key_logs_nothing(self) -> None:
        """A dict result without tokens_used is not an error and logs no usage line — the default must read as zero, not truthy."""

        async def tool(config: dict[str, Any] | None = None) -> dict[str, Any]:
            return {"ran": True}

        decorated = rl.with_rate_limiting(feature_key="generate_image", count_tokens=True)(tool)
        with (
            patch(
                "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.FREE),
            ),
            patch(
                "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
                new=AsyncMock(return_value={}),
            ),
            patch("app.decorators.rate_limiting.log") as log,
        ):
            await decorated(config={"metadata": {"user_id": USER_ID}})

        assert all("Token usage recorded" not in str(c.args[0]) for c in log.debug.call_args_list)


class TestAttachUsageMetadata:
    """The exact response-metadata contract a passing call exposes."""

    def test_usage_metadata_is_pinned_exactly(self) -> None:
        rl.rate_limit_context.set(
            {
                "feature_key": "generate_image",
                "usage_info": {
                    "day": UsageInfo(used=3, limit=50, reset_time=RESET_AT),
                    "month": UsageInfo.model_construct(used=0, limit=100, reset_time=None),
                },
                "user_plan": "pro",
            }
        )
        result: dict[str, Any] = {}
        try:
            rl._attach_usage_metadata(result)
        finally:
            rl.rate_limit_context.set(None)

        assert result == {
            "_rate_limit_info": {
                "feature": "generate_image",
                "plan": "pro",
                "usage": {
                    "day": {"used": 3, "limit": 50, "reset_time": RESET_AT.isoformat()},
                    "month": {"used": 0, "limit": 100, "reset_time": None},
                },
            }
        }

    def test_no_stashed_context_leaves_the_result_alone(self) -> None:
        rl.rate_limit_context.set(None)
        result: dict[str, Any] = {"ran": True}

        rl._attach_usage_metadata(result)

        assert result == {"ran": True}


class TestSystemBypass:
    """bypass_for_system skips metering ONLY for backend-initiated runs."""

    @staticmethod
    async def _run(initiator: str | None) -> AsyncMock:
        async def tool(config: dict[str, Any] | None = None) -> dict[str, Any]:
            return {"ran": True}

        decorated = rl.with_rate_limiting(feature_key="generate_image", bypass_for_system=True)(
            tool
        )
        token = rl.user_context.set(
            cast(rl.UserRateLimitContext, {"user_id": USER_ID, "initiator": initiator})
        )
        try:
            with (
                patch(
                    "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
                    new=AsyncMock(return_value=PlanType.FREE),
                ),
                patch(
                    "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
                    new=AsyncMock(return_value={}),
                ) as check,
            ):
                await decorated(config={"metadata": {"user_id": USER_ID}})
        finally:
            rl.user_context.reset(token)
        return check

    async def test_a_backend_initiator_skips_the_limiter(self) -> None:
        check = await self._run("backend")

        check.assert_not_awaited()

    async def test_a_frontend_initiator_is_still_metered(self) -> None:
        check = await self._run("frontend")

        check.assert_awaited_once()


async def _endpoint() -> dict[str, bool]:
    """Run a rate-limited endpoint body."""
    return {"ok": True}


class TestTieredRateLimitMetersUnderItsOrigin:
    """The decorator's origin has to survive the hop into the limiter.

    A background run metered as interactive is recorded as the user's own.
    """

    @staticmethod
    async def _call(origin: LimitHitOrigin | None) -> AsyncMock:
        decorated = (
            rl.tiered_rate_limit("chat_messages", origin=origin)
            if origin is not None
            else rl.tiered_rate_limit("chat_messages")
        )(_endpoint)
        with (
            # tiered_rate_limit resolves the caller via
            # app.core.request_context.resolve_caller, which reads
            # get_authenticated_user from its own module.
            patch(
                "app.core.request_context.get_authenticated_user",
                return_value=AuthenticatedUser(user_id=USER_ID),
            ),
            patch(
                "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
                new_callable=AsyncMock,
                return_value=PlanType.FREE,
            ),
            patch(
                "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
                new_callable=AsyncMock,
            ) as mock_check,
        ):
            assert await decorated() == {"ok": True}
        return mock_check

    async def test_a_background_decorator_meters_a_background_hit(self) -> None:
        mock_check = await self._call(LimitHitOrigin.BACKGROUND)

        assert last_await(mock_check).kwargs["origin"] is LimitHitOrigin.BACKGROUND

    async def test_an_undeclared_origin_meters_as_interactive(self) -> None:
        mock_check = await self._call(None)

        assert last_await(mock_check).kwargs["origin"] is LimitHitOrigin.INTERACTIVE


class TestTieredRateLimitCallerResolution:
    """The caller-resolution branches at the top of the decorator.

    A public route with nobody to bill, an authenticated-but-id-less caller,
    and the bot-style kwarg/positional fallback resolve_caller itself covers.
    """

    async def test_unauthenticated_call_bypasses_the_limiter_entirely(self) -> None:
        decorated = rl.tiered_rate_limit("chat_messages")(_endpoint)
        with (
            patch("app.core.request_context.get_authenticated_user", return_value=None),
            patch(
                "app.decorators.rate_limiting.enforce_tiered_limit", new_callable=AsyncMock
            ) as mock_enforce,
        ):
            result = await decorated()

        assert result == {"ok": True}
        mock_enforce.assert_not_awaited()

    async def test_a_caller_without_user_id_is_a_401(self) -> None:
        decorated = rl.tiered_rate_limit("chat_messages")(_endpoint)
        with patch(
            "app.core.request_context.get_authenticated_user",
            return_value=AuthenticatedUser(user_id="", email="x@example.com"),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await decorated()

        assert exc_info.value.status_code == 401
        assert exc_info.value.detail == "User ID not found"

    async def test_falls_back_to_an_explicit_user_kwarg_with_no_request_context(self) -> None:
        async def echo(**kwargs: Any) -> dict[str, Any]:
            return kwargs

        decorated = rl.tiered_rate_limit("chat_messages")(echo)
        with (
            patch("app.core.request_context.get_authenticated_user", return_value=None),
            patch(
                "app.decorators.rate_limiting.enforce_tiered_limit", new_callable=AsyncMock
            ) as mock_enforce,
        ):
            kwarg_user = AuthenticatedUser(user_id="kwarg-user")
            result = await decorated(user=kwarg_user)

        assert result == {"user": kwarg_user}
        mock_enforce.assert_awaited_once_with("kwarg-user", "chat_messages", origin=None)

    async def test_unauthenticated_bypass_forwards_positional_and_keyword_args(self) -> None:
        """The bypass calls the wrapped function with its original args and kwargs, or it silently breaks endpoints taking either."""

        async def echo(*args: Any, **kwargs: Any) -> dict[str, Any]:
            return {"args": args, "kwargs": kwargs}

        decorated = rl.tiered_rate_limit("chat_messages")(echo)
        with (
            patch("app.core.request_context.get_authenticated_user", return_value=None),
            patch(
                "app.decorators.rate_limiting.enforce_tiered_limit", new_callable=AsyncMock
            ) as mock_enforce,
        ):
            result = await decorated("pos1", "pos2", extra="value")

        assert result == {"args": ("pos1", "pos2"), "kwargs": {"extra": "value"}}
        mock_enforce.assert_not_awaited()


@contextmanager
def _budget_of(spent: float, plan: PlanType) -> Generator[MagicMock]:
    """Run the real budget comparison against a mocked spend.

    Yields the seam that records the hit, so a test can assert what the wall booked.
    """
    with (
        patch(
            "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
            new_callable=AsyncMock,
            return_value=plan,
        ),
        patch(
            "app.decorators.rate_limiting.get_cost",
            new_callable=AsyncMock,
            return_value=spent,
        ),
        patch("app.decorators.rate_limiting.capture_limit_hit") as hit,
    ):
        yield hit


class TestDailyCostBudget:
    """The rolling USD wall blocks with the same 429 shape the count limiter raises.

    It also records the hit.
    """

    async def test_spend_under_the_budget_passes_and_books_nothing(self) -> None:
        with _budget_of(FREE_DAILY_COST_BUDGET_USD / 2, PlanType.FREE) as hit:
            await rl.enforce_cost_budget(USER_ID, "chat_messages")

        hit.assert_not_called()

    async def test_the_dev_unlimited_flag_lifts_an_exhausted_budget(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "DEV_UNLIMITED_RATE_LIMITS", True)
        with _budget_of(FREE_DAILY_COST_BUDGET_USD, PlanType.FREE) as hit:
            await rl.enforce_cost_budget(USER_ID, "chat_messages")

        hit.assert_not_called()

    async def test_an_exhausted_budget_blocks_with_an_upgrade_429(self) -> None:
        with (
            _budget_of(FREE_DAILY_COST_BUDGET_USD, PlanType.FREE),
            pytest.raises(CostBudgetExceededException) as raised,
        ):
            await rl.enforce_cost_budget(USER_ID, "chat_messages")

        detail: object = raised.value.detail
        assert isinstance(detail, dict)
        assert raised.value.status_code == 429
        assert detail["feature"] == "chat_messages"
        assert detail["plan_required"] == PlanType.PRO.value
        assert detail["current_plan"] == PlanType.FREE.value
        assert detail["message"] == (
            "You've used today's allowance, so I can't reply until it resets. "
            "Pro gives you a lot more room."
        )

    async def test_the_hit_names_the_user_feature_plan_and_origin(self) -> None:
        """Every argument is load-bearing: the feature names the wall and the origin says who ran into it."""
        with _budget_of(FREE_DAILY_COST_BUDGET_USD, PlanType.FREE) as hit:
            with pytest.raises(CostBudgetExceededException):
                await rl.enforce_cost_budget(
                    USER_ID, "chat_messages", origin=LimitHitOrigin.BACKGROUND
                )

        hit.assert_called_once_with(
            UserId(USER_ID),
            "chat_messages",
            PlanType.FREE,
            origin=LimitHitOrigin.BACKGROUND,
            window="day",
        )

    async def test_an_undeclared_origin_books_an_interactive_hit(self) -> None:
        with _budget_of(FREE_DAILY_COST_BUDGET_USD, PlanType.FREE) as hit:
            with pytest.raises(CostBudgetExceededException):
                await rl.enforce_cost_budget(USER_ID, "chat_messages")

        assert hit.call_args.kwargs["origin"] is LimitHitOrigin.INTERACTIVE

    async def test_a_paid_plan_is_blocked_without_an_upgrade_pitch(self) -> None:
        """PRO is the top plan — there is nothing to upgrade to."""
        with (
            _budget_of(1_000.0, PlanType.PRO),
            pytest.raises(CostBudgetExceededException) as raised,
        ):
            await rl.enforce_cost_budget(USER_ID, "chat_messages")

        detail: object = raised.value.detail
        assert isinstance(detail, dict)
        assert "plan_required" not in detail
        assert detail["current_plan"] == PlanType.PRO.value
        assert detail["message"] == (
            "You've used today's allowance, so I can't reply until it resets."
        )
        assert raised.value.period is RateLimitPeriod.DAY


@contextmanager
def _spend_of(*, day: float, month: float, plan: PlanType) -> Generator[None]:
    """Run the real gate against a per-window spend."""

    async def _get_cost(user_id: str, period: RateLimitPeriod) -> float:
        return {(USER_ID, RateLimitPeriod.DAY): day, (USER_ID, RateLimitPeriod.MONTH): month}[
            (user_id, period)
        ]

    with (
        patch(
            "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
            new_callable=AsyncMock,
            return_value=plan,
        ),
        patch("app.decorators.rate_limiting.get_cost", _get_cost),
    ):
        yield


class TestMonthlyCostBudget:
    """At 100% of Pro's monthly allowance usage stops until the month resets."""

    async def test_a_pro_user_at_the_monthly_allowance_is_paused_until_the_month_resets(
        self,
    ) -> None:
        reset = datetime(2099, 2, 15, tzinfo=UTC)
        with (
            _spend_of(day=0.5, month=PRO_MONTHLY_COST_BUDGET_USD + 0.1234567, plan=PlanType.PRO),
            patch(
                "app.decorators.rate_limiting.monthly_allowance_window",
                AsyncMock(side_effect=lambda user_id: {USER_ID: ("20990115", reset)}[user_id]),
            ),
            patch("app.decorators.rate_limiting.log") as log,
            patch("app.decorators.rate_limiting.capture_limit_hit") as hit,
            patch(
                "app.decorators.rate_limiting.current_limit_origin",
                return_value=LimitHitOrigin.INTERACTIVE,
            ),
            pytest.raises(CostBudgetExceededException) as raised,
        ):
            await rl.enforce_cost_budget(USER_ID, "chat_messages")

        hit.assert_called_once_with(
            UserId(USER_ID),
            "chat_messages",
            PlanType.PRO,
            origin=LimitHitOrigin.INTERACTIVE,
            window="month",
        )
        assert raised.value.status_code == 429
        assert raised.value.period is RateLimitPeriod.MONTH
        assert raised.value.detail == {
            "code": "rate_limit_exceeded",
            "feature": "chat_messages",
            "message": "You've used this month's allowance, so I can't reply until it "
            "resets on February 15.",
            "reset_time": reset.isoformat(),
            "current_plan": PlanType.PRO.value,
            "period": "month",
        }
        assert log.warning.call_args.args == ("[API] Monthly cost budget exhausted",)
        assert log.warning.call_args.kwargs == {
            "user": {"id": USER_ID},
            "user_plan": PlanType.PRO.value,
            "spent_usd": pytest.approx(PRO_MONTHLY_COST_BUDGET_USD + 0.123457, abs=1e-9),
            "feature_key": "chat_messages",
        }

    async def test_a_pro_user_one_cent_short_of_the_allowance_runs(self) -> None:
        with (
            _spend_of(day=0.5, month=PRO_MONTHLY_COST_BUDGET_USD - 0.01, plan=PlanType.PRO),
            patch("app.decorators.rate_limiting.capture_limit_hit") as hit,
        ):
            await rl.enforce_cost_budget(USER_ID, "chat_messages")

        hit.assert_not_called()

    async def test_a_pro_user_at_the_daily_guard_records_a_daily_refusal(self) -> None:
        with (
            _spend_of(day=1_000.0, month=0.0, plan=PlanType.PRO),
            patch("app.decorators.rate_limiting.capture_limit_hit") as hit,
            patch(
                "app.decorators.rate_limiting.current_limit_origin",
                return_value=LimitHitOrigin.BACKGROUND,
            ),
            pytest.raises(CostBudgetExceededException),
        ):
            await rl.enforce_cost_budget(USER_ID, "trigger_workflow_executions")

        hit.assert_called_once_with(
            UserId(USER_ID),
            "trigger_workflow_executions",
            PlanType.PRO,
            origin=LimitHitOrigin.BACKGROUND,
            window="day",
        )

    async def test_free_has_no_monthly_wall(self) -> None:
        with _spend_of(day=0.0, month=PRO_MONTHLY_COST_BUDGET_USD * 10, plan=PlanType.FREE):
            await rl.enforce_cost_budget(USER_ID, "chat_messages")


@contextmanager
def _turn_charge(spent: float, quota: AsyncMock) -> Generator[MagicMock]:
    """Charge a turn against a mocked quota and spend; yields the seams in the order they ran."""
    ran = MagicMock()
    ran.plan = AsyncMock(return_value=PlanType.FREE)
    ran.quota = quota
    ran.cost = AsyncMock(return_value=spent)
    with (
        patch("app.decorators.rate_limiting.payment_service.get_cached_plan_type", ran.plan),
        patch("app.decorators.rate_limiting.tiered_limiter.check_and_increment", ran.quota),
        patch("app.decorators.rate_limiting.get_cost", ran.cost),
        patch("app.decorators.rate_limiting.capture_limit_hit", ran.hit),
    ):
        yield ran


class TestEnforceTurnLimits:
    """One chat turn: its message quota, then the cost budget, against one read of the plan."""

    async def test_the_plan_is_read_once_for_the_quota_and_the_budget(self) -> None:
        with _turn_charge(0.0, AsyncMock()) as ran:
            await rl.enforce_turn_limits(USER_ID, "chat_messages")

        ran.plan.assert_awaited_once_with(USER_ID)
        ran.quota.assert_awaited_once_with(
            user_id=USER_ID,
            feature_key="chat_messages",
            user_plan=PlanType.FREE,
            origin=LimitHitOrigin.INTERACTIVE,
        )
        assert ran.cost.await_count == 2

    async def test_a_spent_quota_refuses_the_turn_before_its_budget_is_read(self) -> None:
        spent = AsyncMock(side_effect=RateLimitExceededException("chat_messages"))
        with (
            _turn_charge(0.0, spent) as ran,
            pytest.raises(RateLimitExceededException),
        ):
            await rl.enforce_turn_limits(USER_ID, "chat_messages")

        ran.cost.assert_not_awaited()

    async def test_a_spent_budget_refuses_the_turn_its_quota_charged(self) -> None:
        with (
            _turn_charge(FREE_DAILY_COST_BUDGET_USD, AsyncMock()) as ran,
            pytest.raises(CostBudgetExceededException),
        ):
            await rl.enforce_turn_limits(USER_ID, "chat_messages")

        ran.quota.assert_awaited_once()
        ran.plan.assert_awaited_once_with(USER_ID)
        ran.hit.assert_called_once_with(
            UserId(USER_ID),
            "chat_messages",
            PlanType.FREE,
            origin=LimitHitOrigin.INTERACTIVE,
            window="day",
        )


class TestToolPlanLabelling:
    """Both of plan_label's call sites: the stashed response context and the inline card a blocked call streams."""

    @staticmethod
    async def _run(plan: object, writer: MagicMock | None = None) -> None:
        decorated = rl.with_rate_limiting(feature_key="generate_image")(_limited_tool)
        exceeded = (
            RateLimitExceededException(feature="generate_image", plan_required="pro")
            if writer is not None
            else None
        )
        with (
            patch(
                "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=plan),
            ),
            patch(
                "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
                new=AsyncMock(side_effect=exceeded, return_value={}),
            ),
            patch.object(rl, "current_stream_writer", MagicMock(return_value=writer)),
        ):
            await decorated(config={"metadata": {"user_id": USER_ID}})

    async def test_an_allowed_call_records_the_enum_plans_value(self) -> None:
        await self._run(PlanType.PRO)

        assert present(rl.get_current_rate_limit_info())["user_plan"] == PlanType.PRO.value

    async def test_an_allowed_call_stringifies_a_non_enum_plan(self) -> None:
        await self._run("legacy_plan")

        assert present(rl.get_current_rate_limit_info())["user_plan"] == "legacy_plan"

    async def test_the_refusal_card_carries_the_blocked_users_plan(self) -> None:
        writer = MagicMock()

        with pytest.raises(rl.LangChainRateLimitError):
            await self._run(PlanType.PRO, writer=writer)

        assert writer.call_args.args[0]["tool_data"]["data"]["current_plan"] == PlanType.PRO.value

    async def test_the_refusal_card_stringifies_a_non_enum_plan(self) -> None:
        writer = MagicMock()

        with pytest.raises(rl.LangChainRateLimitError):
            await self._run("legacy_plan", writer=writer)

        assert writer.call_args.args[0]["tool_data"]["data"]["current_plan"] == "legacy_plan"


# Exact pins for the extracted helpers: context resolution, the limit-hit
# conversion, and the enforcement happy path.


class TestResolveContext:
    def test_user_context_var_wins_over_the_run_config(self) -> None:
        rl.user_context.set({"user_id": "ctx-user", "initiator": "backend"})
        try:
            ctx = rl._resolve_context({"config": {"metadata": {"user_id": "cfg-user"}}})
        finally:
            rl.user_context.set(None)
        assert ctx == {"user_id": "ctx-user", "initiator": "backend"}

    def test_falls_back_to_the_config_metadata_user(self) -> None:
        rl.user_context.set(None)
        ctx = rl._resolve_context({"config": {"metadata": {"user_id": "cfg-user"}}})
        assert ctx == {"user_id": "cfg-user", "initiator": "frontend"}

    def test_no_context_and_no_config_yields_none(self) -> None:
        rl.user_context.set(None)
        assert rl._resolve_context({}) is None

    def test_config_without_metadata_user_yields_none_user_id(self) -> None:
        rl.user_context.set(None)
        ctx = rl._resolve_context({"config": {"metadata": {}}})
        assert ctx == {"user_id": None, "initiator": "frontend"}


class TestUserContext:
    def test_set_user_context_publishes_the_caller_and_initiator(self) -> None:
        token = rl.user_context.set(None)
        try:
            ctx = rl.set_user_context(USER_ID, initiator="backend")
            assert ctx == {"user_id": USER_ID, "initiator": "backend"}
            assert rl.user_context.get() == {"user_id": USER_ID, "initiator": "backend"}
        finally:
            rl.user_context.reset(token)

    async def test_a_run_with_no_user_id_is_not_metered(self) -> None:
        async def tool(config: dict[str, Any] | None = None) -> dict[str, Any]:
            return {"ran": True}

        decorated = rl.with_rate_limiting(feature_key="generate_image")(tool)
        token = rl.user_context.set(None)
        try:
            with (
                patch(
                    "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
                    new=AsyncMock(return_value=PlanType.FREE),
                ),
                patch(
                    "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
                    new=AsyncMock(return_value={}),
                ) as check,
            ):
                result = await decorated(config={"metadata": {}})
        finally:
            rl.user_context.reset(token)

        check.assert_not_awaited()
        assert result["ran"] is True


class TestEnforceFeatureLimit:
    async def test_happy_path_records_exact_rate_limit_context(self) -> None:
        usage = {"second": SimpleNamespace(used=1, limit=5, reset_time=RESET_AT)}
        with (
            patch(
                "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.PRO),
            ) as get_plan,
            patch(
                "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
                new=AsyncMock(return_value=usage),
            ) as check,
            patch("app.decorators.rate_limiting.log") as log,
        ):
            await rl.enforce_tool_limit(USER_ID, "generate_image")

        get_plan.assert_awaited_once_with(USER_ID)
        check.assert_awaited_once_with(
            user_id=USER_ID, feature_key="generate_image", user_plan=PlanType.PRO, amount=1
        )
        stored = rl.rate_limit_context.get()
        assert stored == {
            "feature_key": "generate_image",
            "usage_info": usage,
            "user_plan": "pro",
        }
        log.debug.assert_called_once_with(
            f"{LogTag.API} Rate limit check passed",
            user_id=USER_ID,
            actual_feature_key="generate_image",
        )

    async def test_a_limiter_failure_is_logged_and_reraised(self) -> None:
        with (
            patch(
                "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.FREE),
            ),
            patch(
                "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
                new=AsyncMock(side_effect=RuntimeError("redis down")),
            ),
            patch("app.decorators.rate_limiting.log") as log,
            pytest.raises(RuntimeError, match="redis down"),
        ):
            await rl.enforce_tool_limit(USER_ID, "generate_image")

        log.error.assert_called_once_with(
            f"{LogTag.API} Rate limiting failed",
            user_id=USER_ID,
            actual_feature_key="generate_image",
            error="redis down",
            error_type="RuntimeError",
        )


class TestLimitHitException:
    async def _hit(
        self, plan: PlanType = PlanType.PRO, detail: Any = None
    ) -> tuple[Any, MagicMock, MagicMock, RateLimitExceededException]:
        exc = RateLimitExceededException(
            feature="generate_image", reset_time=RESET_AT, plan_required="pro"
        )
        if detail is not None:
            exc.detail = detail
        writer = MagicMock()
        with (
            patch.object(rl, "current_stream_writer", return_value=writer),
            patch("app.decorators.rate_limiting.log") as log,
        ):
            result = rl._limit_hit_exception(USER_ID, "generate_image", plan, exc)
        return result, writer, log, exc

    async def test_dict_detail_drives_reset_time_and_card(self) -> None:
        result, writer, _, _ = await self._hit(detail={"reset_time": RESET_AT.isoformat()})
        assert result.reset_time == RESET_AT.isoformat()
        card = writer.call_args.args[0]
        assert card["tool_data"]["data"]["reset_time"] == RESET_AT.isoformat()

    async def test_string_detail_becomes_the_message(self) -> None:
        result, writer, _, _ = await self._hit(detail="too many requests")
        assert result.detail == {"message": "too many requests"}
        card = writer.call_args.args[0]
        assert card["tool_data"]["data"]["plan_required"] == "pro"

    async def test_warning_log_is_exact(self) -> None:
        _, _, log, exc = await self._hit()
        log.warning.assert_called_once_with(
            f"{LogTag.API} Rate limit exceeded",
            user_id=USER_ID,
            actual_feature_key="generate_image",
            error=str(exc),
            error_type="RateLimitExceededException",
        )


def _with_detail(exc: RateLimitExceededException, detail: object) -> RateLimitExceededException:
    """Swap the 429's detail via FastAPI's init, which types it as the open value it is at runtime."""
    HTTPException.__init__(exc, status_code=exc.status_code, detail=detail)
    return exc


class TestLimitHitExceptionDetailFallbacks:
    """The detail dict wins; the exception's own attributes are the fallback, and an unrecognised shape degrades to an empty dict."""

    @staticmethod
    async def _convert(exc: RateLimitExceededException) -> tuple[Any, MagicMock]:
        writer = MagicMock()
        with (
            patch.object(rl, "current_stream_writer", return_value=writer),
            patch("app.decorators.rate_limiting.log"),
        ):
            result = rl._limit_hit_exception(USER_ID, "generate_image", PlanType.PRO, exc)
        return result, writer

    async def test_a_reset_time_missing_from_detail_falls_back_to_the_attribute(self) -> None:
        exc = _with_detail(
            RateLimitExceededException(feature="generate_image", reset_time=RESET_AT),
            {"error": "rate_limit_exceeded"},
        )

        result, writer = await self._convert(exc)

        assert result.reset_time == RESET_AT
        assert writer.call_args.args[0]["tool_data"]["data"]["reset_time"] == RESET_AT.isoformat()

    async def test_a_plan_required_missing_from_detail_falls_back_to_the_attribute(self) -> None:
        exc = _with_detail(
            RateLimitExceededException(feature="generate_image", plan_required="team"),
            {"error": "rate_limit_exceeded"},
        )

        result, writer = await self._convert(exc)

        assert writer.call_args.args[0]["tool_data"]["data"]["plan_required"] == "team"

    async def test_plan_required_comes_from_detail_over_the_attribute(self) -> None:
        exc = _with_detail(
            RateLimitExceededException(feature="generate_image", plan_required="pro"),
            {"plan_required": "team"},
        )

        _, writer = await self._convert(exc)

        assert writer.call_args.args[0]["tool_data"]["data"]["plan_required"] == "team"

    async def test_an_unrecognised_detail_shape_yields_an_empty_detail_dict(self) -> None:
        exc = _with_detail(
            RateLimitExceededException(feature="generate_image", reset_time=RESET_AT), 42
        )

        result, _ = await self._convert(exc)

        assert result.detail == {}
        assert result.reset_time == RESET_AT

    async def test_a_missing_reset_time_attribute_reads_as_none(self) -> None:
        exc = RateLimitExceededException(feature="generate_image")
        object.__delattr__(exc, "reset_time")

        result, _ = await self._convert(exc)

        assert result.reset_time is None

    async def test_a_missing_plan_required_attribute_reads_as_none(self) -> None:
        exc = RateLimitExceededException(feature="generate_image", reset_time=RESET_AT)
        object.__delattr__(exc, "plan_required")

        result, writer = await self._convert(exc)

        assert result.reset_time == RESET_AT.isoformat()
        card = writer.call_args.args[0]
        assert card["tool_data"]["data"]["plan_required"] is None


class TestTieredRateLimitStepTiming:
    async def test_the_limit_check_is_timed_as_the_turns_rate_limit_step(self) -> None:
        decorated = rl.tiered_rate_limit("chat_messages")(_endpoint)
        timings = begin_turn_timings()
        with (
            patch(
                "app.core.request_context.get_authenticated_user",
                return_value=AuthenticatedUser(user_id="u1", email="x@example.com"),
            ),
            patch("app.decorators.rate_limiting.enforce_tiered_limit", new_callable=AsyncMock),
        ):
            await decorated()

        assert list(timings.steps) == [(TurnPhase.INGRESS, TurnStep.RATE_LIMIT)]


async def test_a_decorated_tool_counts_one_use_against_the_runs_own_user() -> None:
    decorated = rl.with_rate_limiting(feature_key="generate_image")(_limited_tool)
    enforced = AsyncMock()
    with patch.object(rl, "enforce_tool_limit", enforced):
        result = await decorated(config={"metadata": {"user_id": USER_ID}})

    assert result == {"ran": True}
    enforced.assert_awaited_once_with(USER_ID, "generate_image")


async def test_a_check_only_use_is_counted_as_nothing() -> None:
    check = AsyncMock(return_value={})
    with (
        patch(
            "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
            new=AsyncMock(return_value=PlanType.FREE),
        ),
        patch("app.decorators.rate_limiting.tiered_limiter.check_and_increment", new=check),
    ):
        await rl.enforce_tool_limit(USER_ID, "connector_runner_seconds", amount=0)

    check.assert_awaited_once_with(
        user_id=USER_ID,
        feature_key="connector_runner_seconds",
        user_plan=PlanType.FREE,
        amount=0,
    )


class TestLimitHitNamesItsCallerAndTool:
    async def test_the_refusal_is_logged_against_the_caller(self) -> None:
        with patch("app.decorators.rate_limiting.log") as log:
            with pytest.raises(rl.LangChainRateLimitError):
                await _call_blocked_tool(RateLimitExceededException(feature="generate_image"))

        assert log.warning.call_args.kwargs["user_id"] == USER_ID

    async def test_a_tool_with_no_feature_key_is_metered_under_its_name(self) -> None:
        decorated = rl.with_rate_limiting()(_limited_tool)
        with (
            patch(
                "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
                new=AsyncMock(return_value=PlanType.PRO),
            ),
            patch(
                "app.decorators.rate_limiting.tiered_limiter.check_and_increment",
                new=AsyncMock(return_value={}),
            ) as check,
        ):
            await decorated(config={"metadata": {"user_id": USER_ID}})

        assert last_await(check).kwargs["feature_key"] == "_limited_tool"

    def test_decorating_a_tool_without_config_names_it(self) -> None:
        async def configless() -> None:
            return None

        with pytest.raises(RuntimeError, match="applied to 'configless'"):
            rl.with_rate_limiting()(configless)
