"""A scout's learn run: a cheap read-only agent finds what needs the user, then its calls freeze.

The run is bounded by steps and wall clock, books its real spend into the day's
scout tally, and runs read-only: the HIL gate refuses any tool not classified read-only, and
any call that needs the user's approval, since nobody watches the run to give it. Its
report names the calls that answered, where their results hold items, and the criteria
replayed items are judged by; the calls are checked by the playbook validator against
the run's own record, then replayed once with no model so a freeze is known to work.
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import uuid4

from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool

from app.agents.llm.client import init_llm
from app.agents.llm.lane import one_shot_lane
from app.agents.middleware.factory import AccountingOptions
from app.agents.prompts.scout_prompts import SCOUT_LEARN_PROMPT
from app.constants.llm import ModelUse
from app.constants.scouts import (
    SCOUT_AGENT_NAME,
    SCOUT_CRITERION_MAX_CHARS,
    SCOUT_LEARN_RECURSION_LIMIT,
    SCOUT_LEARN_TIMEOUT,
    SCOUT_RESULT_BRIEF,
    SCOUT_SIGNAL_CEILING,
)
from app.models.agent_config import AgentConfigurable
from app.models.playbook_models import PlaybookBody, ask_slots
from app.models.scout_models import ScoutRecipeDocument, ScoutReport, ScoutWatch, Signal
from app.services.briefing.scouts.extract import is_the_user, page_url
from app.services.briefing.scouts.freeze import (
    LearnCall,
    freeze_sources,
    learn_calls,
    recorded_steps,
)
from app.services.briefing.scouts.sample import sampled_tools
from app.services.briefing.scouts.shared import is_shared
from app.services.briefing.scouts.spend import ScoutSpend
from app.services.briefing.scouts.tools import ScoutIntegration, ScoutTools, bound_tools
from app.services.briefing.scouts.watch import FrozenWatch, read_only_space, watch
from app.services.workflow.playbook.evaluator import PlaybookUser
from app.services.workflow.playbook.parser import typed_args, validate_playbook
from app.services.workflow.playbook.tool_graph import run_tool_graph
from app.utils.errors import AppError
from app.utils.markdown_utils import model_from_reply
from app.utils.timezone import Timezone
from shared.py.wide_events import log


@dataclass(frozen=True, slots=True)
class Learned:
    """What a learn run found today, and the recipe it froze (None when nothing would freeze)."""

    #: A frozen recipe's replayed rows, the shape every later replay reads; else what the model reported.
    signals: list[Signal]
    #: Shared (no user_id) when its calls carry nothing of the learner's own data.
    recipe: ScoutRecipeDocument | None
    freeze_problem: str | None = None


async def _run_agent(
    user_id: str,
    integration: ScoutIntegration,
    tools: dict[str, BaseTool],
    prompt: str,
    spend: ScoutSpend,
) -> tuple[str, list[LearnCall]]:
    """Run the read-only agent; return its final text and the calls it made.

    It runs on the provider-switchable model under the helper lane's keys, as every agent
    graph does, so a failing provider falls back to the lane's next one.
    """
    lane = one_shot_lane(ModelUse.HELPER)
    configurable: AgentConfigurable = {
        "stream_id": f"scout_{uuid4().hex}",
        "user_id": user_id,
        "conversation_id": f"scout-{integration.integration_id}-{user_id}-{uuid4().hex[:6]}",
        "execution_mode": "background",
        "lane": lane.to_configurable(),
        "read_only": True,
        **lane.binding_keys(),
    }
    async with asyncio.timeout(SCOUT_LEARN_TIMEOUT.total_seconds()):
        messages = await run_tool_graph(
            init_llm(),
            tools,
            [HumanMessage(content=prompt)],
            agent_name=SCOUT_AGENT_NAME,
            configurable=configurable,
            accounting=AccountingOptions(recursion_limit=SCOUT_LEARN_RECURSION_LIMIT, ledger=spend),
        )
    return messages[-1].text, learn_calls(messages)


def _parse_report(text: str, integration: ScoutIntegration) -> ScoutReport:
    parsed = model_from_reply(text, ScoutReport)
    if isinstance(parsed, ScoutReport):
        return parsed
    raise AppError(
        message=f"the {integration.integration_id} scout wrote no valid report",
        why=f"its final message ({len(text)} chars) held no ScoutReport: {'; '.join(parsed)}",
        fix="the scout learns again after its backoff",
    )


def _body(report: ScoutReport) -> PlaybookBody | None:
    if not report.steps:
        return None
    return PlaybookBody(
        description=report.watching,
        steps=[step.to_step() for step in report.steps],
        result_brief=SCOUT_RESULT_BRIEF,
    )


@dataclass(frozen=True, slots=True)
class _Freeze:
    """A learn run's report and the record its calls are checked against."""

    report: ScoutReport
    body: PlaybookBody
    tools: dict[str, BaseTool]
    calls: list[LearnCall]


def _report_problem(freeze: _Freeze) -> str | None:
    """Return why the report itself cannot freeze, before its calls are validated."""
    if ask_slots(freeze.body.steps):
        return "a scout replays with no model, so its calls cannot carry an $ask slot"
    step_ids = {step.id for step in freeze.body.steps}
    unread = [s.step_id for s in freeze.report.sources if s.step_id not in step_ids]
    if unread:
        return f"sources read steps that were not frozen: {', '.join(unread)}"
    return None


def _typed(freeze: _Freeze) -> _Freeze:
    """Read every call's and step's text args the way their tool reads them."""

    def typed(tool_name: str, args: Mapping[str, object]) -> dict[str, object]:
        tool = freeze.tools.get(tool_name)
        return typed_args(args, tool) if tool is not None else dict(args)

    steps = [s.model_copy(update={"args": typed(s.tool, s.args)}) for s in freeze.body.steps]
    calls = [replace(c, args=typed(c.tool_name, c.args)) for c in freeze.calls]
    return replace(freeze, body=freeze.body.model_copy(update={"steps": steps}), calls=calls)


async def _frozen_replay(
    user: PlaybookUser, user_id: str, integration: ScoutIntegration, freeze: _Freeze
) -> list[Signal] | str:
    """Replay the report's calls with no model and return its signals, or why they cannot freeze."""
    problem = _report_problem(freeze)
    if problem is not None:
        return problem
    space = read_only_space(freeze.tools)
    # The steps are checked against the scout's tools first: a step naming a tool the
    # scout was never given has no recorded call to match either.
    validation = await validate_playbook(freeze.body, space=space)
    if validation.valid:
        sources = freeze_sources(freeze.body.steps, freeze.calls)
        if isinstance(sources, str):
            return sources
        validation = await validate_playbook(freeze.body, sources, space=space, empty_is_data=True)
    if not validation.valid:
        return "; ".join(f"{issue.where}: {issue.problem}" for issue in validation.issues)
    try:
        return await watch(
            user,
            user_id,
            FrozenWatch(integration, freeze.body, freeze.report.sources),
            freeze.tools,
        )
    except AppError as exc:
        return f"the frozen calls did not replay: {exc}"


def _not_frozen(integration: ScoutIntegration, signals: list[Signal], problem: str) -> Learned:
    """Report what the model found when its calls would not freeze, and why not."""
    log.warning(
        "briefing.scout_not_frozen", integration_id=integration.integration_id, problem=problem
    )
    return Learned(signals=signals, recipe=None, freeze_problem=problem)


async def learn_scout(
    user: PlaybookUser,
    user_id: str,
    integration: ScoutIntegration,
    tools: ScoutTools,
    spend: ScoutSpend,
) -> Learned:
    """Run the learn agent for one integration on the day's scout spend; raise when it could not report."""
    bound = await bound_tools(tools)
    now = datetime.now(UTC)
    prompt = SCOUT_LEARN_PROMPT.format(
        app=integration.name,
        today=Timezone.parse_strict(user.timezone).localize(now).date().isoformat(),
        timezone=user.timezone,
        criterion_chars=SCOUT_CRITERION_MAX_CHARS,
    )
    text, calls = await _run_agent(user_id, integration, sampled_tools(bound), prompt, spend)
    report = _parse_report(text, integration)
    signals = [
        Signal(
            integration_id=integration.integration_id,
            app=integration.name,
            people_you=[p for p in s.people if is_the_user(p, integration.handles)],
            url=page_url(s.url),
            **s.model_dump(exclude={"url"}),
        )
        for s in report.signals[:SCOUT_SIGNAL_CEILING]
    ]
    if report.nothing_to_watch:
        nothing = ScoutRecipeDocument(
            integration_id=integration.integration_id,
            tool_fingerprint=tools.fingerprint,
            learned_at=now,
        )
        return Learned(signals=[], recipe=nothing)
    reported = _body(report)
    if reported is None:
        return _not_frozen(integration, signals, "the report froze no calls")
    body = reported.model_copy(update={"steps": recorded_steps(reported.steps, calls)})
    if report.criteria is None:
        problem = "the report froze calls but gave no criteria to judge their items by"
        return _not_frozen(integration, signals, problem)
    freeze = _typed(_Freeze(report, body, bound, calls))
    replayed = await _frozen_replay(user, user_id, integration, freeze)
    if isinstance(replayed, str):
        return _not_frozen(integration, signals, replayed)
    shared = is_shared(reported.steps, freeze.calls, user) and is_shared(
        freeze.body.steps, freeze.calls, user
    )
    recipe = ScoutRecipeDocument(
        integration_id=integration.integration_id,
        tool_fingerprint=tools.fingerprint,
        user_id=None if shared else user_id,
        watch=ScoutWatch(playbook=freeze.body, sources=report.sources, criteria=report.criteria),
        learned_at=now,
    )
    return Learned(signals=replayed, recipe=recipe)
