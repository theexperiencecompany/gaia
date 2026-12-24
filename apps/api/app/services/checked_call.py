"""Ask the model for a structured answer, check it in code, and ask again until it passes.

An answer that is unreadable or fails its check goes back to the model with every problem named,
up to the call's attempts. When the last one still fails the call raises CheckedCallExhausted, so
its run fails and is tried again. Code never writes the answer. A salvage only ever keeps an answer
the model already wrote.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Generic, TypeVar, cast

from pydantic import BaseModel, ValidationError
from pydantic_core import ErrorDetails

from app.agents.llm.client import StructuredCallOptions, ainvoke_structured, metered_config
from app.agents.llm.exceptions import MalformedStructuredOutputError
from app.agents.llm.schema_caps import not_holdable
from shared.py.wide_events import log

S = TypeVar("S", bound=BaseModel)
R = TypeVar("R")

#: The provider holds every checked answer to its schema, so no weaker model can drop a field.
_SCHEMA_HELD = StructuredCallOptions(schema_held=True)
#: What a retry is shown of a reply that came back with nothing readable.
_NO_READABLE_REPLY = "(no readable reply)"


class CheckedCallExhausted(Exception):
    """A checked call failed its last attempt: the run fails, to be tried again."""

    def __init__(self, message: str, *, call: str) -> None:
        super().__init__(message)
        self.call = call


@dataclass(frozen=True)
class Rejected(Generic[S]):
    """An answer its check turned back: every problem, what the retry is told, and what holds of it."""

    problems: list[str]
    note: str
    #: What holds of the answer, which a salvage keeps; None when the salvage needs none.
    kept: S | None = None


@dataclass(frozen=True)
class CheckedCall(Generic[S, R]):
    """One checked structured call: what it asks for, how its answer is checked, how it is salvaged.

    area and name say whose call it is on its log events and name its wide-event fields
    (<area>_<name>); unreadable writes the retry's note for a reply that is no whole answer,
    from its problems and the reply.
    """

    area: str
    name: str
    schema: type[S]
    label: str
    attempts: int
    check: Callable[[S], Awaitable[R | Rejected[S]]]
    unreadable: Callable[[list[str], str], str]
    #: Builds the result in code from what holds; None when only the model may answer.
    salvage: Callable[[S | None], R] | None

    def __post_init__(self) -> None:
        """Refuse a schema the provider would refuse, so a test that fakes the model finds it too."""
        if loose := not_holdable(self.schema.model_json_schema()):
            raise ValueError(f"{self.schema.__name__} cannot be held: {'; '.join(loose)}")

    @property
    def fields(self) -> str:
        """Name its fields on the wide event."""
        return f"{self.area}_{self.name}"


def unreadable_problems(exc: MalformedStructuredOutputError) -> list[str]:
    """Name each field the reply got wrong, never its text; a reply with no answer at all, why."""
    cause = exc.__cause__
    if not isinstance(cause, ValidationError):
        return [exc.reason]
    errors: list[ErrorDetails] = cause.errors()
    return [f"{error['loc'][0]}: {error['msg']}" for error in errors]


@dataclass(frozen=True)
class _Unreadable:
    """A reply that was no whole answer: what it got wrong, and what came back."""

    problems: list[str]
    reply: str


async def _asked(user_id: str, prompt: str, call: CheckedCall[S, R]) -> S | _Unreadable:
    try:
        return await ainvoke_structured(
            call.schema,
            prompt,
            label=call.label,
            config=metered_config(user_id),
            options=_SCHEMA_HELD,
        )
    except MalformedStructuredOutputError as exc:
        return _Unreadable(unreadable_problems(exc), exc.llm_output or _NO_READABLE_REPLY)


async def checked_structured_call(user_id: str, prompt: str, call: CheckedCall[S, R]) -> R:
    """Ask, check and ask again with the problems named; past the last attempt, salvage or raise.

    Metered as GAIA's own work, never charged to the user's allowance.
    """
    note = ""
    rejections: list[str] = []
    # Unmutated: every attempt sets it, and there is always one.
    kept: S | None = None  # pragma: no mutate
    for attempt in range(1, call.attempts + 1):
        answer = await _asked(user_id, f"{prompt}\n\n{note}" if note else prompt, call)
        if isinstance(answer, _Unreadable):
            # Logged by field, out of the except: the error's own text quotes the user's data.
            log.warning(
                "checked_call.unreadable", area=call.area, call=call.name, problems=answer.problems
            )
            rejections.append("; ".join(answer.problems))
            note, kept = call.unreadable(answer.problems, answer.reply), None
            continue
        checked = await call.check(answer)
        if not isinstance(checked, Rejected):
            log.set_ns(call.fields, attempts=attempt, salvaged=False, rejections=rejections)
            return checked
        log.warning(
            "checked_call.rejected", area=call.area, call=call.name, problems=checked.problems
        )
        rejections.append("; ".join(checked.problems))
        note, kept = checked.note, cast("S | None", checked.kept)
    if call.salvage is None:
        log.set_ns(call.fields, attempts=call.attempts, rejections=rejections)
        raise CheckedCallExhausted(
            f"the {call.area}'s {call.name} failed its check {call.attempts} times", call=call.name
        )
    log.set_ns(call.fields, attempts=call.attempts, salvaged=True, rejections=rejections)
    log.warning("checked_call.salvaged", area=call.area, call=call.name, problems=rejections[-1])
    return call.salvage(kept)
