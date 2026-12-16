"""Replay a scout's frozen calls with no model, and read their results into signals."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import uuid4

from langchain_core.tools import BaseTool

from app.models.playbook_models import PlaybookBody, PlaybookStep
from app.models.scout_models import Signal, SignalSource
from app.services.briefing.scouts.completeness import read_is_complete
from app.services.briefing.scouts.extract import extract_signals
from app.services.briefing.scouts.tools import ScoutIntegration
from app.services.workflow.playbook.evaluator import PlaceholderError, PlaybookUser
from app.services.workflow.playbook.runner import replay_calls
from app.services.workflow.playbook.tool_space import ToolSpace
from app.utils.errors import AppError


@dataclass
class ScoutSourceFailed(AppError):
    """The app did not answer a frozen call: an outage, a rate limit, anything the replay reports.

    A sign-in that dies mid-replay lands here too: the replay keeps the failure's text, not its type.
    """


@dataclass(frozen=True, slots=True)
class _ScoutReplay:
    """A scout's frozen calls, as the playbook runner replays them."""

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
    """One integration's frozen calls and where their results hold items."""

    integration: ScoutIntegration
    playbook: PlaybookBody
    sources: Sequence[SignalSource]


async def replay_scout_calls(
    user: PlaybookUser,
    user_id: str,
    integration: ScoutIntegration,
    playbook: PlaybookBody,
    tools: dict[str, BaseTool],
) -> Mapping[str, object]:
    """Replay a scout's calls in its read-only space and return each step's result by its id.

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


@dataclass(frozen=True)
class Watched:
    """One replay's signals, and whether its read holds every item its sources watch."""

    signals: list[Signal]
    complete: bool


async def watch(
    user: PlaybookUser, user_id: str, frozen: FrozenWatch, tools: dict[str, BaseTool]
) -> Watched:
    """Replay the frozen calls and return the signals their results hold; raises as replay_scout_calls."""
    integration = frozen.integration
    values = await replay_scout_calls(user, user_id, integration, frozen.playbook, tools)
    signals = extract_signals(integration, frozen.sources, values)
    return Watched(signals, read_is_complete(frozen.playbook, frozen.sources, values, len(signals)))
