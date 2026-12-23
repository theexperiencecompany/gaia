"""Capture prod write_playbook attempts as an anonymised CI corpus, replayed through the pick flow.

Two steps, so prod is only ever read::

    # in the prod backend container: a read-only find, written to a gzip file
    python -m scripts.playbook_corpus export --since 2026-09-01 --out /tmp/writes.json.gz

    # locally, after copying the file out: anonymise, translate, replay, write fixtures
    cd apps/api
    uv run --group backend python -m scripts.playbook_corpus build --source /tmp/writes.json.gz

build replaces the prod fixtures in tests/fixtures/playbook_writes/ (drive runs
stay) and prints the verdict counts. Review the diff before committing it: every
fixture's expected verdict is what the pick flow does today, and the corpus test
holds it there.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from datetime import UTC, datetime
import gzip
import json
from pathlib import Path
import sys

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.config.oauth_config import OAUTH_INTEGRATIONS
from app.db.postgresql import run_with_postgres
from app.db.repositories.task_runs import task_run_repository
from app.models.workflow_execution_models import RecordedCall
from app.utils.json_args import decode_json_container

from .anonymise import Anonymiser
from .fixture import (
    AUTHOR_CHOICE_REFUSALS,
    CORPUS_DIR,
    CorpusAttempt,
    CorpusRun,
    OldOutcome,
    Origin,
    Verdict,
)
from .replay import entries, replay
from .translate import translate

WRITE_TOOL = "write_playbook"


class _ExportedRun(BaseModel):
    """One execution as export writes it."""

    model_config = ConfigDict(extra="ignore")

    execution_id: str
    started_at: datetime
    trigger_type: str = "manual"
    trace: list[RecordedCall] = Field(default_factory=list)


class _WriteAnswer(BaseModel):
    model_config = ConfigDict(extra="ignore")

    success: bool = False


_EXPORTED_RUNS = TypeAdapter(list[_ExportedRun])


async def export(since: datetime, out: Path) -> int:
    """Read every execution since `since` whose trace holds a write; a read only, never a write."""
    found = await task_run_repository.calling_since(WRITE_TOOL, since)
    runs = [
        _ExportedRun(
            execution_id=run.id,
            started_at=run.started_at,
            trigger_type=run.cause.value,
            trace=run.trace,
        )
        for run in found
    ]
    await asyncio.to_thread(out.write_bytes, gzip.compress(_EXPORTED_RUNS.dump_json(runs)))
    return len(runs)


def build(source: Path) -> Counter[str]:
    """Anonymise and translate every exported run, replay each attempt, write the fixtures."""
    with gzip.open(source, "rb") as handle:
        runs = _EXPORTED_RUNS.validate_json(handle.read())
    names = {call.tool_name for run in runs for call in run.trace}
    integration_ids = {integration.id for integration in OAUTH_INTEGRATIONS}
    anonymiser = Anonymiser.fresh(kept=names | integration_ids | _step_ids(runs))
    tally: Counter[str] = Counter()
    # Always the corpus directory, never a path from the command line: build deletes what is there.
    out = CORPUS_DIR
    out.mkdir(parents=True, exist_ok=True)
    for path in out.glob("*.json"):
        if CorpusRun.model_validate_json(path.read_text()).origin is Origin.PROD:
            path.unlink()
    for run in sorted(runs, key=lambda item: item.started_at):
        fixture = asyncio.run(_fixture(run, anonymiser))
        for attempt in fixture.attempts:
            tally[_tally_key(attempt)] += 1
        (out / f"{fixture.run}.json").write_text(
            fixture.model_dump_json(indent=1, exclude_defaults=True) + "\n"
        )
    return tally


class _StepId(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: object = None
    steps: object = None


def _step_ids(runs: list[_ExportedRun]) -> set[str]:
    """The ids authors gave their steps: labels a $steps token names, kept so both still agree."""
    found: set[str] = set()
    pending = [
        decode_json_container(call.args.get("steps"))
        for run in runs
        for call in run.trace
        if call.tool_name == WRITE_TOOL
    ]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, dict):
            step = _StepId.model_validate(node)
            if isinstance(step.id, str):
                found.add(step.id)
            pending.append(step.steps)
    return found


async def _fixture(run: _ExportedRun, anonymiser: Anonymiser) -> CorpusRun:
    trace = [anonymiser.call(call) for call in run.trace]
    pickable = [entry.call for entry in entries(trace, len(trace))]
    attempts: list[CorpusAttempt] = []
    for position, call in enumerate(trace):
        if call.tool_name != WRITE_TOOL:
            continue
        before = trace[:position]
        record_len = len(entries(before, len(before)))
        record = entries(pickable, record_len)
        translation = translate(call.args, record, frozenset())
        old = OldOutcome.ACCEPTED if _accepted(call) else OldOutcome.REFUSED
        written = {key: decode_json_container(value) for key, value in call.args.items()}
        if translation.unmappable is not None:
            attempts.append(
                CorpusAttempt(
                    position=position,
                    record_len=record_len,
                    written=written,
                    old_outcome=old,
                    unmappable=translation.unmappable,
                    unmappable_detail=translation.detail,
                    expected=Verdict.UNMAPPABLE,
                )
            )
            continue
        outcome = await replay(
            str(call.args.get("description") or ""),
            translation.picks,
            record,
        )
        attempts.append(
            CorpusAttempt(
                position=position,
                record_len=record_len,
                written=written,
                old_outcome=old,
                picks=translation.picks,
                dropped=translation.dropped,
                expected=Verdict.REFUSED if outcome.issues else Verdict.ACCEPTED,
                refusals=outcome.refusals,
            )
        )
    return CorpusRun(
        run=anonymiser.name_of_run(run.execution_id),
        captured_from=run.started_at.date(),
        trigger_type=run.trigger_type,
        record=_needed(pickable, attempts),
        attempts=attempts,
    )


def _needed(pickable: list[RecordedCall], attempts: list[CorpusAttempt]) -> list[RecordedCall]:
    """The record, with args and results kept only on calls some attempt picked."""
    picked = {pick.call for attempt in attempts for pick in attempt.picks or []}
    longest = max((attempt.record_len for attempt in attempts), default=0)
    return [
        entry.call if entry.call_id in picked else RecordedCall(tool_name=entry.call.tool_name)
        for entry in entries(pickable, longest)
    ]


def _accepted(call: RecordedCall) -> bool:
    try:
        return _WriteAnswer.model_validate_json(call.result_digest).success
    except ValueError:
        return False


def _tally_key(attempt: CorpusAttempt) -> str:
    if attempt.expected is Verdict.UNMAPPABLE and attempt.unmappable is not None:
        return f"unmappable:{attempt.unmappable.value}"
    if attempt.expected is Verdict.REFUSED:
        kinds = ",".join(kind.value for kind in attempt.refusals)
        choice = all(kind in AUTHOR_CHOICE_REFUSALS for kind in attempt.refusals)
        return f"refused:{kinds}{'' if choice else ' (NOT AN AUTHOR CHOICE)'}"
    return attempt.expected.value


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.playbook_corpus")
    commands = parser.add_subparsers(dest="command", required=True)
    exporting = commands.add_parser("export", help="read prod (find only) into a gzip file")
    exporting.add_argument("--since", required=True, type=datetime.fromisoformat)
    exporting.add_argument("--out", required=True, type=Path)
    building = commands.add_parser("build", help="anonymise, replay and write the fixtures")
    building.add_argument("--source", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.command == "export":
        since = args.since if args.since.tzinfo else args.since.replace(tzinfo=UTC)
        exported = asyncio.run(run_with_postgres(export(since, args.out)))
        print(f"exported {exported} runs to {args.out}")
        return 0
    tally = build(args.source)
    print(json.dumps(dict(sorted(tally.items(), key=lambda item: -item[1])), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
