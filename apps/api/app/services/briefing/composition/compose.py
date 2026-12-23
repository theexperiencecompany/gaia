"""Compose a brief over its fact pool in one structured call, held to the pool.

A composition that breaks its contract, or heads a group with words untrue of its items,
is sent back with every problem named; past the last attempt the brief is not sent and the team
is alerted (services.checked_call). An app group it leaves unsaid goes back once more as facts.
"""

from collections.abc import Callable
from dataclasses import dataclass

from app.agents.prompts.brief_composition_prompts import (
    COMPOSITION_RETRY_NOTE,
    COVERAGE_REWRITE_NOTE,
)
from app.agents.prompts.brief_fact_prompts import (
    EMPTY_DIGEST,
    NO_WHOLE_COMPOSITION,
    UNREADABLE_COMPOSITION,
)
from app.agents.prompts.briefing_prompts import UNTRUSTED_DATA_NOTE, fenced
from app.constants.briefing import BRIEF_COMPOSITION_LABEL, MAX_COMPOSITION_ATTEMPTS
from app.models.brief_composition_models import (
    BriefComposition,
    ComposedBlock,
    ComposedItem,
    ComposedItems,
    ComposedLead,
    placed_items,
)
from app.services.briefing.composition.checks import (
    WRITTEN_FIELDS,
    composition_problems,
    must_show_problems,
)
from app.services.briefing.composition.coverage import (
    uncovered,
    unsaid_facts,
)
from app.services.briefing.composition.headings import heading_problems
from app.services.briefing.composition.prompt import composition_prompt
from app.services.briefing.composition.repair import repaired
from app.services.briefing.fact_pool.pool import FactPool
from app.services.briefing.fact_pool.render import pool_block
from app.services.briefing.kinds import BriefKindSpec
from app.services.briefing.slots import (
    SlotValues,
    candidate_fact,
    render_slots,
    series_figures,
)
from app.services.checked_call import CheckedCall, Rejected, checked_structured_call
from app.services.hil.utils import untrusted_fence
from shared.py.wide_events import log


@dataclass(frozen=True)
class Composed:
    """The checked composition as written, the same with every slot filled, and what its slots render."""

    written: BriefComposition
    rendered: BriefComposition
    values: SlotValues


def pool_values(pool: FactPool) -> SlotValues:
    """Return what a composition's slots render and its claims are held to: each item's line, each series' figures."""
    clock = pool.context.clock
    linked = {title for goal in pool.goals for title in goal.linked}
    return SlotValues(
        facts={
            i: candidate_fact(
                c,
                clock,
                words=" ".join(w for w in (c.standing, c.detail) if w) or None,
                goal_work=c.todo_id is not None and c.title in linked,
            )
            for i, c in pool.items.items()
        },
        counts={},
        series={s.id: series_figures(s) for s in pool.series},
        unread=tuple(dict.fromkeys(source.app for source in pool.context.unread)),
    )


def _filled_item(item: ComposedItem, values: SlotValues) -> ComposedItem:
    return item.model_copy(
        update={
            name: render_slots(text, values, {})
            for name in ("title", "detail")
            if (text := getattr(item, name))
        }
    )


def _filled(block: ComposedBlock, values: SlotValues) -> ComposedBlock:
    update: dict[str, object] = {
        name: render_slots(text, values, {})
        for name in WRITTEN_FIELDS[block.kind]
        if (text := getattr(block, name))
    }
    if isinstance(block, ComposedLead):
        update["item"] = _filled_item(block.item, values)
    if isinstance(block, ComposedItems):
        update["items"] = [_filled_item(item, values) for item in block.items]
    return block.model_copy(update=update)


def rendered(composition: BriefComposition, values: SlotValues) -> BriefComposition:
    """Fill every slot the composition wrote."""
    return BriefComposition(blocks=[_filled(b, values) for b in composition.blocks])


def _contract_problems(
    answer: BriefComposition, pool: FactPool, values: SlotValues, must_place: bool
) -> list[str]:
    if must_place and not answer.blocks:
        return [EMPTY_DIGEST]
    return composition_problems(answer, pool, values)


def _must_show_left_out(composition: BriefComposition, pool: FactPool) -> list[str]:
    return must_show_problems(
        (item.id for block in composition.blocks for item in placed_items(block)), pool
    )


def _unreadable_note(problems: list[str], _reply: str) -> str:
    return COMPOSITION_RETRY_NOTE.format(
        problems=UNREADABLE_COMPOSITION.format(problems="; ".join(problems)),
        last=NO_WHOLE_COMPOSITION,
    )


async def compose_brief(user_id: str, pool: FactPool, spec: BriefKindSpec) -> Composed:
    """Compose the brief over the pool; a pool with nothing but the calendar needs no call."""
    values = pool_values(pool)
    if not pool.composable:
        empty = BriefComposition(blocks=[])
        return Composed(written=empty, rendered=empty, values=values)

    def done(answer: BriefComposition) -> Composed:
        return Composed(written=answer, rendered=rendered(answer, values), values=values)

    async def held(answer: BriefComposition) -> Composed | Rejected[BriefComposition]:
        """Check the contract, the must-show items, then every heading; any break goes back named."""
        kept = repaired(answer, pool)
        problems = _contract_problems(kept, pool, values, spec.must_place)
        problems += _must_show_left_out(kept, pool)
        if not problems:
            untrue = await heading_problems(user_id, rendered(kept, values), pool)
            if not untrue:
                return done(kept)
            problems = list(untrue.values())
        note = COMPOSITION_RETRY_NOTE.format(
            problems="; ".join(problems), last=kept.model_dump_json()
        )
        return Rejected(problems, note)

    def call(
        attempts: int, keep: Callable[[BriefComposition | None], Composed] | None
    ) -> CheckedCall[BriefComposition, Composed]:
        """Build the composition's checked call, keeping the model's last answer through keep when given."""
        return CheckedCall(
            area="brief",
            name="composition",
            schema=BriefComposition,
            label=BRIEF_COMPOSITION_LABEL,
            attempts=attempts,
            check=held,
            unreadable=_unreadable_note,
            salvage=keep,
        )

    prompt = composition_prompt(pool, spec.frame, pool_block(pool))
    # Past its attempts the brief is not sent: code never builds a composition of its own.
    composed = await checked_structured_call(user_id, prompt, call(MAX_COMPOSITION_ATTEMPTS, None))
    unsaid = uncovered(composed.written, pool)
    if not unsaid:
        return composed
    log.warning("briefing.groups_unsaid", groups=unsaid)
    fence = untrusted_fence()
    rewrite = COVERAGE_REWRITE_NOTE.format(
        untrusted=UNTRUSTED_DATA_NOTE.format(fence=fence),
        facts=fenced(unsaid_facts(unsaid, pool), fence),
        last=composed.written.model_dump_json(),
    )
    # A rewrite that breaks its check, or outlasts the provider's deadline, keeps the composition
    # the model already wrote and held.
    try:
        final = await checked_structured_call(
            user_id, f"{prompt}\n\n{rewrite}", call(1, lambda _last: composed)
        )
    except TimeoutError:
        log.error("briefing.coverage_rewrite_timed_out", groups=unsaid)
        return composed
    if still := uncovered(final.written, pool):
        log.error("briefing.groups_left_out", groups=still)
    return final
