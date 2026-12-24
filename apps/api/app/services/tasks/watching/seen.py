"""Everything a watch has seen on its source, small enough to keep: one short mark and a day for each."""

from collections.abc import Iterable, Mapping
from datetime import datetime
from hashlib import blake2b
from typing import Final, Self, override

_MARK_BYTES: Final = 8
_DAY_BYTES: Final = 2
_RECORD_BYTES: Final = _MARK_BYTES + _DAY_BYTES
#: Seen this many days ago and never since is forgotten: what comes back after it is new again.
KEPT_DAYS: Final = 365
#: The most marks kept, about 300 KB; the ones not seen for longest go first.
KEPT_MOST: Final = 30_000
_DAY_SECONDS: Final = 86_400


class Seen:
    """A set of things seen, each with the day it last was. Never changed: adding makes another."""

    def __init__(self, days: Mapping[bytes, int] | None = None) -> None:
        self._days = dict(days or {})

    @classmethod
    def unpack(cls, packed: bytes) -> Self:
        """Read what pack wrote."""
        return cls(
            {
                packed[at : at + _MARK_BYTES]: int.from_bytes(
                    packed[at + _MARK_BYTES : at + _RECORD_BYTES]
                )
                for at in range(0, len(packed), _RECORD_BYTES)
            }
        )

    def pack(self) -> bytes:
        """Return it as bytes to store."""
        return b"".join(mark + day.to_bytes(_DAY_BYTES) for mark, day in self._days.items())

    def __contains__(self, thing: str) -> bool:
        return _mark(thing) in self._days

    def __len__(self) -> int:
        return len(self._days)

    @override
    def __eq__(self, other: object) -> bool:
        return isinstance(other, Seen) and self._days == other._days

    @override
    def __hash__(self) -> int:
        return hash(frozenset(self._days.items()))

    def with_these(self, things: Iterable[str], now: datetime) -> Self:
        """Return it with these seen today, and what is long gone forgotten."""
        today = int(now.timestamp()) // _DAY_SECONDS
        days = {**self._days, **{_mark(thing): today for thing in things}}
        kept = {mark: day for mark, day in days.items() if today - day <= KEPT_DAYS}
        if len(kept) > KEPT_MOST:
            newest = sorted(kept.items(), key=lambda each: -each[1])
            kept = dict(newest[:KEPT_MOST])
        return type(self)(kept)


def _mark(thing: str) -> bytes:
    return blake2b(thing.encode("utf-8", "replace"), digest_size=_MARK_BYTES).digest()
