"""What a real-model run of the scenario matrix (mise eval:browser) leaves in its output directory.

Each scenario's chat, as the bot showed it, goes to <scenario>.jsonl, and one
line per scenario to index.jsonl: its name, what was expected, what happened,
whether it passed, how long it took and what its model calls cost. index.md is
the same index as a table, rewritten after every scenario, so a run cut short
still reads.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re

from sqlalchemy import func, select

from app.db.tables.usage import LLMCallRow
from tests.integration.real.browser._stack.stack import BrowserStack
from tests.integration.real.browser._stack.transcript import Transcript

INDEX_JSONL = "index.jsonl"
INDEX_MD = "index.md"
_PASSED = "as expected"
_COLUMNS = ("scenario", "expected", "actual", "passed", "seconds", "cost_usd")


@dataclass(frozen=True)
class ScenarioOutcome:
    """One scenario's row of the index."""

    scenario: str
    expected: str
    #: What happened instead, the failed check's message; "as expected" when it passed.
    actual: str
    passed: bool
    seconds: float
    cost_usd: float
    #: The same spend by the model lane that made it: comms, the executor, the browser's own (Jev).
    cost_by_agent: dict[str, float]


def outcome(
    name: str, expected: str, failure: str | None, seconds: float, cost: dict[str, float]
) -> ScenarioOutcome:
    return ScenarioOutcome(
        scenario=name,
        expected=expected,
        actual=_PASSED if failure is None else failure,
        passed=failure is None,
        seconds=round(seconds, 1),
        cost_usd=round(sum(cost.values()), 4),
        cost_by_agent={agent: round(spent, 4) for agent, spent in sorted(cost.items())},
    )


async def model_cost(stack: BrowserStack, user_id: str) -> dict[str, float]:
    """Sum what the user's model calls cost, as the API metered them, by the lane that made each."""
    if stack.engine is None:
        raise RuntimeError("the stack's Postgres engine is made when it starts")
    statement = (
        select(LLMCallRow.agent_name, func.sum(LLMCallRow.cost_usd))
        .where(LLMCallRow.user_id == user_id)
        .group_by(LLMCallRow.agent_name)
    )
    async with stack.engine.connect() as connection:
        totals = (await connection.execute(statement)).all()
    return {str(agent): float(cost) for agent, cost in totals}


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def record(out: Path, row: ScenarioOutcome, chat: Transcript) -> None:
    """Write the scenario's chat and add its row to the index."""
    out.mkdir(parents=True, exist_ok=True)
    with (out / f"{_slug(row.scenario)}.jsonl").open("w") as transcript:
        for delivery in chat.deliveries:
            transcript.write(json.dumps({"text": delivery.text, "photo": delivery.photo}) + "\n")
    with (out / INDEX_JSONL).open("a") as index:
        index.write(json.dumps(asdict(row)) + "\n")
    rows = [json.loads(line) for line in (out / INDEX_JSONL).read_text().splitlines()]
    table = [
        "| " + " | ".join(_COLUMNS) + " |",
        "|" + "---|" * len(_COLUMNS),
        *(
            "| "
            + " | ".join(str(r[c]).replace("|", "\\|").replace("\n", " ") for c in _COLUMNS)
            + " |"
            for r in rows
        ),
    ]
    (out / INDEX_MD).write_text("\n".join(table) + "\n")
