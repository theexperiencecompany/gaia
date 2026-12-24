"""Holding a playbook to the runs it was written from: would it have made the calls each of them made?

A playbook that reads well can still be wrong every day: a search that starts a day early, a
subject where the number belongs. So each run is gone through again with the results it got and the
clock it had, and what a step would have sent is compared with what the run did send. Only what no
record can tell is left alone: words a model writes, the event, the time of day, a result that was
cut to fit the record.
"""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
import re

from app.agents.tools.execute.effect import reads_only
from app.agents.tools.execute.resolver import resolve_tool
from app.agents.tools.execute.unwrap import unwrap_execute_call
from app.models.playbook_models import (
    ForEachStep,
    PickStep,
    PlaybookBody,
    PlaybookRefusal,
    ToolStep,
    is_ask_slot,
    is_time_slot,
)
from app.models.workflow_execution_models import (
    RECORD_CUT_MARKER,
    RESULT_DIGEST_MAX_CHARS,
    carries_no_data,
)
from app.services.workflow.playbook.evaluator import (
    PlaceholderError,
    PlaybookUser,
    RunContext,
    StepResult,
    resolve_value,
    steps_read,
)
from app.services.workflow.playbook.parser import PlaybookIssue
from app.services.workflow.playbook.placeholders import placeholder_tokens
from app.services.workflow.playbook.record import NOTHING_THERE, RecordEntry, arg_at, step_tool

#: Stands for what only a replay knows: a choice, or the element of a list a model names.
_UNKNOWN = object()
#: What a record cannot tell: the event, the run before, and the second a call was made in.
_NOT_ON_RECORD = frozenset({"trigger", "last_run", "now"})
_A_DATE = re.compile(r"\d{4}[-/]\d{2}[-/]\d{2}")
#: The shortest value that says where it came from when an earlier result holds it too.
_TELLING_CHARS = 4
#: A result kept this close to its limit may have lost elements off its end.
_FULL_RESULT_CHARS = RESULT_DIGEST_MAX_CHARS * 3 // 4


@dataclass(frozen=True, slots=True)
class ShownRun:
    """One run as a playbook is written from it: its name, when it began on the user's clock, its calls."""

    name: str
    #: The words of the task it did, the same in every run.
    words: str
    started: datetime
    entries: list[RecordEntry]

    @property
    def by_tool(self) -> dict[str, list[RecordEntry]]:
        """Return the calls that worked, by the tool that ran."""
        made: dict[str, list[RecordEntry]] = {}
        for entry in self.entries:
            if not entry.call.failed:
                made.setdefault(entry.call.tool_name, []).append(entry)
        return made


def run_problems(body: PlaybookBody, run: ShownRun, user: PlaybookUser) -> list[PlaybookIssue]:
    """Walk a playbook over one run; say where it would not have done what the run did."""
    walk = _Walk(run, user)
    for step in body.steps:
        walk.take(step)
    return walk.issues


async def problems_across(
    body: PlaybookBody, runs: Sequence[ShownRun], user_id: str
) -> list[PlaybookIssue]:
    """Refuse what the runs as a whole speak against.

    That is a playbook that stops doing something most of them did for the user, and one with a
    read that found nothing in any of them, as nothing then shows what is done with a find.
    """
    kept = {step_tool(step) for step in body.steps if not isinstance(step, PickStep)}
    made = [run.by_tool for run in runs]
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


class _Walk:
    """One run gone through step by step, each step taking the calls the run made for it."""

    def __init__(self, run: ShownRun, user: PlaybookUser) -> None:
        self.run, self.user = run, user
        self.left = run.by_tool
        self.steps: dict[str, StepResult] = {}
        self.skipped: set[str] = set()
        #: The steps whose recorded result may lack something the run did see.
        self.cut: set[str] = set()
        self.issues: list[PlaybookIssue] = []

    def take(self, step: ToolStep | ForEachStep | PickStep) -> None:
        if isinstance(step, PickStep):
            self.steps[step.id] = StepResult(value=_UNKNOWN)
        elif steps_read(step) & self.skipped:
            self.skipped.add(step.label)
        elif isinstance(step, ForEachStep):
            self._take_each(step)
        else:
            self._take_one(step)

    def _take_one(self, step: ToolStep) -> None:
        tool = step_tool(step)
        entry = self._closest(step, self.left.get(tool, []))
        holds = self._read(step, step.when) if step.when is not None else True
        if holds is not _UNKNOWN and bool(holds) is not (entry is not None):
            self._refuse(step, self._why_not_made(step, tool, was_made=entry is not None))
        if entry is None:
            self.skipped.add(step.label)
            return
        self.left[tool].remove(entry)
        for difference in self._differences(step, entry, _UNKNOWN):
            self._refuse(step, difference)
        self._keep(step, entry.result, [entry])

    def _why_not_made(self, step: ToolStep, tool: str, *, was_made: bool) -> str:
        if step.when is None:
            return f"never called {tool}. Give the step a when, or leave it out if it is chance"
        if was_made:
            return f"its when does not hold, but the run made {tool}"
        return f"its when holds, but the run did not make {tool}"

    def _take_each(self, step: ForEachStep) -> None:
        """Take every call the run made of a repeating step's tool, one for each thing it names."""
        entries = self.left.pop(step_tool(step), [])
        found = self._read(step, step.for_each)
        if len(entries) > step.max_items:
            self._refuse(step, f"made it {len(entries)} times, over max_items")
        elif isinstance(found, list):
            self._pair_up(step, entries, list(found))
        elif found is _UNKNOWN:
            for difference in [d for e in entries for d in self._differences(step, e, found)][:1]:
                self._refuse(step, difference)
        elif found is not None:
            self._refuse(step, f"{step.for_each} is {type(found).__name__}, not a list")
        self._keep(step, [entry.result for entry in entries], entries)

    def _pair_up(self, step: ForEachStep, entries: list[RecordEntry], found: list[object]) -> None:
        """Match each call to the thing it was made for, and refuse a thing no call was made for."""
        is_cut = bool(steps_read(step) & self.cut)
        if len(entries) > len(found) and not is_cut:
            self._refuse(
                step,
                f"{step.for_each} held {len(found)}, but the run made {step_tool(step)} for "
                f"{len(entries)}",
            )
            return
        for entry in entries[: len(found)]:
            told = [(self._differences(step, entry, item), item) for item in found]
            differences, item = min(told, key=lambda each: len(each[0]))
            if differences and not is_cut:
                self._refuse(step, differences[0])
                return
            found.remove(item)
        if found and not is_cut:
            self._refuse(
                step,
                f"{step.for_each} held {len(found)} more than the {len(entries)} the run made "
                f"{step_tool(step)} for. Say which ones with an ask in for_each",
            )

    def _keep(
        self, step: ToolStep | ForEachStep, result: object, entries: Sequence[RecordEntry]
    ) -> None:
        if step.id:
            self.steps[step.id] = StepResult(value=result)
        if any(_may_be_cut(entry) for entry in entries):
            self.cut.add(step.label)

    def _closest(self, step: ToolStep, entries: Sequence[RecordEntry]) -> RecordEntry | None:
        """Return the call this step stands for: the one its args come nearest to."""
        if not entries:
            return None
        written = _written(step)
        return min(
            entries,
            key=lambda entry: (
                len(self._differences(step, entry, _UNKNOWN)),
                sum(arg_at(entry.call.args, path) != value for path, value in written),
            ),
        )

    def _differences(
        self, step: ToolStep | ForEachStep, entry: RecordEntry, item: object
    ) -> list[str]:
        """Say what this step would have sent otherwise than the run did."""
        told: list[str] = []
        for path, value in _written(step):
            if is_ask_slot(value):
                continue
            sent = arg_at(entry.call.args, path)
            roots = _roots(value)
            if not roots:
                if value != sent and self._is_of_its_day(sent, entry):
                    told.append(
                        f"{path} would always be {value!r}, but the run sent {sent!r}: it changes "
                        "per run, so put it in vary"
                    )
                continue
            if roots & _NOT_ON_RECORD or ("item" in roots and item is _UNKNOWN):
                continue
            would = self._resolved(value, item)
            if would is _UNKNOWN or _says(would) == _says(sent):
                continue
            told.append(
                would.message
                if isinstance(would, PlaceholderError)
                else f"{path} would be {would!r}, but the run sent {sent!r}"
                + (". Ask for the part that belongs there" if _says(sent) in _says(would) else "")
            )
        return told

    def _resolved(self, value: object, item: object = _UNKNOWN) -> object:
        """Return what a value would have been in this run; _UNKNOWN when the record was cut."""
        context = RunContext(
            user=self.user, now=self.run.started, trigger={}, steps=self.steps, item=item
        )
        reads = {
            token.group("path").removeprefix(".").partition(".")[0]
            for token in placeholder_tokens(value)
            if token.group("root") == "steps"
        }
        if any(self.steps.get(each, StepResult(value=None)).value is _UNKNOWN for each in reads):
            return _UNKNOWN
        try:
            would = resolve_value(value, context)
        except PlaceholderError as missing:
            return _UNKNOWN if reads & self.cut else missing
        return _UNKNOWN if RECORD_CUT_MARKER in _says(would) else would

    def _read(self, step: ToolStep | ForEachStep, value: object) -> object:
        """Return what a when or a for_each named in this run; None once it is refused."""
        if not isinstance(value, str) or _roots(value) & _NOT_ON_RECORD:
            return _UNKNOWN
        found = self._resolved(value)
        if isinstance(found, PlaceholderError):
            self._refuse(step, found.message)
            return _UNKNOWN
        return found

    def _is_of_its_day(self, sent: object, entry: RecordEntry) -> bool:
        """Whether a value belongs to its run: a date, or something an earlier call returned."""
        if not isinstance(sent, str) or len(sent) < _TELLING_CHARS:
            return False
        if _A_DATE.search(sent):
            return True
        earlier = self.run.entries[: self.run.entries.index(entry)]
        return not _holds(self.run.words, sent) and any(
            _holds(before.result, sent) for before in earlier
        )

    def _refuse(self, step: ToolStep | ForEachStep, problem: str) -> None:
        self.issues.append(
            PlaybookIssue(
                kind=PlaybookRefusal.RUN_NOT_COVERED,
                where=step.label,
                problem=f"{self.run.name}: {problem}",
            )
        )


def _written(step: ToolStep | ForEachStep) -> list[tuple[str, object]]:
    """Return every value a step sends, by its path in the args of the tool that really runs."""
    return list(_leaves(unwrap_execute_call(step.tool, step.args)[1]))


def _leaves(value: object, path: str = "") -> Iterator[tuple[str, object]]:
    if isinstance(value, Mapping) and value and not is_ask_slot(value) and not is_time_slot(value):
        for key, item in value.items():
            yield from _leaves(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list) and value:
        for index, item in enumerate(value):
            yield from _leaves(item, f"{path}.{index}")
    else:
        yield path, value


def _holds(result: object, sent: str) -> bool:
    """Whether a value in a result says this; a plain word only where it stands as one."""
    if isinstance(result, Mapping):
        return any(_holds(each, sent) for each in result.values())
    if isinstance(result, list):
        return any(_holds(each, sent) for each in result)
    if sent.isalpha():
        return re.search(rf"\b{sent}\b", str(result)) is not None
    return sent in str(result)


def _roots(value: object) -> set[str]:
    return {token.group("root") for token in placeholder_tokens(value)}


def _says(value: object) -> str:
    """Return a value as a call spells it: a number and its text are the same thing sent."""
    return "" if value in (None, NOTHING_THERE) else str(value).strip()


def _may_be_cut(entry: RecordEntry) -> bool:
    digest = entry.call.result_digest
    return RECORD_CUT_MARKER in digest or len(digest) > _FULL_RESULT_CHARS
