#!/usr/bin/env python3
"""Clear the 180-day cutoff older reminders were given without anyone asking for one.

A reminder created without an end date used to get one 180 days out, so a yearly reminder
fired once and every other one went silent after six months. New reminders have no cutoff;
this one-off clears the ones already stored. Only a cutoff within a minute of 180 days
after creation that carries microseconds, as a computed one does, is cleared, so a date the
user chose survives.

The post-deploy step (scripts.post_deploy) runs it once with --apply:

    cd apps/api && uv run python -m scripts.clear_default_reminder_cutoffs [--apply]
"""

import asyncio
from datetime import timedelta

from app.db.postgresql import run_with_postgres
from app.db.repositories.reminders import reminder_repository
from scripts._cli import apply_requested

_RETIRED_DEFAULT = timedelta(days=180)
# The cutoff was computed as the request was read, seconds before the row was stored.
_SLACK = timedelta(minutes=1)


async def clear_default_reminder_cutoffs(*, apply: bool) -> int:
    """Clear, or without apply count, the cutoffs the retired default set."""
    cleared = await reminder_repository.clear_cutoffs_set_at_creation(
        _RETIRED_DEFAULT, _SLACK, apply=apply
    )
    print(f"  {cleared} reminder cutoffs {'cleared' if apply else 'to clear'}")
    return cleared


if __name__ == "__main__":
    asyncio.run(run_with_postgres(clear_default_reminder_cutoffs(apply=apply_requested(__doc__))))
