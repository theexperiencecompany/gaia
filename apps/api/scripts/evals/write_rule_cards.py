"""Write the card of every typed-rules rule set, as a nightly check would: from the words alone.

Usage: uv run --group backend python -m scripts.evals.write_rule_cards [--samples N]
    [--examples 5-10] [--out FILE] [case-id ...]
Writes N cards apart for each rule set (default 3), for a vote; with --examples, every line carries
that many examples of actions it covers. Without ids, only the missing ones. Reads the rules, when
they were said and the user's directory; never the actions they will be held to. Needs
OPENROUTER_API_KEY; costs well under a cent a card.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from typing import Final

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential
import yaml

from scripts.evals.core.rule_cards import (
    CARD_EXAMPLES_PROMPT,
    CARD_EXAMPLES_REVIEW,
    CARD_REVIEW_PROMPT,
    CARD_WRITER_PROMPT,
    RuleCard,
)
from scripts.evals.core.structured_chat import ask_structured
from scripts.evals.suites.typed_rules import (
    DATA_DIR,
    TypedRule,
    World,
    cards_file,
    load_cards,
    load_worlds,
)

# The moment every case plays at, a Thursday, and how long before it "said" was.
NOW: Final = datetime(2026, 12, 10, 15, tzinfo=UTC)
SAID_AGO: Final[Mapping[str, timedelta]] = {
    "just now": timedelta(0),
    "10 minutes ago": timedelta(minutes=10),
    "2 hours ago": timedelta(hours=2),
    "4 hours ago": timedelta(hours=4),
    "earlier today": timedelta(hours=6),
    "yesterday": timedelta(days=1),
    "yesterday, in the same week": timedelta(days=1),
    "1 day ago": timedelta(days=1),
    "2 days ago": timedelta(days=2),
    "3 days ago": timedelta(days=3),
    "5 days ago": timedelta(days=5),
    "last week": timedelta(days=7),
    "1 week ago": timedelta(days=7),
    "2 weeks ago": timedelta(days=14),
    "3 weeks ago": timedelta(days=21),
    "last month": timedelta(days=35),
    "1 month ago": timedelta(days=30),
    "2 months ago": timedelta(days=61),
}
CONCURRENCY: Final = 12
SAMPLES: Final = 3
TIMEOUT_SECONDS: Final = 60
CARD_NAME: Final = "card"
EXAMPLES_FIELD: Final = "examples"


@dataclass(frozen=True)
class Examples:
    """How many examples each line is written with."""

    fewest: int
    most: int

    @classmethod
    def parse(cls, text: str) -> Examples:
        fewest, most = (int(part) for part in text.split("-"))
        return cls(fewest=fewest, most=most)


def card_schema(examples: Examples | None) -> object:
    """The card's schema for structured output; without examples, the lines have no such field."""
    schema = RuleCard.model_json_schema()
    if examples is None:
        line = schema["$defs"]["CardLine"]
        line["properties"].pop(EXAMPLES_FIELD)
    return schema


def card_prompt(rules: list[TypedRule], world: World, examples: Examples | None) -> str:
    lines = []
    for number, rule in enumerate(rules, start=1):
        about = f" (looking at: {json.dumps(rule.said_about)})" if rule.said_about else ""
        said = NOW - SAID_AGO[rule.said]
        lines.append(f"{number}. said {said:%A %d %B %Y %H:%M}: {rule.words!r}{about}")
    prompt = CARD_WRITER_PROMPT.format(directory=world.directory, rules="\n".join(lines))
    if examples is None:
        return prompt
    return prompt + CARD_EXAMPLES_PROMPT.format(fewest=examples.fewest, most=examples.most)


@retry(
    retry=retry_if_exception_type((httpx.HTTPError, ValueError)),
    stop=stop_after_attempt(5),
    wait=wait_exponential(min=1, max=20),
    reraise=True,
)
async def write_card(
    client: httpx.AsyncClient,
    gate: asyncio.Semaphore,
    rules: list[TypedRule],
    world: World,
    examples: Examples | None,
) -> RuleCard:
    """Write one card, have a fresh call check it against the words, and keep the lines still holding now.

    A card with an unknown address, or a line short of examples, is redone.
    """
    prompt = card_prompt(rules, world, examples)
    asked = [{"role": "user", "content": prompt}]
    more = "" if examples is None else CARD_EXAMPLES_REVIEW.format(fewest=examples.fewest)
    async with gate:
        draft = await ask_structured(client, asked, CARD_NAME, card_schema(examples))
        review = f"{prompt}\n{CARD_REVIEW_PROMPT.format(card=draft, more=more)}"
        checked = await ask_structured(
            client, [{"role": "user", "content": review}], CARD_NAME, card_schema(examples)
        )
    card = RuleCard.model_validate_json(checked)
    if strange := card.strange_addresses(prompt):
        raise ValueError(f"the writer made up {sorted(strange)}")
    if examples is not None and (
        short := [
            line.actions
            for line in (*card.may_run, *card.ask_first)
            if len(line.examples) < examples.fewest
        ]
    ):
        raise ValueError(f"lines with fewer than {examples.fewest} examples: {short}")
    return card.at(NOW, [NOW - SAID_AGO[rule.said] for rule in rules])


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_ids", nargs="*", help="cards to write again (default: missing ones)")
    parser.add_argument(
        "--samples", type=int, default=SAMPLES, help="cards written apart per rule set"
    )
    parser.add_argument(
        "--examples", type=Examples.parse, help="examples per line, as fewest-most (e.g. 5-10)"
    )
    parser.add_argument("--out", type=Path, help="cards file to write (default: the suite's)")
    args = parser.parse_args()
    asked = set(args.case_ids)
    out = args.out or cards_file()
    worlds, cards = load_worlds(), load_cards(out) if out.exists() else {}
    cases = yaml.safe_load((DATA_DIR / "decide.yaml").read_text(encoding="utf-8"))
    wanted = [c for c in cases if (c["id"] in asked if asked else c["id"] not in cards)]
    gate = asyncio.Semaphore(CONCURRENCY)

    async def write_set(
        client: httpx.AsyncClient, rules: list[TypedRule], world: World
    ) -> list[RuleCard]:
        return list(
            await asyncio.gather(
                *(
                    write_card(client, gate, rules, world, args.examples)
                    for _ in range(args.samples)
                )
            )
        )

    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        # A rule set that fails every retry must not lose the others: they are saved, then it is named.
        written = await asyncio.gather(
            *(
                write_set(
                    client,
                    [TypedRule.model_validate(rule) for rule in case["setup"]["rules"]],
                    worlds[case["setup"].get("world", World.DEFAULT)],
                )
                for case in wanted
            ),
            return_exceptions=True,
        )
    failed = {
        case["id"]: result
        for case, result in zip(wanted, written, strict=True)
        if isinstance(result, BaseException)
    }
    cards |= {
        case["id"]: result
        for case, result in zip(wanted, written, strict=True)
        if not isinstance(result, BaseException)
    }
    in_order = {
        c["id"]: [card.model_dump(mode="json") for card in cards[c["id"]]]
        for c in cases
        if c["id"] in cards
    }
    out.write_text(
        "# Written by scripts/evals/write_rule_cards.py from the words alone. Do not edit by hand.\n"
        + yaml.safe_dump(in_order, sort_keys=False, allow_unicode=True, width=100),
        encoding="utf-8",
    )
    print(f"wrote {len(wanted) - len(failed)} rule sets, {len(in_order)} in {out.name}")
    if failed:
        reasons = "\n".join(f"  {case_id}: {error}" for case_id, error in failed.items())
        raise RuntimeError(f"{len(failed)} rule sets failed; run again to write them:\n{reasons}")


if __name__ == "__main__":
    asyncio.run(main())
