"""Fill the Postgres vectors of todos, canvases, uploaded files and published integrations under the active model.

The source tables are the truth and nothing is copied: a source row with no vector under the
model is embedded with the text the write path embeds, a vector whose source is gone is
pruned. Idempotent and resumable; a model change fills beside the old model's rows. The same
fill runs hourly in the worker (fill_missing_vectors); this is the release step and the
one-off tool for pruning.

    uv run python -m scripts.reindex_vectors --dry-run       # counts, tokens, cost; writes nothing
    uv run python -m scripts.reindex_vectors                 # fill and prune
    uv run python -m scripts.reindex_vectors --prune-models  # also drop rows of every other model
"""

import argparse
import asyncio
from typing import Any, cast

from sqlalchemy import CursorResult, delete, func, select

from app.core.provider_registration import boot_process
from app.db.postgresql import get_db_session
from app.db.vector.fill import ALL_TABLES, fill_user_vectors
from app.embeddings.engine import active_model
from app.embeddings.fill import Tally


async def _prune_other_models(*, dry_run: bool) -> int:
    """Delete every row of a model other than the active one; return how many."""
    removed = 0
    async with get_db_session() as session:
        for table in ALL_TABLES:
            stale = table.model != active_model().name
            if dry_run:
                counted = await session.execute(
                    select(func.count()).select_from(table.entity).where(stale)
                )
                removed += cast("int", counted.scalar_one())
            else:
                result = await session.execute(delete(table.entity).where(stale))
                removed += cast(CursorResult[Any], result).rowcount
        await session.commit()
    return removed


async def run(
    apply: bool, *, user_id: str | None = None, prune_models: bool = False
) -> dict[str, Tally]:
    """Fill and prune every user-data vector of the active model; without apply only measure. A release step."""
    model = active_model().name
    filled = await fill_user_vectors(apply=apply, user_id=user_id, prune_orphans=True)
    print(f"model={model} dry_run={not apply}")
    for name, tally in filled.tallies.items():
        print(
            f"{name}: seen={tally.seen} present={tally.present} embed={tally.embed} "
            f"written={tally.written} orphans={filled.orphans.get(name, 0)} "
            f"est_tokens={tally.est_tokens} est_usd={tally.est_usd(model):.4f}"
        )
    if prune_models:
        print(
            f"other-model rows {'dropped' if apply else 'to drop'}: "
            f"{await _prune_other_models(dry_run=not apply)}"
        )
    return filled.tallies


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--dry-run", action="store_true", help="measure only; write nothing")
    parser.add_argument("--user-id", help="only this user's vectors (default: everything)")
    parser.add_argument(
        "--prune-models", action="store_true", help="also delete rows of every other model"
    )
    args = parser.parse_args()
    boot_process()
    await run(not args.dry_run, user_id=args.user_id, prune_models=args.prune_models)


if __name__ == "__main__":
    asyncio.run(main())
