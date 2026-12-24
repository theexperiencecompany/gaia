"""Picks over real runs' records, built and checked into playbooks the way the learner does it.

Each case is a set of picks made over one prod or local run between September and November 2026
(anonymised), with the refusals it gets. A change that refuses a set of picks that held fails here.
"""

import asyncio
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import AsyncMock, patch

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, ConfigDict
import pytest

from app.agents.tools.execute.execute_tool import execute
from app.constants.agents import PLAYBOOK_UNPICKABLE_TOOLS
from app.constants.execute import EXECUTE_TOOL_NAME
from app.models.playbook_models import PlaybookRefusal
from app.models.workflow_execution_models import RecordedCall
from app.services.workflow.playbook import parser
from app.services.workflow.playbook.parser import PlaybookIssue, validate_playbook
from app.services.workflow.playbook.record import (
    PlaybookPick,
    RecordEntry,
    build_playbook,
    record_entries,
)

CORPUS_DIR = Path(__file__).resolve().parents[3] / "fixtures" / "playbook_writes"


class CorpusPicks(BaseModel):
    """One set of picks over the first record_len calls of its run."""

    model_config = ConfigDict(extra="forbid")

    record_len: int
    description: str
    picks: list[PlaybookPick]
    refusals: list[PlaybookRefusal]


class CorpusRun(BaseModel):
    """One run's pickable calls in order, and the picks made over them."""

    model_config = ConfigDict(extra="forbid")

    run: str
    record: list[RecordedCall]
    attempts: list[CorpusPicks]


CORPUS = [
    CorpusRun.model_validate_json(path.read_text()) for path in sorted(CORPUS_DIR.glob("*.json"))
]
CASES = [
    pytest.param(run, picks, id=f"{run.run}@{n}")
    for run in CORPUS
    for n, picks in enumerate(run.attempts)
]


@dataclass(frozen=True, slots=True)
class _Registry:
    tools: dict[str, BaseTool]

    def get_tool_dict(self) -> dict[str, BaseTool]:
        return self.tools


def _as_recorded(record: Sequence[RecordEntry]) -> dict[str, BaseTool]:
    """Return one tool per recorded name, taking exactly the args it was called with."""
    args: defaultdict[str, set[str]] = defaultdict(set)
    for entry in record:
        args[entry.call.tool_name] |= set(entry.call.args)
    tools: dict[str, BaseTool] = {name: _tool(name, names) for name, names in args.items()}
    tools[EXECUTE_TOOL_NAME] = execute
    return tools


def _tool(name: str, arg_names: set[str]) -> BaseTool:
    async def run(**_: object) -> str:
        raise RuntimeError(f"{name} is a corpus stand-in and never runs")

    schema = {"type": "object", "properties": {arg: {} for arg in sorted(arg_names)}}
    return StructuredTool.from_function(
        coroutine=run, name=name, description=f"{name}, as recorded.", args_schema=schema
    )


async def _issues(run: CorpusRun, chosen: CorpusPicks) -> list[PlaybookIssue]:
    record = record_entries(run.record[: chosen.record_len], PLAYBOOK_UNPICKABLE_TOOLS)
    built = build_playbook(chosen.description, chosen.picks, record)
    if built.body is None:
        return built.issues
    registry = _Registry(_as_recorded(record))
    with patch.object(parser, "get_tool_registry", AsyncMock(return_value=registry)):
        return (await validate_playbook(built.body, built.sources)).issues


@pytest.mark.parametrize(("run", "chosen"), CASES)
def test_picks_over_a_real_run_get_the_verdict_they_got(
    run: CorpusRun, chosen: CorpusPicks
) -> None:
    refused = {issue.kind for issue in asyncio.run(_issues(run, chosen))}
    assert refused == set(chosen.refusals)


def test_the_corpus_is_there() -> None:
    assert len(CASES) == 225
