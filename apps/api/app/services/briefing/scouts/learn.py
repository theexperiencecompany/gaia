"""Learn which of an app's read-only calls answer the brief's five questions for this user: one model call.

The model sees every read-only tool as a card (name, description, arguments), the user's account
on the app and their own wishes for it, and picks calls per question, a lookup first when a call
needs an id the user owns. Code then rejects a call that reads the user's own output, test-runs
every call once and keeps the ones that answer; the records they read are today's. A learn that
picks nothing is a utility verdict: the app holds nothing of the user's own.
"""

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
import json
import re

from langchain_core.tools import BaseTool
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.agents.llm.client import StructuredCallOptions, ainvoke_structured, metered_config
from app.agents.llm.lane import one_shot_lane
from app.agents.prompts.scout_prompts import (
    SCOUT_LEARN_PROMPT,
    SCOUT_LISTING,
    SCOUT_NO_ACCOUNT,
    SCOUT_NO_ACCOUNT_KEYS,
    SCOUT_PREFERENCES,
)
from app.agents.tools.execute.schema_notation import render_args_budgeted
from app.agents.tools.execute.tool_info import args_schema_of
from app.constants.llm import ModelUse, ReasoningLevel
from app.constants.scouts import (
    SCOUT_ARG_CARD_CHARS,
    SCOUT_LEARN_LABEL,
    SCOUT_LEARN_VOTES,
    SCOUT_LISTING_CHARS,
    SCOUT_MAX_FAN_OUT,
    SCOUT_MAX_LEARN_CALLS,
    SCOUT_MAX_LEARN_LOOKUPS,
    SCOUT_TOOL_CARD_CHARS,
)
from app.models.playbook_models import ForEachStep, ToolStep
from app.models.scout_models import (
    LearnQuestion,
    RecipeCall,
    ScoutRecipeDocument,
    ScoutWatch,
    Signal,
)
from app.services.briefing.scouts.args import CallContext, account_values, each_as_item
from app.services.briefing.scouts.reader import answer_of, list_path
from app.services.briefing.scouts.shared import LearnCall, is_shared
from app.services.briefing.scouts.tools import ScoutIntegration, ScoutTools, bound_tools
from app.services.briefing.scouts.watch import (
    call_answers,
    call_source,
    filled_playbook,
    read_call,
    replay_scout_calls,
)
from app.services.workflow.playbook.evaluator import PlaceholderError, PlaybookUser
from app.services.workflow.playbook.parser import required_args
from app.utils.errors import AppError
from shared.py.wide_events import log

#: A command-style server's one read tool takes this, and only this.
_COMMAND_ARG = "command"
#: What a command-style server lists its commands with, and why the listing is called.
_LIST_COMMAND = "tools"
_LISTING_REASON = "list what GAIA can read for the user's daily brief"
#: A step id the learn writes: short, lowercase, so a step id never carries a name or an id.
_STEP_ID = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
#: Arguments that pick who wrote an item, and query text that does the same.
_AUTHOR_ARGS = frozenset(
    {"from", "author", "author_id", "creator", "creator_id", "sender", "created_by", "posted_by"}
)
_AUTHOR_QUERY = re.compile(r"(?<![-\w])(?:from|author|creator|sender|by):\s*(?:@me\b|\$account\.)")
_ME_VALUES = frozenset({"me", "@me", "self", "current_user", "currentuser()"})
_UNKNOWN_MODEL = "unknown"
#: $each.<field> in a fanned-out call's args.
_EACH_FIELD = re.compile(r"\$each\.([A-Za-z0-9_.-]+)")
#: Keys an unreadable answer's shape names in a dropped call's reason.
_SHAPE_KEYS = 8


class LearnLookup(BaseModel):
    """A call that lists what the user owns (inboxes, repos, servers), run before the calls fanning out over it."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="Short lowercase name later calls give as 'each'")
    tool: str
    args: dict[str, JsonValue]


class LearnedCall(BaseModel):
    """One call picked for one question."""

    model_config = ConfigDict(extra="forbid")

    question: LearnQuestion
    name: str = Field(description="Short lowercase name, e.g. assigned_issues")
    tool: str
    args: dict[str, JsonValue]
    each: str | None = Field(description="The lookup this call runs once per record of, or null")
    kind: str = Field(description="What each record is to the user, in a few words")


class LearnAnswer(BaseModel):
    """The learn's answer: utility, or the lookups and calls that answer the questions."""

    model_config = ConfigDict(extra="forbid")

    utility: bool = Field(description="True when no tool reads the user's own account")
    lookups: list[LearnLookup]
    calls: list[LearnedCall]


@dataclass(frozen=True, slots=True)
class Learned:
    """What a learn found today, and the recipe it keeps; recipe None when no call answered.

    A recipe with no watch is a utility verdict, kept for this user only.
    """

    signals: list[Signal]
    recipe: ScoutRecipeDocument | None
    problem: str | None = None
    dropped: dict[str, str] = field(default_factory=dict)


def tool_card(tool: BaseTool) -> str:
    """Return a tool as the learn shows it: name, description, then one line per argument."""
    description = " ".join((tool.description or "").split())[:SCOUT_TOOL_CARD_CHARS]
    args = render_args_budgeted(args_schema_of(tool), SCOUT_ARG_CARD_CHARS * 8)
    return f"- {tool.name}: {description}\n" + "\n".join(
        f"    {line}" for line in args.splitlines()
    )


def command_tool(tools: Mapping[str, BaseTool]) -> str | None:
    """Return a command-style server's one read tool (PostHog's exec-read); None for any other app."""
    commands = [name for name, tool in tools.items() if _COMMAND_ARG in required_args(tool)]
    return commands[0] if len(tools) == 1 and commands else None


def _listing_args(tool: BaseTool) -> dict[str, object]:
    """Return the listing call's args: its command, and each other required note saying why."""
    notes = required_args(tool) - {_COMMAND_ARG}
    return {_COMMAND_ARG: _LIST_COMMAND, **dict.fromkeys(sorted(notes), _LISTING_REASON)}


def reads_own_output(call: LearnedCall) -> bool:
    """Whether a call filters to items the user wrote: their own posts are never news to them.

    A call about what is broken may filter to the user's own work (failing checks on their PRs).
    """
    if call.question is LearnQuestion.BROKEN:
        return False
    for key, value in call.args.items():
        text = value if isinstance(value, str) else ""
        if key in _AUTHOR_ARGS and (text.startswith("$account.") or text.casefold() in _ME_VALUES):
            return True
        if _AUTHOR_QUERY.search(text):
            return True
    return False


def _account_block(account: Mapping[str, str]) -> tuple[str, str]:
    values = account_values(account)
    if not values:
        return SCOUT_NO_ACCOUNT, SCOUT_NO_ACCOUNT_KEYS
    lines = "\n".join(f"- $account.{key}: {value}" for key, value in sorted(values.items()))
    keys = ", ".join(f"$account.{key}" for key in sorted(values))
    return lines, keys


def learn_prompt(
    integration: ScoutIntegration,
    tools: Mapping[str, BaseTool],
    listing: str | None,
    preferences: Sequence[str],
) -> str:
    """Return the learn's prompt: the tool cards, the account, the user's wishes and the rules."""
    account, keys = _account_block(integration.account)
    command = command_tool(tools)
    return SCOUT_LEARN_PROMPT.format(
        app=integration.name,
        tools="\n".join(tool_card(tools[name]) for name in sorted(tools)),
        listing=SCOUT_LISTING.format(tool=command, listing=listing)
        if command is not None and listing
        else "",
        account=account,
        account_keys=keys,
        preferences=SCOUT_PREFERENCES.format(preferences="\n".join(f"- {p}" for p in preferences))
        if preferences
        else "",
        max_calls=SCOUT_MAX_LEARN_CALLS,
        max_lookups=SCOUT_MAX_LEARN_LOOKUPS,
        fan_out=SCOUT_MAX_FAN_OUT,
        model=one_shot_lane(ModelUse.HELPER).model or _UNKNOWN_MODEL,
    )


@dataclass(frozen=True, slots=True)
class _Run:
    """What every test run of one learn shares."""

    user: PlaybookUser
    user_id: str
    integration: ScoutIntegration
    tools: dict[str, BaseTool]
    context: CallContext


async def _run_steps(run: _Run, steps: list[ToolStep | ForEachStep]) -> Mapping[str, object]:
    playbook = filled_playbook(
        RecipeCall(question=LearnQuestion.NEEDS_ME, kind="test run", steps=steps), run.context
    )
    return await replay_scout_calls(run.user, run.user_id, run.integration, playbook, run.tools)


async def _listing(run: _Run) -> str | None:
    """Run a command-style server's own listing; None for any other app, or when it does not answer."""
    command = command_tool(run.tools)
    if command is None:
        return None
    step = ToolStep(id="listing", tool=command, args=_listing_args(run.tools[command]))
    try:
        values = await _run_steps(run, [step])
    except AppError as exc:
        log.warning("briefing.scout_listing_failed", tool=command, reason=str(exc))
        return None
    answer = values.get("listing")
    return str(answer)[:SCOUT_LISTING_CHARS] if answer is not None else None


@dataclass(frozen=True, slots=True)
class _Lookup:
    step: ToolStep
    for_each: str
    answer: object


def _each_fields(lookup: str, calls: Sequence[LearnedCall]) -> frozenset[str]:
    """Return the fields of one listed record that the calls fanning out over a lookup read."""
    found: set[str] = set()
    for call in calls:
        if call.each == lookup:
            found |= {m.group(1).split(".")[0] for m in _EACH_FIELD.finditer(json.dumps(call.args))}
    return frozenset(found)


async def _lookup(run: _Run, lookup: LearnLookup, fields: frozenset[str]) -> _Lookup | str:
    """Test-run a lookup and return where its records are; else why it cannot be used."""
    step = ToolStep(id=lookup.name, tool=lookup.tool, args=dict(lookup.args))
    try:
        values = await _run_steps(run, [step])
    except AppError as exc:
        return f"lookup failed: {_why(exc)}"
    answer = answer_of(values.get(lookup.name))
    # The fields a model names may not match the app's keys exactly: then the longest list is it.
    listed = list_path(answer, fields) or list_path(answer)
    if listed is None:
        return "the lookup listed nothing to run over"
    path = f"$steps.{lookup.name}.{listed[1]}" if listed[1] else f"$steps.{lookup.name}"
    return _Lookup(step=step, for_each=path, answer=answer)


def _steps(call: LearnedCall, lookups: Mapping[str, _Lookup]) -> list[ToolStep | ForEachStep] | str:
    if call.each is None:
        return [ToolStep(id=call.name, tool=call.tool, args=dict(call.args))]
    lookup = lookups.get(call.each)
    if lookup is None:
        return f"its lookup {call.each!r} did not run"
    each = ForEachStep(
        id=call.name,
        tool=call.tool,
        args=each_as_item(call.args),
        for_each=lookup.for_each,
        max_items=SCOUT_MAX_FAN_OUT,
    )
    return [lookup.step, each]


@dataclass(frozen=True, slots=True)
class _Tried:
    call: RecipeCall
    signals: list[Signal]
    answers: list[object]


def _why(error: AppError) -> str:
    """Say why a test run failed: the message, and the app's own words when it gave any."""
    return f"{error.message}: {error.why}" if error.why else error.message


def _shape(answer: object) -> str:
    """Say an unreadable answer's shape, never its values: its keys, or what kind of value it is."""
    if isinstance(answer, Mapping):
        return "keys: " + ", ".join(str(key) for key in list(answer)[:_SHAPE_KEYS])
    if isinstance(answer, list) and answer and isinstance(answer[0], Mapping):
        return "a list of objects with keys: " + ", ".join(
            str(k) for k in list(answer[0])[:_SHAPE_KEYS]
        )
    return f"a {type(answer).__name__}"


def _has_rows(answer: object) -> bool:
    """Whether an answer holds any row at all, however deep: an answer with none is a quiet day."""
    if isinstance(answer, list):
        return bool(answer)
    if isinstance(answer, Mapping):
        return any(_has_rows(value) for value in answer.values())
    return False


async def _try(run: _Run, call: LearnedCall, lookups: Mapping[str, _Lookup]) -> _Tried | str:
    """Test-run one call; return its records, or why it is dropped."""
    steps = _steps(call, lookups)
    if isinstance(steps, str):
        return steps
    # A blank kind (Resend's learn wrote one) is named by the call, so one call never fails the app.
    kind = call.kind.strip() or call.name.replace("_", " ")
    recipe = RecipeCall(question=call.question, kind=kind, steps=steps)
    try:
        values = await _run_steps(run, steps)
        answers = call_answers(recipe, values)
        source = call_source(recipe, answers)
        recipe = recipe.model_copy(update={"source": source})
        signals = read_call(run.integration, recipe, values)
    except (AppError, PlaceholderError) as exc:
        return f"failed: {_why(exc)}"
    if source is None and any((isinstance(a, str) and a.strip()) or _has_rows(a) for a in answers):
        return f"its answer holds no record GAIA can read ({_shape(answers[0])})"
    return _Tried(recipe, signals, answers)


def _command_args(
    tool: BaseTool, command: str, args: Mapping[str, JsonValue], why: str
) -> dict[str, JsonValue]:
    """Return a command-style call: its one command, and each other required note saying why."""
    line = f"call --json {command} {json.dumps(dict(args))}"
    notes = required_args(tool) - {_COMMAND_ARG}
    return {_COMMAND_ARG: line, **dict.fromkeys(sorted(notes), why)}


def _through_command(answer: LearnAnswer, command: str, tool: BaseTool) -> LearnAnswer:
    """Run every call that names a command of the server as a tool through its one command tool.

    PostHog's learn named its commands (alerts-list) as tools, though only exec-read exists (Dec 19).
    """
    lookups = [
        lookup
        if lookup.tool == command
        else lookup.model_copy(
            update={
                "tool": command,
                "args": _command_args(tool, lookup.tool, lookup.args, lookup.name),
            }
        )
        for lookup in answer.lookups
    ]
    calls = [
        call
        if call.tool == command
        else call.model_copy(
            update={"tool": command, "args": _command_args(tool, call.tool, call.args, call.kind)}
        )
        for call in answer.calls
    ]
    return answer.model_copy(update={"lookups": lookups, "calls": calls})


def _checked(
    answer: LearnAnswer, tools: Mapping[str, BaseTool]
) -> tuple[LearnAnswer, dict[str, str]]:
    """Drop what cannot run (unknown tools, bad names) and what reads the user's own output.

    On a command-style server a call naming one of its commands as a tool runs through its one tool.
    """
    command = command_tool(tools)
    if command is not None:
        answer = _through_command(answer, command, tools[command])
    dropped: dict[str, str] = {}
    lookups = []
    for lookup in answer.lookups[:SCOUT_MAX_LEARN_LOOKUPS]:
        if lookup.tool not in tools or not _STEP_ID.match(lookup.name):
            dropped[lookup.name] = "no such tool, or a name that is not a short lowercase word"
        else:
            lookups.append(lookup)
    calls = []
    names = {lookup.name for lookup in lookups}
    for call in answer.calls[:SCOUT_MAX_LEARN_CALLS]:
        if call.tool not in tools or not _STEP_ID.match(call.name) or call.name in names:
            dropped[call.name] = "no such tool, or a name that is not a short lowercase word"
        elif reads_own_output(call):
            dropped[call.name] = "it reads the user's own output"
        else:
            names.add(call.name)
            calls.append(call)
    return answer.model_copy(update={"lookups": lookups, "calls": calls}), dropped


async def _decide(run: _Run, prompt: str) -> LearnAnswer:
    return await ainvoke_structured(
        LearnAnswer,
        prompt,
        label=SCOUT_LEARN_LABEL,
        config=metered_config(run.user_id),
        options=StructuredCallOptions(use=ModelUse.HELPER, reasoning=ReasoningLevel.LIGHT),
    )


async def _agreed(run: _Run, prompt: str) -> LearnAnswer:
    """Ask the learn SCOUT_LEARN_VOTES times at once and keep the answer the runs share."""
    return most_agreed(
        await asyncio.gather(*(_decide(run, prompt) for _ in range(SCOUT_LEARN_VOTES)))
    )


def _call_keys(answer: LearnAnswer) -> frozenset[str]:
    """Name each call an answer picks by what it runs, never by the name the model gave it."""
    lookups = {lookup.name: (lookup.tool, lookup.args) for lookup in answer.lookups}
    return frozenset(
        json.dumps(
            [call.question, call.tool, call.args, lookups.get(call.each or "")], sort_keys=True
        )
        for call in answer.calls
    )


def most_agreed(answers: Sequence[LearnAnswer]) -> LearnAnswer:
    """Return the answer the others agree with most: the one most like every other, first on a tie.

    A hosted model answers one prompt differently run to run even at temperature 0, so the learn
    asks SCOUT_LEARN_VOTES times and keeps the answer the runs share (utility when most pick nothing).
    """
    keys = [_call_keys(answer) for answer in answers]

    def agreement(index: int) -> float:
        return sum(
            len(keys[index] & other) / len(keys[index] | other) if keys[index] | other else 1.0
            for position, other in enumerate(keys)
            if position != index
        )

    return answers[max(range(len(answers)), key=lambda i: (agreement(i), -i))]


async def learn_scout(
    user: PlaybookUser,
    user_id: str,
    integration: ScoutIntegration,
    tools: ScoutTools,
    preferences: Sequence[str] = (),
) -> Learned:
    """Learn the app's calls for the five questions: one model call, then each call test-run once."""
    now = datetime.now(UTC)
    shown = await bound_tools(tools)
    run = _Run(user, user_id, integration, tools.read_only, CallContext(integration.account, now))
    listing = await _listing(run)
    answer, dropped = _checked(
        await _agreed(run, learn_prompt(integration, shown, listing, preferences)), shown
    )
    # A model that says utility and still picks calls picked them: the calls decide (Manufact, Dec 19).
    if not answer.calls:
        log.info("briefing.scout_utility", integration_id=integration.integration_id)
        verdict = ScoutRecipeDocument(
            integration_id=integration.integration_id,
            tool_fingerprint=tools.fingerprint,
            user_id=user_id,
            learned_at=now,
        )
        return Learned(signals=[], recipe=verdict, dropped=dropped)
    tried_lookups = await asyncio.gather(
        *(
            _lookup(run, lookup, _each_fields(lookup.name, answer.calls))
            for lookup in answer.lookups
        )
    )
    lookups: dict[str, _Lookup] = {}
    for lookup, tried in zip(answer.lookups, tried_lookups, strict=True):
        if isinstance(tried, str):
            dropped[lookup.name] = tried
        else:
            lookups[lookup.name] = tried
    tried_calls = await asyncio.gather(*(_try(run, call, lookups) for call in answer.calls))
    kept: list[_Tried] = []
    for call, outcome in zip(answer.calls, tried_calls, strict=True):
        if isinstance(outcome, str):
            dropped[call.name] = outcome
        else:
            kept.append(outcome)
    if dropped:
        log.warning(
            "briefing.scout_calls_dropped",
            integration_id=integration.integration_id,
            dropped=dropped,
        )
    if not kept:
        return Learned(
            signals=[], recipe=None, problem="no call the model picked answered", dropped=dropped
        )
    steps = [step for tried in kept for step in tried.call.steps]
    learn_calls = [
        LearnCall(tool_name=lookup.step.tool, args=lookup.step.args, result=lookup.answer)
        for lookup in lookups.values()
    ] + [
        LearnCall(tool_name=t.call.steps[-1].tool, args=t.call.steps[-1].args, result=t.answers)
        for t in kept
    ]
    shared = is_shared(steps, learn_calls, user, integration.account)
    recipe = ScoutRecipeDocument(
        integration_id=integration.integration_id,
        tool_fingerprint=tools.fingerprint,
        user_id=None if shared else user_id,
        watch=ScoutWatch(calls=[t.call for t in kept]),
        learned_at=now,
    )
    return Learned(signals=[s for t in kept for s in t.signals], recipe=recipe, dropped=dropped)
