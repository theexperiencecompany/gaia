"""What one comms attempt still owes: the user messages and finished results it was given that nothing has closed yet.

The conversation runner opens a ledger per attempt under the run's comms_run key. A message
closes only when a tool names it: answered, react, stay_silent or call_executor; or, when it is
the only one open, when the run ends on words. Each records its closure here; the step drains
closures and settles replies from them. A result closes when the reply that settles it has
words, or by stay_silent: no other call may leave the user unaware that their work ended.
A run without that key (every run the runner did not start) has no ledger and closes nothing; nor
does a run given no message (a workflow fire's turn), whose work answers what woke it.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ToolException

from app.models.agent_config import AgentConfigurable, agent_configurable


class Closing(StrEnum):
    """How a message was closed."""

    ANSWERED = "answered"
    REACTED = "reacted"
    SILENT = "silent"
    HANDED = "handed"


@dataclass(frozen=True)
class Closure:
    """Messages one tool call closed, by log seq; a reaction also names the messages it lands on."""

    how: Closing
    seqs: tuple[int, ...]
    emoji: str | None = None
    # A reaction may land on a message a hand-off already closed: it acknowledges, closing nothing more.
    reacted: tuple[int, ...] = ()


class NotOpenError(ToolException):
    """A tool named a message this run was not given, or one already closed; the model names again."""


@dataclass
class _Ledger:
    # Log seq -> message id, for every message given to the run.
    given: dict[int, str] = field(default_factory=dict)
    # Seqs given and not closed yet.
    open: set[int] = field(default_factory=set)
    # Closed since the step last drained: one model step may close a message twice (react + hand-off).
    closed: list[Closure] = field(default_factory=list)
    # Paths the model attached to its reply since the step last settled one.
    attached: list[str] = field(default_factory=list)
    # Seqs of the finished results given that the model has not chosen to keep silent about.
    results: set[int] = field(default_factory=set)


# In-process like the attempt feed: the attempt and its graph run share one event loop.
_LEDGERS: dict[str, _Ledger] = {}


def open_ledger(run_id: str, messages: Mapping[int, str], results: Iterable[int] = ()) -> None:
    """Start the attempt's ledger owing messages, log seq -> message id, and the results at these seqs."""
    _LEDGERS[run_id] = _Ledger(given=dict(messages), open=set(messages), results=set(results))


def owe(run_id: str, messages: Mapping[int, str], results: Iterable[int] = ()) -> None:
    """Add messages and results handed to the running attempt."""
    ledger = _LEDGERS[run_id]
    ledger.given.update(messages)
    ledger.open.update(messages)
    ledger.results.update(results)


def close_ledger(run_id: str) -> None:
    """Drop the attempt's ledger once its run ends; a no-op when it is already gone."""
    _LEDGERS.pop(run_id, None)


def drain(run_id: str) -> list[Closure]:
    """Return the closures recorded since the last drain."""
    ledger = _LEDGERS[run_id]
    closed = list(ledger.closed)
    ledger.closed.clear()
    return closed


def peek_attached(run_id: str) -> tuple[str, ...]:
    """Return the paths attached since the last clear, without clearing; none when the ledger is gone."""
    ledger = _LEDGERS.get(run_id)
    return () if ledger is None else tuple(dict.fromkeys(ledger.attached))


def clear_attached(run_id: str) -> None:
    """Drop the attached paths once the settle that carries them is persisted."""
    ledger = _LEDGERS.get(run_id)
    if ledger is not None:
        ledger.attached.clear()


def still_open(run_id: str) -> dict[int, str]:
    """Return the messages the attempt still owes, log seq -> message id, in seq order."""
    ledger = _LEDGERS[run_id]
    return {seq: ledger.given[seq] for seq in sorted(ledger.open)}


def owed_results(run_id: str) -> frozenset[int]:
    """Return the seqs of the results given that the user must hear of in words."""
    return frozenset(_LEDGERS[run_id].results)


def has_open_work(config: RunnableConfig) -> bool:
    """Return whether this run still owes an unanswered user message or an untold finished result."""
    ledger = _run_ledger(config)
    return ledger is not None and bool(ledger.open or ledger.results)


def keep_silent(config: RunnableConfig) -> None:
    """Record that the model chose to say nothing about the results it was given so far."""
    ledger = _run_ledger(config)
    if ledger is not None:
        ledger.results.clear()


def answer_sole(run_id: str) -> bool:
    """Close the run's one open message as answered; False when none or several are open."""
    ledger = _LEDGERS[run_id]
    if len(ledger.open) != 1:
        return False
    ledger.closed.append(Closure(how=Closing.ANSWERED, seqs=tuple(ledger.open)))
    ledger.open.clear()
    return True


def sole_open_seqs(config: RunnableConfig) -> list[int]:
    """Return the sole open message seq when at most one message is open; empty otherwise."""
    ledger = _ledger_of(config)
    if ledger is None or len(ledger.open) != 1:
        return []
    return list(ledger.open)


def named(config: RunnableConfig, seqs: Sequence[int]) -> tuple[str, ...] | None:
    """Return the message ids of seqs, all still open on the run's ledger; None for a run given no message."""
    ledger = _ledger_of(config)
    return None if ledger is None else _checked(ledger, seqs)


def close(
    config: RunnableConfig, how: Closing, seqs: Sequence[int], emoji: str | None = None
) -> tuple[str, ...] | None:
    """Close seqs on the run's ledger and return their message ids; None for a run given no message."""
    ledger = _ledger_of(config)
    if ledger is None:
        return None
    named = tuple(dict.fromkeys(seqs))
    if how is Closing.REACTED and named and all(seq in ledger.given for seq in named):
        closing = tuple(seq for seq in named if seq in ledger.open)
        ledger.open.difference_update(closing)
        ledger.closed.append(Closure(how=how, seqs=closing, emoji=emoji, reacted=named))
        return tuple(ledger.given[seq] for seq in named)
    ids = _checked(ledger, named)
    ledger.open.difference_update(named)
    ledger.closed.append(Closure(how=how, seqs=named))
    return ids


def attach_files(config: RunnableConfig, paths: Sequence[str]) -> None:
    """Record files the model attached to its reply, with or without a message open; a run the runner did not start has no reply to carry them."""
    ledger = _run_ledger(config)
    if ledger is None:
        raise NotOpenError("there is no reply to attach files to in this run")
    ledger.attached.extend(paths)


def _run_ledger(config: RunnableConfig) -> _Ledger | None:
    """Return the attempt's ledger; None for a run the conversation runner did not start."""
    configurable: AgentConfigurable = agent_configurable(config)
    run_id = configurable.get("comms_run")
    return _LEDGERS.get(run_id) if run_id is not None else None


def _ledger_of(config: RunnableConfig) -> _Ledger | None:
    """Return the ledger whose messages the run names; None when it has none or was given none to name."""
    ledger = _run_ledger(config)
    return ledger if ledger is not None and ledger.given else None


def _checked(ledger: _Ledger, seqs: Sequence[int]) -> tuple[str, ...]:
    """Return the ids of seqs; each must be open, or closed by a call of the same model step."""
    closing = tuple(dict.fromkeys(seqs))
    just_closed = {seq for closure in ledger.closed for seq in closure.seqs}
    unknown = [seq for seq in closing if seq not in ledger.open | just_closed]
    if not closing or unknown:
        open_now = ", ".join(f"#{seq}" for seq in sorted(ledger.open)) or "none"
        raise NotOpenError(
            f"name messages still open in this conversation (open now: {open_now}); "
            f"not open: {', '.join(f'#{seq}' for seq in unknown) or 'no ids given'}"
        )
    return tuple(ledger.given[seq] for seq in closing)
