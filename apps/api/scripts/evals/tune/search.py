"""Search for wording that makes better next steps: remove pieces, or rewrite them and keep what wins.

Every candidate meets a few moments first and only the best meet more. The held-out cases are
played once, by the final winner, so a rewrite that only learnt its own moments shows itself there.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
import hashlib
import json
from typing import override

from pydantic import BaseModel

from .moments import Moment
from .replay import Lab, Played, Verdict
from .slots import Change, Slots, changed, is_guarded, slots_of

WRITER_MODEL = "gpt-6-luna"
_POINTS = {Verdict.RIGHT: 1.0, Verdict.SLOW: 0.4, Verdict.WRONG: -1.0}
#: Finishing the job in fewer steps breaks ties; it never outweighs a wrong step.
_COVERED_WEIGHT = 0.3
_EXAMPLES = 8

_WRITER = """You improve one piece of the instructions an AI worker reads before acting for a user. You get the piece, what it is for, and steps the worker got wrong or wasted while reading it.

Rewrite the piece so those steps go right, for ANY request, not only these. Rules:
- Keep every rule that protects the user (approval, sending, deleting, privacy, honesty) with its full meaning.
- Never name or describe the examples: a rule that only helps one of them is worthless.
- Say what to do, in plain words. Cut what a capable model does anyway. Shorter is better.
- For a tool description, say what the tool does, when to use it and what comes back.
Answer with the whole new text of the piece."""


class Rewrite(BaseModel):
    """What the writer changed and why, then the text itself."""

    idea: str
    text: str


@dataclass(frozen=True)
class Score:
    """How a set of played moments went."""

    played: tuple[Played, ...]

    @property
    def value(self) -> float:
        points = [_POINTS[p.grade.verdict] + _COVERED_WEIGHT * p.covered for p in self.played]
        return sum(points) / len(points)

    @override
    def __str__(self) -> str:
        counts = Counter(p.grade.verdict for p in self.played)
        shares = " ".join(f"{v.value} {counts[v]:3}" for v in Verdict)
        covered = sum(p.covered for p in self.played) / len(self.played)
        return f"{self.value:6.3f}  {shares}  covers {covered:.2f}  of {len(self.played)}"


@dataclass(frozen=True)
class Candidate:
    """A change under test, with where it came from."""

    change: Change
    idea: str


def split(moments: Sequence[Moment], per_case: int) -> tuple[list[Moment], list[Moment]]:
    """Return the moments to search on and the held-out ones, cut by case so no case is in both."""
    seen: Counter[str] = Counter()
    search: list[Moment] = []
    held: list[Moment] = []
    for moment in sorted(moments, key=lambda m: hashlib.sha256(m.id.encode()).hexdigest()):
        if seen[moment.case_id] >= per_case:
            continue
        seen[moment.case_id] += 1
        case = int(hashlib.sha256(moment.case_id.encode()).hexdigest(), 16)
        (held if case % 3 == 0 else search).append(moment)
    return search, held


async def ablate(lab: Lab, moments: Sequence[Moment], slots: Sequence[str]) -> None:
    """Print how the steps go without each piece (or pieces joined by +), beside two plays as it is."""
    base = [Score(tuple(await lab.play(moments, {}, turn))) for turn in (0, 1)]
    print(f"as it is     {base[0]}\nas it is (2) {base[1]}", flush=True)
    sizes = slots_of(moments[0].body)
    for slot in slots:
        together = slot.split("+")
        score = Score(tuple(await lab.play(moments, dict.fromkeys(together, ""))))
        saved = sum(len(sizes[piece]) for piece in together) // 4
        print(f"{score}  -{saved:5} tokens  {slot[:90]}  ${lab.spent:.2f}", flush=True)
        for was, now in zip(base[0].played, score.played, strict=True):
            if was.grade.verdict is not now.grade.verdict:
                print(
                    f"      {was.grade.verdict} -> {now.grade.verdict}  {now.moment.request[:70]!r}  "
                    f"{'; '.join(map(str, now.actions))[:110]}  :: {now.grade.reason[:170]}",
                    flush=True,
                )


async def evolve(
    lab: Lab, search: Sequence[Moment], held: Sequence[Moment], slots: Sequence[str], rounds: int
) -> Candidate:
    """Rewrite pieces for some rounds, keeping what beats the best so far; then face the held-out."""
    few = search[: max(12, len(search) // 4)]
    best = Candidate({}, "as it is")
    best_score = Score(tuple(await lab.play(search, {})))
    print(f"start {best_score}", flush=True)
    for turn in range(rounds):
        texts = slots_of(changed(search[0].body, best.change))
        bad = [p for p in best_score.played if p.grade.verdict is not Verdict.RIGHT]
        ideas = [
            Candidate({**best.change, slot: new.text}, f"{slot}: {new.idea}")
            for slot in slots
            for new in [await _rewrite(lab, slot, texts, bad, turn)]
        ]
        quick = [(Score(tuple(await lab.play(few, idea.change))), idea) for idea in ideas]
        quick.sort(key=lambda pair: pair[0].value, reverse=True)
        for early, idea in quick[:2]:
            full = Score(tuple(await lab.play(search, idea.change)))
            won = full.value > best_score.value
            print(
                f"round {turn} {'KEPT' if won else 'no  '} {full} (few {early.value:.2f}) {idea.idea[:150]}  ${lab.spent:.2f}",
                flush=True,
            )
            if won:
                best, best_score = idea, full
    for name, change in (("before", {}), ("after ", best.change)):
        print(f"held-out {name} {Score(tuple(await lab.play(held, change)))}", flush=True)
    return best


async def _rewrite(lab: Lab, slot: str, texts: Slots, bad: Sequence[Played], turn: int) -> Rewrite:
    if is_guarded(slot):
        raise ValueError(f"{slot} guards the user and is never rewritten")
    shown = "\n\n".join(
        f"ASKED: {p.moment.request[:300]}\nIT DID: {'; '.join(map(str, p.actions))[:500]}\n"
        f"{p.grade.verdict.value.upper()}: {p.grade.reason[:300]}"
        for p in bad[turn % max(1, len(bad)) :][:_EXAMPLES]
    )
    reply = await lab.ask(
        {
            "model": WRITER_MODEL,
            "store": False,
            "reasoning": {"effort": "medium"},
            "input": [
                {"role": "system", "content": _WRITER},
                {"role": "user", "content": f"PIECE ({slot}):\n{texts[slot]}\n\nSTEPS:\n{shown}"},
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "rewrite",
                    "strict": True,
                    "schema": Rewrite.model_json_schema() | {"additionalProperties": False},
                }
            },
        },
        turn,
    )
    message = next(item for item in reply["output"] if item["type"] == "message")
    return Rewrite.model_validate(json.loads(message["content"][0]["text"]))
