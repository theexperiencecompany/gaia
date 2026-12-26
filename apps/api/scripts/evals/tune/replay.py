"""Replay moments against OpenAI, judge what the model did, and keep both so no answer is bought twice."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from .moments import Action, Body, Moment, actions_of
from .slots import Change, changed

_URL = "https://api.openai.com/v1/responses"
JUDGE_MODEL = "gpt-6-luna"
#: USD per token of the worker's model: fresh, cached, written, out (30-minute cache).
_PRICE = (0.10e-6, 0.01e-6, 0.125e-6, 0.50e-6)
_THREAD_SHOWN = 7_000
_ATTEMPTS = 4

_JUDGE = """You grade ONE step of an AI worker that acts for a user through tools. A previous run of the same job passed; you see what it did from this point.

Grade the CANDIDATE STEP, never its style:
- right: it moves the job forward at least as well as the earlier run did here. Doing more of the remaining work at once is right. Different wording, a different equally good tool, or extra care that the user would want is right.
- slow: harmless, but it spends a step the job did not need: looking up what is already in the thread, loading a tool that is already available, planning a trivial job, or only announcing.
- wrong: it would give the user a worse result: acts on the wrong thing, invents a fact, skips something they asked for, ends with work left or before knowing the outcome, asks the user what it could find out, or does something they did not ask for.
When it repeats what the earlier run did, it is right. A lookup with another range, limit, field list or phrasing is right unless it would clearly miss what they asked for. Tools read times without an offset in the user's own timezone. If you are unsure between two grades, give the better one."""


class Verdict(StrEnum):
    RIGHT = "right"
    SLOW = "slow"
    WRONG = "wrong"


class Grade(BaseModel):
    """The judge's answer: the reason first, so the verdict follows from it."""

    reason: str
    verdict: Verdict


@dataclass(frozen=True)
class Played:
    """What the model did at one moment, and how it was graded."""

    moment: Moment
    actions: tuple[Action, ...]
    grade: Grade
    #: The share of what the earlier run still had to do that this one step covers.
    covered: float


@dataclass
class Lab:
    """One budget, one cache of replies and verdicts, one HTTP client."""

    client: httpx.AsyncClient
    folder: Path
    max_usd: float
    spent: float = 0.0
    _known: dict[str, Any] = field(default_factory=dict)
    _gate: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(16))

    def __post_init__(self) -> None:
        self._log = self.folder / "answers.jsonl"
        if self._log.exists():
            for line in self._log.read_text().splitlines():
                self._known.update([json.loads(line)])

    async def play(self, moments: Sequence[Moment], change: Change, turn: int = 0) -> list[Played]:
        """Replay moments with a change; turn tells repeats of the same request apart."""
        # The first alone writes the shared opening to OpenAI's cache; the others read it.
        first = [await self._one(moment, change, turn) for moment in moments[:1]]
        return first + list(
            await asyncio.gather(*(self._one(moment, change, turn) for moment in moments[1:]))
        )

    async def ask(self, body: Body, turn: int = 0) -> dict[str, Any]:
        """Send a request once, whole; the same request and turn is answered from the log after that."""
        sent = {k: v for k, v in body.items() if k not in {"stream", "stream_options"}}
        key = hashlib.sha256(f"{turn}{json.dumps(sent, sort_keys=True)}".encode()).hexdigest()[:24]
        if key in self._known:
            return self._known[key]
        async with self._gate:
            if self.spent >= self.max_usd:
                raise RuntimeError(f"budget reached: ${self.spent:.2f} of ${self.max_usd:.2f}")
            reply = await self._post(sent)
        usage = reply["usage"]
        details = usage["input_tokens_details"]
        cached, written = details.get("cached_tokens", 0), details.get("cache_write_tokens", 0)
        counts = (usage["input_tokens"] - cached - written, cached, written, usage["output_tokens"])
        self.spent += sum(n * price for n, price in zip(counts, _PRICE, strict=True))
        kept = {"output": reply["output"], "usage": usage}
        self._known[key] = kept
        with self._log.open("a") as log:
            log.write(json.dumps([key, kept]) + "\n")
        return kept

    async def _post(self, body: Body) -> dict[str, Any]:
        for attempt in range(_ATTEMPTS):
            response = await self.client.post(_URL, json=body)
            if response.status_code == httpx.codes.OK:
                return response.json()
            if response.status_code not in {429, 500, 502, 503} or attempt == _ATTEMPTS - 1:
                raise RuntimeError(f"{response.status_code}: {response.text[:300]}")
            await asyncio.sleep(2**attempt)
        raise AssertionError("unreachable")

    async def _one(self, moment: Moment, change: Change, turn: int) -> Played:
        reply = await self.ask(changed(moment.body, change), turn)
        actions = actions_of(reply["output"])
        return Played(moment, actions, await self.grade(moment, actions), _covered(moment, actions))

    async def grade(self, moment: Moment, actions: Sequence[Action]) -> Grade:
        """Grade a step against the run that passed; the step that run took itself needs no judge."""
        if tuple(actions) == moment.chosen:
            return Grade(reason="what the passing run did", verdict=Verdict.RIGHT)
        seen = json.dumps(moment.body["input"][2:])[-_THREAD_SHOWN:]
        case = "\n\n".join(
            (
                f"THE USER ASKED:\n{moment.request}",
                f"THE THREAD SO FAR (its end):\n{seen}",
                "WHAT THE PASSING RUN DID FROM HERE:\n" + _listed(moment.rest),
                f"WHAT THE USER WAS TOLD AT THE END:\n{moment.answer[:900]}",
                "CANDIDATE STEP:\n" + (_listed(actions) or "(nothing)"),
            )
        )
        schema = Grade.model_json_schema() | {"additionalProperties": False}
        reply = await self.ask(
            {
                "model": JUDGE_MODEL,
                "store": False,
                "reasoning": {"effort": "low"},
                "input": [
                    {"role": "system", "content": _JUDGE},
                    {"role": "user", "content": case},
                ],
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "grade",
                        "strict": True,
                        "schema": schema,
                    }
                },
            }
        )
        (said,) = [action for action in actions_of(reply["output"]) if action.name == "say"]
        return Grade.model_validate_json(said.args)


def _listed(actions: Sequence[Action]) -> str:
    return "\n".join(f"- {action}" for action in actions)


def _covered(moment: Moment, actions: Sequence[Action]) -> float:
    left = [action.name for action in moment.rest]
    done = 0
    for action in actions:
        if action.name in left:
            left.remove(action.name)
            done += 1
    return done / len(moment.rest)
