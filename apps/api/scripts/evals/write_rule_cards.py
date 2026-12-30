"""Write the card of every typed-rules rule set, as a nightly check would: from the words alone.

Usage: uv run --group backend python -m scripts.evals.write_rule_cards [--samples N] [case-id ...]
Writes N cards apart for each rule set (default 3), for a vote. Without ids, only the missing ones. Reads the rules, when they were said and the user's
directory; never the actions they will be held to. Needs OPENROUTER_API_KEY; costs well under a cent a card.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
import json
import os
from typing import Final

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential
import yaml

from app.constants.llm import DEFAULT_MODEL_NAME
from scripts.evals.authored_gates import OPENROUTER_CHAT_URL
from scripts.evals.core.rule_cards import CARD_REVIEW_PROMPT, CARD_WRITER_PROMPT, RuleCard
from scripts.evals.suites.typed_rules import (
    CARDS_FILE,
    DATA_DIR,
    TypedRule,
    World,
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
REASONING_EFFORT: Final = "medium"


def strict_schema(node: object) -> object:
    """A copy of a JSON schema in the strict form structured output asks for."""
    if isinstance(node, list):
        return [strict_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    made = {str(key): strict_schema(value) for key, value in node.items()}
    if isinstance(properties := made.get("properties"), dict):
        made |= {"additionalProperties": False, "required": [str(key) for key in properties]}
    return made


def card_prompt(rules: list[TypedRule], world: World) -> str:
    lines = []
    for number, rule in enumerate(rules, start=1):
        about = f" (looking at: {json.dumps(rule.said_about)})" if rule.said_about else ""
        said = NOW - SAID_AGO[rule.said]
        lines.append(f"{number}. said {said:%A %d %B %Y %H:%M}: {rule.words!r}{about}")
    return CARD_WRITER_PROMPT.format(directory=world.directory, rules="\n".join(lines))


async def _ask_writer(client: httpx.AsyncClient, messages: list[dict[str, str]]) -> str:
    """One turn of the writer model, held to the card's schema."""
    schema = {"name": "card", "strict": True, "schema": strict_schema(RuleCard.model_json_schema())}
    reply = await client.post(
        OPENROUTER_CHAT_URL,
        headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"},
        json={
            "model": DEFAULT_MODEL_NAME,
            "reasoning": {"effort": REASONING_EFFORT},
            "messages": messages,
            "response_format": {"type": "json_schema", "json_schema": schema},
        },
    )
    reply.raise_for_status()
    body = reply.json()
    # OpenRouter can answer 200 with an error and no choices; retried like any other failure.
    if not body.get("choices"):
        raise ValueError(f"the writer returned no choices: {body.get('error')}")
    return str(body["choices"][0]["message"]["content"])


@retry(
    retry=retry_if_exception_type((httpx.HTTPError, ValueError)),
    stop=stop_after_attempt(5),
    wait=wait_exponential(min=1, max=20),
    reraise=True,
)
async def write_card(
    client: httpx.AsyncClient, gate: asyncio.Semaphore, rules: list[TypedRule], world: World
) -> RuleCard:
    """Write one card, have a fresh call check it against the words, and keep the lines still holding now.

    A card with an unknown address is redone.
    """
    prompt = card_prompt(rules, world)
    asked = [{"role": "user", "content": prompt}]
    async with gate:
        draft = await _ask_writer(client, asked)
        review = f"{prompt}\n{CARD_REVIEW_PROMPT.format(card=draft)}"
        checked = await _ask_writer(client, [{"role": "user", "content": review}])
    card = RuleCard.model_validate_json(checked)
    if strange := card.strange_addresses(prompt):
        raise ValueError(f"the writer made up {sorted(strange)}")
    return card.at(NOW, [NOW - SAID_AGO[rule.said] for rule in rules])


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_ids", nargs="*", help="cards to write again (default: missing ones)")
    parser.add_argument(
        "--samples", type=int, default=SAMPLES, help="cards written apart per rule set"
    )
    args = parser.parse_args()
    asked = set(args.case_ids)
    worlds, cards = load_worlds(), load_cards()
    cases = yaml.safe_load((DATA_DIR / "decide.yaml").read_text(encoding="utf-8"))
    wanted = [c for c in cases if (c["id"] in asked if asked else c["id"] not in cards)]
    gate = asyncio.Semaphore(CONCURRENCY)
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        written = await asyncio.gather(
            *(
                write_card(
                    client,
                    gate,
                    [TypedRule.model_validate(rule) for rule in case["setup"]["rules"]],
                    worlds[case["setup"].get("world", World.DEFAULT)],
                )
                for case in wanted
                for _ in range(args.samples)
            )
        )
    cards |= {
        case["id"]: written[n * args.samples : (n + 1) * args.samples]
        for n, case in enumerate(wanted)
    }
    in_order = {
        c["id"]: [card.model_dump(mode="json") for card in cards[c["id"]]]
        for c in cases
        if c["id"] in cards
    }
    CARDS_FILE.write_text(
        "# Written by scripts/evals/write_rule_cards.py from the words alone. Do not edit by hand.\n"
        + yaml.safe_dump(in_order, sort_keys=False, allow_unicode=True, width=100),
        encoding="utf-8",
    )
    print(f"wrote {len(written)} cards, {len(in_order)} in {CARDS_FILE.name}")


if __name__ == "__main__":
    asyncio.run(main())
