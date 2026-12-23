"""One-second occurrence identity for scheduled fires.

A scheduled ARQ job carries the occurrence it was armed for, and the claim gate
rejects a fire whose occurrence no longer matches the row. ARQ args are
serialized, so that instant travels as a unix int — which floors it to the
second. Encode, decode and compare therefore have to agree on that resolution,
and they live together here so they cannot drift apart.

One second is already the scheduler's unit of occurrence identity:
_enqueue_task derives each job id from occurrence_stamp, so two fires
inside the same second are one job and were never distinguishable.
"""

from datetime import datetime


def occurrence_stamp(moment: datetime) -> int:
    """Encode an armed occurrence for transport through ARQ's serialized args."""
    return int(moment.timestamp())
