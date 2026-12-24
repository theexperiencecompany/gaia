"""Writing a task's playbook after its runs, never during one: one question to a model, held to the runs.

Three good runs of the same words are shown side by side, so what changes per run and what only
some runs did is there to see. The model picks recorded calls and marks what varies. Code then
builds the playbook, holds it to the tools it would call, and walks it over each run: every value
it reads was there, every call it makes the run made, and nothing most runs did for the user is
left out. What does not hold goes back to the model by name.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
import json

from pydantic import ValidationError

from app.agents.prompts.playbook_prompts import (
    PLAYBOOK_LEARN_AGAIN,
    PLAYBOOK_LEARN_PROMPT,
    PLAYBOOK_LEARN_REJECTED,
    PLAYBOOK_LEARN_UNREADABLE,
)
from app.agents.tools.core.shown_args import shown_args
from app.agents.tools.execute.effect import reads_only
from app.agents.tools.execute.resolver import resolve_tool
from app.constants.agents import (
    PLAYBOOK_LEARN_ATTEMPTS,
    PLAYBOOK_LEARN_FROM_RUNS,
    PLAYBOOK_LEARN_LABEL,
    PLAYBOOK_UNPICKABLE_TOOLS,
)
from app.constants.browser import SECRET_MASK
from app.db.repositories.playbooks import playbook_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.playbook_models import (
    ForEachStep,
    PickStep,
    PlaybookBody,
    PlaybookDocument,
    PlaybookRefusal,
    ToolStep,
)
from app.models.task_models import TaskDocument, TaskRunDocument
from app.models.workflow_execution_models import carries_no_data
from app.services.checked_call import (
    CheckedCall,
    CheckedCallExhausted,
    Rejected,
    checked_structured_call,
)
from app.services.hil.utils import untrusted_fence
from app.services.triggers.matchable_fields import get_matchable_trigger
from app.services.workflow.playbook.answer import LearnedPlaybook
from app.services.workflow.playbook.evaluator import (
    PlaceholderError,
    PlaybookUser,
    RunContext,
    StepResult,
    resolve_value,
    steps_read,
)
from app.services.workflow.playbook.lifecycle import should_learn, shows_how
from app.services.workflow.playbook.metrics import PlaybookLearning, record_learning
from app.services.workflow.playbook.parser import PlaybookIssue, dump_playbook, validate_playbook
from app.services.workflow.playbook.placeholders import placeholder_tokens
from app.services.workflow.playbook.record import (
    PlaybookPick,
    RecordEntry,
    build_playbook,
    first_message,
    record_entries,
    render_record,
    step_tool,
)
from app.utils.general_utils import clip_text
from app.utils.timezone import Timezone
from shared.py.wide_events import log

#: How much of what a call returned is shown beside its shape.
_SAMPLE_MAX_CHARS = 600
#: Stands for what only a replay knows: the element a loop is on, a choice, words a model writes.
_ANY = "any"
#: What a step names its event's fields by.
_EVENT_FIELDS = "trigger_data"


@dataclass(frozen=True, slots=True)
class _Runs:
    """The runs a playbook is written from, newest first, each by the name its calls carry."""

    by_name: dict[str, list[RecordEntry]]
    newest: TaskRunDocument

    @property
    def record(self) -> list[RecordEntry]:
        return [entry for entries in self.by_name.values() for entry in entries]


async def learn_from(run: TaskRunDocument) -> PlaybookDocument | None:
    """Write the playbook of a run's task when it is due; None when it is not, or none holds."""
    if run.task_hash is None or not shows_how(run):
        return None
    done = await task_run_repository.count_done_by_agent(run.task_id, run.user_id, run.task_hash)
    old = await playbook_repository.get_for_task(run.task_id, run.user_id)
    task = await task_repository.get(run.task_id, user_id=run.user_id)
    if task is None or not should_learn(old, done):
        return None
    runs = await task_run_repository.done_by_agent(
        run.task_id, run.user_id, run.task_hash, limit=PLAYBOOK_LEARN_FROM_RUNS
    )
    if any(map(_typed_a_password, runs)):
        # Its record holds the password masked, and a playbook must not hold it at all.
        return None
    body = await _ask(task, _named(runs), old)
    if body is None:
        return None
    now = datetime.now(UTC)
    return await playbook_repository.upsert_for_task(
        PlaybookDocument(
            task_id=run.task_id,
            user_id=run.user_id,
            task_hash=run.task_hash,
            authored_run_id=runs[0].id,
            created_at=now,
            updated_at=now,
            description=body.description,
            steps=body.steps,
        )
    )


def _typed_a_password(run: TaskRunDocument) -> bool:
    return any(SECRET_MASK in json.dumps(shown_args(call.args), default=str) for call in run.trace)


def _named(runs: Sequence[TaskRunDocument]) -> _Runs:
    return _Runs(
        {
            f"run{n}": record_entries(run.trace, PLAYBOOK_UNPICKABLE_TOOLS, run=f"run{n}.")
            for n, run in enumerate(runs, start=1)
        },
        runs[0],
    )


async def _ask(
    task: TaskDocument, runs: _Runs, old: PlaybookDocument | None
) -> PlaybookBody | None:
    """Have the playbook written and held; None when the calls do not settle, or no answer held."""
    events = await _event_fields(task)

    async def _held(answer: LearnedPlaybook) -> PlaybookBody | None | Rejected[LearnedPlaybook]:
        if not answer.is_worth_it:
            return None
        body, issues = await _built(task, answer, runs, events)
        if body is not None and not issues:
            return body
        problems = [f"{issue.where}: {issue.problem}" for issue in issues]
        record_learning(PlaybookLearning.REFUSED, issues[0].kind)
        listed = "\n".join(f"- {problem}" for problem in problems)
        return Rejected(problems, PLAYBOOK_LEARN_REJECTED.format(problems=listed))

    try:
        body = await checked_structured_call(
            task.user_id,
            _prompt(task, runs, old, events),
            CheckedCall[LearnedPlaybook, PlaybookBody | None](
                area="playbook",
                name="learn",
                schema=LearnedPlaybook,
                label=PLAYBOOK_LEARN_LABEL,
                attempts=PLAYBOOK_LEARN_ATTEMPTS,
                check=_held,
                unreadable=_unreadable,
                salvage=None,
            ),
        )
    except CheckedCallExhausted:
        log.warning("playbook.not_learned", task_id=task.id)
        record_learning(PlaybookLearning.GAVE_UP)
        return None
    record_learning(PlaybookLearning.WRITTEN if body is not None else PlaybookLearning.NOT_WORTH_IT)
    return body


def _unreadable(problems: list[str], reply: str) -> str:
    return PLAYBOOK_LEARN_UNREADABLE.format(problems="; ".join(problems), reply=reply)


def _prompt(
    task: TaskDocument, runs: _Runs, old: PlaybookDocument | None, events: Collection[str]
) -> str:
    fence = untrusted_fence()
    shown = "\n\n".join(
        f"{name.upper()}\n" + "\n".join(_shown(entries)) for name, entries in runs.by_name.items()
    )
    return PLAYBOOK_LEARN_PROMPT.format(
        task=f"{task.title}\n{task.body or ''}".strip(),
        event=", ".join(f"$trigger.{_EVENT_FIELDS}.{name}" for name in sorted(events))
        or "nothing: it starts on a clock or when the user asks",
        broken=PLAYBOOK_LEARN_AGAIN.format(
            playbook=dump_playbook(old), reason=old.last_run_reason or "no reason was recorded"
        )
        if old is not None
        else "",
        fence=fence,
        runs=shown,
    )


def _shown(entries: Sequence[RecordEntry]) -> list[str]:
    """Write a run's calls a line each: the args whole, and the shape and start of what came back."""
    return [
        json.dumps(
            {**line, "begins": clip_text(entry.call.result_digest, _SAMPLE_MAX_CHARS)},
            default=str,
        )
        for line, entry in zip(render_record(entries), entries, strict=True)
    ]


async def _event_fields(task: TaskDocument) -> set[str]:
    """Return the fields of the events that start a task, as a step may read them."""
    triggers = await task_trigger_repository.for_tasks(task.user_id, [task.id])
    known = [
        get_matchable_trigger(trigger.trigger_name)
        for trigger in triggers.get(task.id, [])
        if trigger.trigger_name is not None
    ]
    return {name for each in known if each is not None for name in each.payload_model.model_fields}


async def _built(
    task: TaskDocument, answer: LearnedPlaybook, runs: _Runs, events: Collection[str]
) -> tuple[PlaybookBody | None, list[PlaybookIssue]]:
    """Build the playbook an answer describes, with everything about it that does not hold."""
    picks, unusable = _picks(answer)
    if unusable:
        return None, unusable
    built = build_playbook(answer.description, picks, runs.record)
    if built.body is None:
        return None, built.issues
    validation = await validate_playbook(built.body, built.sources)
    issues: list[PlaybookIssue] = [
        *validation.issues,
        *_unknown_event_fields(built.body, events),
    ]
    if not issues:
        user = PlaybookUser(email="", name="", timezone=Timezone.utc().value)
        for name, entries in runs.by_name.items():
            issues += run_problems(built.body, entries, name, user)
        issues += await _off_the_runs(task.user_id, built.body, runs)
    return built.body, issues


def _picks(
    answer: LearnedPlaybook,
) -> tuple[list[PlaybookPick | PickStep], list[PlaybookIssue]]:
    """Return an answer's steps as code takes them, with those that hold something they cannot."""
    picks: list[PlaybookPick | PickStep] = []
    unusable: list[PlaybookIssue] = []
    for index, step in enumerate(answer.steps):
        try:
            picks.append(step.to_step())
        except ValidationError as error:
            unusable.append(
                PlaybookIssue(
                    kind=PlaybookRefusal.MALFORMED,
                    where=f"steps[{index}]",
                    problem=first_message(error),
                )
            )
    return picks, unusable


def _unknown_event_fields(body: PlaybookBody, events: Collection[str]) -> list[PlaybookIssue]:
    """Refuse a step that reads something of its event the event does not carry."""
    return [
        PlaybookIssue(
            kind=PlaybookRefusal.STEP_REFERENCE,
            where=step.label,
            problem=f"{token.group(0)} is not a field of what starts this task",
        )
        for step in body.steps
        for token in placeholder_tokens(step.to_document())
        if token.group("root") == "trigger"
        and token.group("path").split(".")[1:3] not in [[_EVENT_FIELDS, name] for name in events]
    ]


def run_problems(
    body: PlaybookBody, entries: Sequence[RecordEntry], name: str, user: PlaybookUser
) -> list[PlaybookIssue]:
    """Walk a playbook over one run's record; say where the run could not have been done by it."""
    walk = _Walked(name, _by_tool(entries), user)
    for step in body.steps:
        walk.take(step)
    return walk.issues


def _by_tool(entries: Sequence[RecordEntry]) -> dict[str, list[RecordEntry]]:
    made: dict[str, list[RecordEntry]] = {}
    for entry in entries:
        if not entry.call.failed:
            made.setdefault(entry.call.tool_name, []).append(entry)
    return made


class _Walked:
    """One run gone through step by step, each step taking the calls the run made for it."""

    def __init__(self, name: str, made: dict[str, list[RecordEntry]], user: PlaybookUser) -> None:
        self.name, self.made = name, made
        self.context = RunContext(user=user, now=datetime.now(UTC), trigger={}, item=_ANY)
        self.steps: dict[str, StepResult] = {}
        self.skipped: set[str] = set()
        self.issues: list[PlaybookIssue] = []

    def take(self, step: ToolStep | ForEachStep | PickStep) -> None:
        if isinstance(step, PickStep):
            self.steps[step.id] = StepResult(value={"choice": _ANY})
        elif steps_read(step) & self.skipped:
            self.skipped.add(step.label)
        elif isinstance(step, ForEachStep):
            self._take_each(step)
        else:
            self._take_one(step)

    def _take_one(self, step: ToolStep) -> None:
        tool = step_tool(step)
        entry = next(iter(self.made.get(tool, [])), None)
        holds = self._read(step, step.when) if isinstance(step.when, str) else None
        if holds is not None and bool(holds) is not (entry is not None):
            did = "made" if entry is not None else "did not make"
            self._refuse(
                step, f"its when {'holds' if holds else 'does not hold'}, but {did} {tool}"
            )
        elif step.when is None and entry is None:
            self._refuse(
                step, f"never called {tool}. Give the step a when, or leave it out if it is chance"
            )
        if entry is None:
            self.skipped.add(step.label)
            return
        self.made[tool].remove(entry)
        self._read(step, step.args)
        if step.id:
            self.steps[step.id] = StepResult(value=entry.result)

    def _take_each(self, step: ForEachStep) -> None:
        """Take every call the run made of a repeating step's tool; none is a day with nothing to act on."""
        entries = self.made.pop(step_tool(step), [])
        if entries:
            self._read(step, step.args)
        if isinstance(step.for_each, str):
            self._read(step, step.for_each)
        if step.id:
            self.steps[step.id] = StepResult(value=[entry.result for entry in entries])

    def _read(self, step: ToolStep | ForEachStep, value: object) -> object | None:
        """Resolve what a step reads as this run left it; only a replay knows its event and its model's words."""
        try:
            return resolve_value(_known(value), self._now())
        except PlaceholderError as missing:
            self._refuse(step, missing.message)
            return None

    def _now(self) -> RunContext:
        base = self.context
        return RunContext(
            user=base.user, now=base.now, trigger={}, steps=self.steps, item=base.item
        )

    def _refuse(self, step: ToolStep | ForEachStep, problem: str) -> None:
        self.issues.append(
            PlaybookIssue(
                kind=PlaybookRefusal.RUN_NOT_COVERED,
                where=step.label,
                problem=f"{self.name}: {problem}",
            )
        )


def _known(value: object) -> object:
    """Drop from a value what no record can answer: slots a model fills, the event, a loop's element."""
    if isinstance(value, Mapping):
        if "$ask" in value:
            return _ANY
        return {key: _known(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_known(item) for item in value]
    if any(token.group("root") in ("trigger", "item") for token in placeholder_tokens(value)):
        return _ANY
    return value


async def _off_the_runs(user_id: str, body: PlaybookBody, runs: _Runs) -> list[PlaybookIssue]:
    """Refuse what the runs as a whole speak against.

    That is a playbook that stops doing something most of them did for the user, and one with a
    read that found nothing in any of them, as nothing then shows what is done with a find.
    """
    kept = {step_tool(step) for step in body.steps if not isinstance(step, PickStep)}
    made = [_by_tool(entries) for entries in runs.by_name.values()]
    issues: list[PlaybookIssue] = []
    for tool in sorted({name for calls in made for name in calls}):
        did = [calls[tool] for calls in made if tool in calls]
        if await reads_only(await resolve_tool(user_id, tool)):
            if tool in kept and all(
                carries_no_data(call.result) for calls in did for call in calls
            ):
                issues.append(
                    PlaybookIssue(
                        kind=PlaybookRefusal.EMPTY_RESULT,
                        where="steps",
                        problem=f"{tool} found nothing in any of these runs, so they do not show "
                        "what the task does with a find. It is not worth it yet",
                    )
                )
        elif tool not in kept and len(did) * 2 > len(made):
            issues.append(
                PlaybookIssue(
                    kind=PlaybookRefusal.DROPS_ACTION,
                    where="steps",
                    problem=f"{tool} changed something in {len(did)} of {len(made)} runs and no "
                    "step does it",
                )
            )
    return issues
