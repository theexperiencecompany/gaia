"""Writing a task's playbook after its runs, never during one: one question to a model, held to the runs.

Three good runs of the same words are shown side by side, so what changes per run and what only
some runs did is there to see. The model picks recorded calls and marks what varies. Code then
builds the playbook, holds it to the tools it would call, and walks it over each run: every value
it reads was there, every call it makes the run made, and nothing most runs did for the user is
left out. What does not hold goes back to the model by name.
"""

from collections.abc import Collection, Sequence
from datetime import UTC, datetime
import json

from pydantic import BaseModel, ValidationError, field_validator

from app.agents.prompts.playbook_prompts import (
    PLAYBOOK_LEARN_AGAIN,
    PLAYBOOK_LEARN_PROMPT,
    PLAYBOOK_LEARN_REJECTED,
    PLAYBOOK_LEARN_UNREADABLE,
)
from app.agents.tools.core.shown_args import shown_args
from app.agents.workspace.paths import MountRole, classify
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
    PickStep,
    PlaybookBody,
    PlaybookDocument,
    PlaybookRefusal,
)
from app.models.task_models import TaskDocument, TaskRunDocument
from app.models.workflow_execution_models import RecordedCall
from app.services.checked_call import (
    CheckedCall,
    CheckedCallExhausted,
    Rejected,
    checked_structured_call,
)
from app.services.hil.utils import untrusted_fence
from app.services.triggers.matchable_fields import get_matchable_trigger
from app.services.workflow.playbook.answer import LearnedPlaybook
from app.services.workflow.playbook.covering import ShownRun, problems_across, run_problems
from app.services.workflow.playbook.evaluator import (
    PlaybookUser,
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
)
from app.utils.auth_utils import require_owner
from app.utils.general_utils import clip_text
from app.utils.timezone import Timezone
from shared.py.wide_events import log

#: How much of what a call returned is shown beside its shape.
_SAMPLE_MAX_CHARS = 600
#: What a step names its event's fields by.
_EVENT_FIELDS = "trigger_data"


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
    user = await require_owner(run.user_id)
    whose = PlaybookUser(
        email=user.email or "",
        name=user.name or "",
        timezone=user.timezone or Timezone.utc().value,
    )
    body = await _ask(task, _shown(task, runs, whose), whose, old)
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
    return any(SECRET_MASK in json.dumps(shown_args(call.args)) for call in run.trace)


def _shown(
    task: TaskDocument, runs: Sequence[TaskRunDocument], user: PlaybookUser
) -> list[ShownRun]:
    """Return the runs as a playbook is written from them, newest first, each by the name its calls carry."""
    clock = Timezone.parse_strict(user.timezone)
    return [
        ShownRun(
            name=f"run{n}",
            words=_words(task),
            started=clock.localize(run.started_at),
            entries=record_entries(
                [call for call in run.trace if not _reads_a_skill(call)],
                PLAYBOOK_UNPICKABLE_TOOLS,
                run=f"run{n}.",
            ),
        )
        for n, run in enumerate(runs, start=1)
    ]


class _Opened(BaseModel):
    """The file a call opened, if it opened one."""

    path: str = ""

    @field_validator("path", mode="before")
    @classmethod
    def _names_a_file(cls, value: object) -> object:
        """Read a path that is no text, another tool's own argument, as no file."""
        return value if isinstance(value, str) else ""


def _words(task: TaskDocument) -> str:
    return f"{task.title}\n{task.body or ''}".strip()


def _reads_a_skill(call: RecordedCall) -> bool:
    """Whether a call only read GAIA's own manual on a subject, which says the same every day."""
    return classify(_Opened.model_validate(call.args).path)[0] is MountRole.SKILLS


async def _ask(
    task: TaskDocument, runs: Sequence[ShownRun], user: PlaybookUser, old: PlaybookDocument | None
) -> PlaybookBody | None:
    """Have the playbook written and held; None when the calls do not settle, or no answer held."""
    events = await _event_fields(task)

    async def _held(answer: LearnedPlaybook) -> PlaybookBody | None | Rejected[LearnedPlaybook]:
        if not answer.is_worth_it:
            return None
        body, issues = await _built(task, answer, runs, user, events)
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
    task: TaskDocument,
    runs: Sequence[ShownRun],
    old: PlaybookDocument | None,
    events: Collection[str],
) -> str:
    fence = untrusted_fence()
    shown = "\n\n".join(
        f"{run.name.upper()}, begun {run.started:%A %Y-%m-%d %H:%M}\n"
        + "\n".join(_lines(run.entries))
        for run in runs
    )
    return PLAYBOOK_LEARN_PROMPT.format(
        task=_words(task),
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


def _lines(entries: Sequence[RecordEntry]) -> list[str]:
    """Write a run's calls a line each: the args whole, and the shape and start of what came back."""
    return [
        json.dumps({**line, "begins": clip_text(entry.call.result_digest, _SAMPLE_MAX_CHARS)})
        for entry in entries
        for line in render_record([entry])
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
    task: TaskDocument,
    answer: LearnedPlaybook,
    runs: Sequence[ShownRun],
    user: PlaybookUser,
    events: Collection[str],
) -> tuple[PlaybookBody | None, list[PlaybookIssue]]:
    """Build the playbook an answer describes, with everything about it that does not hold."""
    picks, unusable = _picks(answer)
    if unusable:
        return None, unusable
    built = build_playbook(
        answer.description, picks, [entry for run in runs for entry in run.entries]
    )
    if built.body is None:
        return None, built.issues
    validation = await validate_playbook(built.body, built.sources)
    issues: list[PlaybookIssue] = [
        *validation.issues,
        *_unknown_event_fields(built.body, events),
    ]
    if not issues:
        issues = [
            *(problem for run in runs for problem in run_problems(built.body, run, user)),
            *await problems_across(built.body, runs, task.user_id),
        ]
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
