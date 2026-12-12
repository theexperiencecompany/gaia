"""Lock the parents a write is about to name, so a parent deleted first is seen as gone.

A row that names a parent through a foreign key can be written after slow work (a model call,
an embedding) during which the user deleted the parent. Reading the parent FOR KEY SHARE in the
writing transaction answers which named parents still exist and holds them until commit, so
the write never trips the key: it leaves a gone parent's reference empty, or skips the row.
"""

from collections.abc import Collection

from sqlalchemy import Select, select
from sqlalchemy.orm import InstrumentedAttribute


def live_parents(
    key: InstrumentedAttribute[str],
    owner: InstrumentedAttribute[str] | InstrumentedAttribute[str | None],
    user_id: str,
    keys: Collection[str],
) -> Select[tuple[str]]:
    """Select which of keys name a parent of user_id, locking each against deletion until commit."""
    return (
        select(key)
        .where(owner == user_id, key.in_(sorted(keys)))
        .order_by(key)
        .with_for_update(read=True, key_share=True)
    )
