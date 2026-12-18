"""Replay a scout's calls with no model, each on its own, and read their answers into records.

Each call replays apart from the others, its lookup first when it fans out, so one call that
fails costs the app that call's records only. A call that answered empty at learn is mapped by
its keys each replay until it holds something.
"""

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import uuid4

from langchain_core.tools import BaseTool

from app.constants.scouts import SCOUT_RESULT_BRIEF, SCOUT_SIGNAL_CEILING
from app.models.playbook_models import PlaybookBody, PlaybookStep
from app.models.scout_models import RecipeCall, ScoutWatch, Signal, SignalSource
from app.services.briefing.scouts.args import CallContext, fill_args
from app.services.briefing.scouts.completeness import call_is_complete
from app.services.briefing.scouts.reader import answer_of, auto_source, read_records
from app.services.briefing.scouts.tools import ScoutIntegration
from app.services.workflow.playbook.evaluator import PlaceholderError, PlaybookUser
from app.services.workflow.playbook.runner import replay_calls
from app.services.workflow.playbook.tool_space import ToolSpace
from app.utils.errors import AppError
from shared.py.wide_events import log


@dataclass
class ScoutSourceFailed(AppError):
    """The app did not answer a call: an outage, a rate limit, anything the replay reports.

    A sign-in that dies mid-replay lands here too: the replay keeps the failure's text, not its type.
    """


@dataclass(frozen=True, slots=True)
class _ScoutReplay:
    """A scout's call, as the playbook runner replays it."""

    user_id: str
    integration_id: str
    playbook: PlaybookBody

    @property
    def description(self) -> str:
        return self.playbook.description

    @property
    def steps(self) -> Sequence[PlaybookStep]:
        return self.playbook.steps

    @property
    def log_fields(self) -> dict[str, str]:
        return {"scout_integration_id": self.integration_id}


def read_only_space(tools: dict[str, BaseTool]) -> ToolSpace:
    """Return the only space a scout's calls run in: the integration's read-only tools.

    The space replays as a read-only run, so the HIL gate refuses any tool not classified
    read-only even if one ever got into tools.
    """
    return ToolSpace(tools=tools, read_only=True)


@dataclass(frozen=True, slots=True)
class FrozenWatch:
    """One integration's learned calls, and what their placeholders fill from."""

    integration: ScoutIntegration
    watch: ScoutWatch
    context: CallContext


async def replay_scout_calls(
    user: PlaybookUser,
    user_id: str,
    integration: ScoutIntegration,
    playbook: PlaybookBody,
    tools: dict[str, BaseTool],
) -> Mapping[str, object]:
    """Replay calls in the read-only space and return each step's answer by its id.

    Raises ScoutSourceFailed when a call fails and PlaceholderError when a result changed shape.
    """
    replay = await replay_calls(
        _ScoutReplay(user_id, integration.integration_id, playbook),
        user=user,
        conversation_id=f"scout-{integration.integration_id}-{user_id}-{uuid4().hex[:6]}",
        space=read_only_space(tools),
    )
    if replay.failure is not None and replay.moved_shape:
        raise PlaceholderError(
            message=f"scout replay for {integration.integration_id} no longer fits its results",
            why=replay.failure,
            fix="relearn the scout against the app's current results",
        )
    if replay.failure is not None:
        raise ScoutSourceFailed(
            message=f"scout replay for {integration.integration_id} stopped",
            why=replay.failure,
            fix="the scout keeps its calls and replays them on the next brief",
        )
    return replay.values


def filled_playbook(call: RecipeCall, context: CallContext) -> PlaybookBody:
    """Return a call's steps as a playbook, their $account and moment placeholders filled."""
    steps = [s.model_copy(update={"args": fill_args(s.args, context)}) for s in call.steps]
    return PlaybookBody(description=call.kind, steps=steps, result_brief=SCOUT_RESULT_BRIEF)


def call_answers(call: RecipeCall, values: Mapping[str, object]) -> list[object]:
    """Return a call's answers: one, or one per lookup record when it fans out."""
    answer = values.get(call.step_id)
    if call.fans_out and isinstance(answer, list):
        return [answer_of(element) for element in answer]
    return [answer_of(answer)]


def call_source(call: RecipeCall, answers: Sequence[object]) -> SignalSource | None:
    """Return how to read a call: as learned, else mapped by the keys of its first answer that has any."""
    if call.source is not None:
        return call.source
    return next(
        (s for a in answers if (s := auto_source(a, call.step_id, call.kind)) is not None), None
    )


def read_call(
    integration: ScoutIntegration, call: RecipeCall, values: Mapping[str, object]
) -> list[Signal]:
    """Read a call's answers into records, each marked with the question the call answers."""
    answers = call_answers(call, values)
    source = call_source(call, answers)
    if source is None:
        return []
    signals = [
        signal
        for answer in answers
        for signal in read_records(integration, [source], {call.step_id: answer})
    ]
    return [s.model_copy(update={"question": call.question}) for s in signals]


@dataclass(frozen=True)
class CallRead:
    """One call's records and whether they hold everything it watches; error when it failed."""

    call: RecipeCall
    signals: list[Signal]
    complete: bool
    error: AppError | None = None


async def _read_one(
    user: PlaybookUser,
    user_id: str,
    frozen: FrozenWatch,
    call: RecipeCall,
    tools: dict[str, BaseTool],
) -> CallRead:
    try:
        playbook = filled_playbook(call, frozen.context)
        values = await replay_scout_calls(user, user_id, frozen.integration, playbook, tools)
        signals = read_call(frozen.integration, call, values)
    except (ScoutSourceFailed, PlaceholderError) as exc:
        return CallRead(call, [], complete=False, error=exc)
    return CallRead(call, signals, call_is_complete(call, values, len(signals)))


@dataclass(frozen=True)
class Watched:
    """One replay's records, whether its read holds every item it watches, and each call's read."""

    signals: list[Signal]
    complete: bool
    reads: list[CallRead]


async def watch(
    user: PlaybookUser, user_id: str, frozen: FrozenWatch, tools: dict[str, BaseTool]
) -> Watched:
    """Replay every call on its own and return their records; raise the first failure when every call failed."""
    reads = await asyncio.gather(
        *(_read_one(user, user_id, frozen, call, tools) for call in frozen.watch.calls)
    )
    failed = [r for r in reads if r.error is not None]
    errors = [r.error for r in failed if r.error is not None]
    if errors and len(errors) == len(reads):
        raise errors[0]
    for read in failed:
        log.warning(
            "briefing.scout_call_failed",
            integration_id=frozen.integration.integration_id,
            step_id=read.call.step_id,
            reason=str(read.error),
        )
    signals = [s for r in reads for s in r.signals][:SCOUT_SIGNAL_CEILING]
    complete = not failed and all(r.complete for r in reads)
    return Watched(signals, complete and len(signals) < SCOUT_SIGNAL_CEILING, list(reads))
