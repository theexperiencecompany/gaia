"""The budget wall in front of an agent's model steps, and its step count.

awrap_model_call short-circuits with a stop message when the daily budget, the pro monthly
allowance or the per-request token ceiling is exhausted — self-sufficient on every path
(chat, workflows, bots, voice, subagents) since get_budget_stop_reason derives plan_type
from the cached tier if a path never stamped it. Emits recursion_high_water_mark at ≥80% of
the recursion limit. What a step cost is recorded by the chat client itself
(app.agents.llm.recorded), into the windows this wall reads.

Runs as a LangChain AgentMiddleware via create_agent(middleware=...).
"""

from collections.abc import Awaitable, Callable
from datetime import datetime
import time
from typing import Any, TypeVar, override

from langchain.agents.middleware.types import (
    AgentMiddleware,
    AgentState,
    ModelRequest,
    ModelResponse,
)
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.runtime import Runtime

from app.agents.llm.lane import ModelLane
from app.config.rate_limits import PRIMARY_METERED_FEATURE, get_daily_cost_budget_usd
from app.constants import fixed_messages
from app.constants.llm import (
    AGENT_RECURSION_LIMIT,
    FALLBACK_MODEL_METADATA_KEY,
    FELL_BACK_METADATA_KEY,
    LANE_FIELD_ID,
    NO_PROGRESS_WRAPUP_NOTICE,
    OPENING_STEP_METADATA_KEY,
    RECURSION_HWM_FRACTION,
    STOP_ANSWER_METADATA_KEY,
    UNKNOWN_MODEL_NAME,
)
from app.constants.llm_ledger import UNBILLED_JOBS
from app.constants.log_tags import LogTag
from app.decorators.rate_limiting import build_rate_limit_card
from app.models.agent_models import (
    AgentConfigurable,
    agent_configurable,
    current_run_config,
    current_stream_writer,
)
from app.models.payment_models import PlanType
from app.models.rate_limit_card_models import RateLimitCardData
from app.services.cost_budget import (
    BUDGET_WRAPUP_NOTICE,
    BudgetCheck,
    BudgetWall,
    format_reset_date,
    get_budget_stop_reason,
    is_budget_wrapup_threshold,
    is_monthly_heads_up_due,
)
from app.services.latency_metrics import observe_llm_call
from app.services.limit_hits import capture_limit_hit, current_limit_origin
from app.services.usage_heads_up import notify_monthly_heads_up_once
from app.utils.background_tasks import spawn_background_task
from shared.py.analytics import UserId
from shared.py.wide_events import log

_Stamp = TypeVar("_Stamp", int, float)


#: The flags on a reply code wrote: a budget or browser stop, and the step a run opens with.
_WRITTEN_BY_CODE = (STOP_ANSWER_METADATA_KEY, OPENING_STEP_METADATA_KEY)


def _latest_ai_message(messages: list[AnyMessage]) -> AIMessage | None:
    for msg in reversed(messages or []):
        if isinstance(msg, AIMessage):
            return msg
    return None


def _serving_model(ai_msg: AIMessage, lane: ModelLane | None) -> str:
    """Return the model that served this reply: the fallback's when one answered, else the lane's."""
    fallback_model = ai_msg.response_metadata.get(FALLBACK_MODEL_METADATA_KEY)
    if ai_msg.response_metadata.get(FELL_BACK_METADATA_KEY) and fallback_model:
        return str(fallback_model)
    return (lane.model if lane else None) or UNKNOWN_MODEL_NAME


class LLMAccountingMiddleware(AgentMiddleware[AgentState[Any], Any]):
    """Hold an agent's model steps to the user's budget, and count them.

    awrap_model_call is the budget wall, short-circuiting the call when
    budget/token ceilings are exhausted (see get_budget_stop_reason) and
    injecting a wrap-up notice near the limit; after_model counts the step and
    fires recursion_high_water_mark once per thread past RECURSION_HWM_FRACTION.
    """

    def __init__(
        self,
        agent_name: str,
        recursion_limit: int = AGENT_RECURSION_LIMIT,
    ) -> None:
        super().__init__()
        self.agent_name = agent_name
        self.recursion_limit = recursion_limit
        # Thread-local, keyed by thread_id. In-memory not Redis: a single run
        # is bounded to ONE worker, and Redis round-trips would add overhead
        # to every model step without improving correctness.
        self._step_counts: dict[str, int] = {}
        self._hwm_emitted: set[str] = set()
        self._budget_wrapup_emitted: set[str] = set()
        # Stacks, not scalars: two model calls can overlap on one thread (a
        # sync hook writing while an async run is in flight), and a scalar
        # lets the later stamp clobber the earlier one. LIFO matches nesting.
        self._start_ts: dict[str, list[float]] = {}
        # Wall time of each step's model call, retries and fallback included,
        # measured in ``awrap_model_call`` (``_start_ts`` spans before/after_model,
        # carrying other middleware too). Popped by the step's ``aafter_model``.
        self._invoke_ms: dict[str, list[int]] = {}

    # --- helpers ---------------------------------------------------------

    def _thread_id(self, config: RunnableConfig) -> str:
        configurable: AgentConfigurable = agent_configurable(config)
        return str(configurable.get("thread_id") or configurable.get("stream_id") or "unknown")

    def _next_step(self, thread_id: str) -> int:
        n = self._step_counts.get(thread_id, 0) + 1
        self._step_counts[thread_id] = n
        return n

    @staticmethod
    def _pop_stamp(stamps: dict[str, list[_Stamp]], thread_id: str) -> _Stamp | None:
        """Pop this thread's newest stamp, dropping the key once the stack empties.

        These dicts live on a process-lifetime middleware instance keyed by
        thread, so a pop that leaves an empty list would grow one dead key per
        conversation forever.
        """
        stack = stamps.get(thread_id)
        if not stack:
            return None
        value = stack.pop()
        if not stack:
            del stamps[thread_id]
        return value

    def _emit_budget_stop_card(
        self,
        wall: BudgetWall,
        stop_reason: str,
        plan_type: PlanType,
        reset_at: datetime | None,
    ) -> None:
        """Stream a rate_limit_data frame naming the wall that bound, so every surface tells the real cause."""
        # The task-size ceiling is per run: nothing resets, the next request starts fresh.
        current_stream_writer()(
            build_rate_limit_card(
                RateLimitCardData(
                    feature=wall.value,
                    plan_required="pro" if plan_type == PlanType.FREE else None,
                    reset_time=reset_at.isoformat() if reset_at is not None else None,
                    current_plan=plan_type.value,
                    message=stop_reason,
                )
            )
        )

    # --- hooks -----------------------------------------------------------

    @override
    async def abefore_model(
        self,
        state: AgentState[object],
        runtime: Runtime[None],
    ) -> dict[str, object] | None:
        """Pre-call hook: stamp the model-call start time for latency deltas.

        Budget GATING does not live here — a before_model return can only
        merge state; the custom graph loop (create_agent.acall_model) never
        routes on jump_to, so it would not stop the call. Enforcement is
        in awrap_model_call, which can short-circuit the invocation.
        """
        del state, runtime  # state not consulted in this pre-call hook yet
        config = current_run_config()
        thread_id = self._thread_id(config)
        self._start_ts.setdefault(thread_id, []).append(time.monotonic())
        return None

    @override
    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        """Run the call behind the user's budget wall.

        A winding-down call goes out with no tools, so its reply is the run's last.
        """
        winding_notice: str | None = None
        walled = await self._budget_wall(request)
        if isinstance(walled, ModelResponse):
            return walled
        request = walled
        run_configurable: AgentConfigurable = agent_configurable(current_run_config())
        if run_configurable.get("winding_down"):
            log.info("stalled_run_final_call", agent_name=self.agent_name)
            winding_notice = NO_PROGRESS_WRAPUP_NOTICE
        if winding_notice is not None:
            # ModelRequest stores tools=None as [], so mutating the empty list is equivalent.
            request = request.override(  # pragma: no mutate
                tools=[],
                messages=[*request.messages, HumanMessage(content=winding_notice)],
            )
        # The one seam that sees the provider call start and finish, across
        # the retry/fallback chain — stashed for the step's ``aafter_model``.
        thread_id = self._thread_id(current_run_config())
        invoke_start = time.monotonic()
        try:
            response = await handler(request)
        except BaseException:
            # The graph aborts on a raised call, so the ``aafter_model`` that
            # would consume this call's stamps never runs. Drop them here or
            # the next call on this thread reports the failed one's timing.
            self._pop_stamp(self._start_ts, thread_id)
            raise
        self._invoke_ms.setdefault(thread_id, []).append(
            round((time.monotonic() - invoke_start) * 1000)
        )
        return response

    async def _budget_wall(self, request: ModelRequest) -> ModelRequest | ModelResponse:
        """Stop the run BEFORE the model is invoked when a limit binds; else the request to send.

        Checks daily USD cost budget then per-request token ceiling; on a
        hit, returns the stop text as the final AIMessage. Fail-open on
        infra errors. Below the wall, injects a wrap-up notice near the limit.
        """
        config = current_run_config()
        configurable: AgentConfigurable = agent_configurable(config)
        user_id = configurable.get("user_id")
        root_request_id = configurable.get("root_request_id")
        # plan_type is passed through when the path stamped it (the hot chat path,
        # avoiding a Redis lookup); when it's absent or malformed we pass None and
        # get_budget_stop_reason derives the tier from the cached plan itself.
        plan_raw = configurable.get("plan_type")
        plan_type: PlanType | None
        try:
            plan_type = PlanType(plan_raw) if plan_raw else None
        except ValueError:
            plan_type = None

        try:
            check = await get_budget_stop_reason(
                str(user_id) if user_id else None,
                plan_type,
                str(root_request_id) if root_request_id else None,
                spends_allowance=configurable.get("job") not in UNBILLED_JOBS,
            )
        except Exception as e:
            log.warning(
                f"{LogTag.AGENT} Budget check failed (failing open)",
                error=str(e),
                error_type=type(e).__name__,
            )
            check = BudgetCheck(None, None, None)

        wall = check.wall
        if wall is not None:
            stop_reason = _stop_answer(wall, check)
            log.warning(
                "budget_stop",
                event_name="budget_stop",
                agent_name=self.agent_name,
                user_id=user_id,
                plan_type=plan_raw,
                root_request_id=root_request_id,
                budget_wall=wall.value,
            )
            # check.plan_type is always resolved alongside the wall (see
            # get_budget_stop_reason: every return that sets a wall also sets
            # plan_type), so the card always has a real plan to render.
            if check.plan_type is not None:
                self._emit_budget_stop_card(wall, stop_reason, check.plan_type, check.reset_at)
            if user_id:
                capture_limit_hit(
                    UserId(str(user_id)),
                    PRIMARY_METERED_FEATURE,
                    check.plan_type,
                    origin=current_limit_origin(),
                    window=wall.limit_window,
                )
            return ModelResponse(
                result=[
                    AIMessage(
                        content=stop_reason,
                        response_metadata={STOP_ANSWER_METADATA_KEY: True},
                    )
                ]
            )

        if (
            user_id
            and check.month_spent_usd is not None
            and check.plan_type is not None
            and is_monthly_heads_up_due(check.month_spent_usd, check.plan_type)
        ):
            spawn_background_task(notify_monthly_heads_up_once(str(user_id)))

        thread_id = self._thread_id(config)
        if (
            check.spent_usd is not None
            and check.plan_type is not None
            and thread_id not in self._budget_wrapup_emitted
            and is_budget_wrapup_threshold(check.spent_usd, check.plan_type)
        ):
            self._budget_wrapup_emitted.add(thread_id)
            log.warning(
                "budget_wrapup_notice",
                event_name="budget_wrapup_notice",
                agent_name=self.agent_name,
                user_id=user_id,
                thread_id=thread_id,
                spent=check.spent_usd,
                budget=get_daily_cost_budget_usd(check.plan_type),
            )
            request = request.override(
                messages=[*request.messages, HumanMessage(content=BUDGET_WRAPUP_NOTICE)]
            )
        return request

    @override
    async def aafter_model(
        self,
        state: AgentState[object],
        runtime: Runtime[None],
    ) -> dict[str, object] | None:
        """Count the step the model just answered and report how long it took."""
        del runtime  # unused — config is fetched from the graph context var
        messages = (
            state.get("messages") if isinstance(state, dict) else getattr(state, "messages", [])
        )
        ai_msg = _latest_ai_message(messages or [])
        if ai_msg is None:
            return None

        config = current_run_config()
        configurable: AgentConfigurable = agent_configurable(config)
        thread_id = self._thread_id(config)
        if any(ai_msg.response_metadata.get(key) for key in _WRITTEN_BY_CODE):
            # Code answered instead of a model: no step to count.
            self._pop_stamp(self._start_ts, thread_id)
            return None
        invoke_ms = self._pop_stamp(self._invoke_ms, thread_id)
        step_index = self._next_step(thread_id)
        if invoke_ms is not None:
            lane = ModelLane.from_configurable(configurable.get(LANE_FIELD_ID))
            observe_llm_call(
                invoke_ms / 1000.0, model=_serving_model(ai_msg, lane), agent=self.agent_name
            )
        start = self._pop_stamp(self._start_ts, thread_id)
        log.set_ns(
            "model",
            step_index=step_index,
            handoff_latency_ms=(
                round((time.monotonic() - start) * 1000, 2) if start is not None else 0.0
            ),
        )
        # Recursion high-water-mark — emitted once per thread when the run
        # crosses the configured fraction of its recursion limit.
        hwm_cap = max(1, int(self.recursion_limit * RECURSION_HWM_FRACTION))
        if step_index >= hwm_cap and thread_id not in self._hwm_emitted:
            self._hwm_emitted.add(thread_id)
            log.warning(
                "recursion_high_water_mark",
                event_name="recursion_high_water_mark",
                agent_name=self.agent_name,
                thread_id=thread_id,
                user_id=configurable.get("user_id"),
                step_index=step_index,
                recursion_limit=self.recursion_limit,
                hwm_cap=hwm_cap,
            )

        return None

    # Synchronous fallbacks (LangChain middleware dispatch to the sync path
    # when the graph is compiled without an async runtime).
    @override
    def before_model(
        self, state: AgentState[object], runtime: Runtime[None]
    ) -> dict[str, object] | None:
        del state, runtime
        thread_id = self._thread_id(current_run_config())
        self._start_ts.setdefault(thread_id, []).append(time.monotonic())
        return None

    @override
    def after_model(
        self, state: AgentState[object], runtime: Runtime[None]
    ) -> dict[str, object] | None:
        del state, runtime
        # Pop the before_model stamp so a mixed sync/async thread never leaks it.
        thread_id = self._thread_id(current_run_config())
        self._pop_stamp(self._start_ts, thread_id)
        step_index = self._next_step(thread_id)
        hwm_cap = max(1, int(self.recursion_limit * RECURSION_HWM_FRACTION))
        if step_index >= hwm_cap and thread_id not in self._hwm_emitted:
            self._hwm_emitted.add(thread_id)
            log.warning(
                "recursion_high_water_mark (sync path)",
                event_name="recursion_high_water_mark",
                agent_name=self.agent_name,
                thread_id=thread_id,
                step_index=step_index,
                recursion_limit=self.recursion_limit,
                hwm_cap=hwm_cap,
            )
        return None


def _stop_answer(wall: BudgetWall, check: BudgetCheck) -> str:
    """Say why the reply stopped, in the fixed line for the limit that bound."""
    if wall is BudgetWall.TASK_SIZE:
        return fixed_messages.REPLY_STOPPED_REQUEST
    line = (
        fixed_messages.REPLY_STOPPED_MONTH.format(resets=format_reset_date(check.reset_at))
        if wall is BudgetWall.MONTHLY_USAGE and check.reset_at is not None
        else fixed_messages.REPLY_STOPPED_DAY
    )
    return line + (fixed_messages.PRO_LIFTS_IT if check.plan_type == PlanType.FREE else "")
