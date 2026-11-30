"""Hold one user's scouts under their own daily cost ceiling, apart from the user's allowance.

A learn starts only while the day's tally is under the ceiling, and books every model call's
real cost into it as the call is priced (ScoutSpend is the run's ledger), never into the
user's budget windows, so the brief writer that runs after the scouts is never starved by
them. A learn winds down once its next call, costing what its last did, would take the tally
past the ceiling, so it overruns it by at most one call. A brief starts at most one learn, so
no fixed slice is reserved up front. The tally is whole micro-dollars per user per UTC day.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from app.constants.scouts import (
    SCOUT_DAILY_COST_CEILING_USD,
    SCOUT_SPEND_KEY,
    SCOUT_SPEND_MICROS_PER_USD,
    SCOUT_SPEND_TTL_SECONDS,
)
from app.services.briefing.scouts.redis_client import scouts_redis


def _micros(usd: float) -> int:
    return round(usd * SCOUT_SPEND_MICROS_PER_USD)


_CEILING = _micros(SCOUT_DAILY_COST_CEILING_USD)


def _key(user_id: str) -> str:
    return SCOUT_SPEND_KEY.format(user_id=user_id, day=datetime.now(UTC).date().isoformat())


async def _add(key: str, micros: int) -> int:
    pipe = scouts_redis(
        message="scout spend cannot be read",
        why="Redis is unavailable, so the daily scout ceiling cannot be enforced",
        fix="restore Redis; scouts learn again on the next brief",
    ).pipeline()
    pipe.incrby(key, micros)
    pipe.expire(key, SCOUT_SPEND_TTL_SECONDS)
    total, _ttl_set = await pipe.execute()
    return int(total)


@dataclass(slots=True)
class ScoutSpend:
    """One learn's ledger: it books each call's real cost into today's scout tally."""

    key: str
    #: The day's tally as of this learn's latest booking.
    tally: int = 0
    #: What the latest call cost: a learn's context only grows, so the next one costs about as much.
    last_call: int = 0

    async def book(self, cost_usd: float) -> None:
        """Add a call's whole cost to today's tally."""
        self.last_call = _micros(cost_usd)
        self.tally = await _add(self.key, self.last_call)

    def winding_down(self) -> bool:
        """Whether a next call costing what the last one did would take the tally past the ceiling."""
        return self.tally + self.last_call >= _CEILING


async def start_learn(user_id: str) -> ScoutSpend | None:
    """Return a learn's ledger while today's tally is under the ceiling; None once it is spent."""
    key = _key(user_id)
    tally = await _add(key, 0)
    if tally >= _CEILING:
        return None
    return ScoutSpend(key, tally=tally)
