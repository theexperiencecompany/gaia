"""The one generator of new row ids, in the ObjectId format, so every id already issued stays valid.

PostHog distinct ids, Redis keys, Chroma metadata and the checkpointer all hold these ids, so a
new row carries the same 24 lowercase hex characters: a 4-byte big-endian creation second
followed by 8 random bytes.
"""

from datetime import UTC, datetime
import hashlib
import os
import re
import time

#: The format every ObjectId-keyed row's id has; the CHECK on those columns spells the same.
OBJECT_ID_PATTERN = re.compile(r"^[0-9a-f]{24}$")
_TIMESTAMP_BYTES = 4
_RANDOM_BYTES = 8
_TIMESTAMP_HEX = _TIMESTAMP_BYTES * 2


def new_object_id() -> str:
    """Return a fresh id in ObjectId format, ordered by its creation second."""
    seconds = int(time.time()).to_bytes(_TIMESTAMP_BYTES, "big")
    return (seconds + os.urandom(_RANDOM_BYTES)).hex()


def object_id_from(key: str, at: datetime) -> str:
    """Return the one id a fact named key has, ordered by the second it happened: the same fact never gets two."""
    named = hashlib.sha256(key.encode()).digest()[:_RANDOM_BYTES]
    return (int(at.timestamp()).to_bytes(_TIMESTAMP_BYTES, "big") + named).hex()


def is_object_id(value: str) -> bool:
    """Return whether value is an id in ObjectId format."""
    return OBJECT_ID_PATTERN.fullmatch(value) is not None


def object_id_time(value: str) -> datetime:
    """Return the creation second an ObjectId-format id carries."""
    return datetime.fromtimestamp(int(value[:_TIMESTAMP_HEX], 16), UTC)


def object_id_floor(at: datetime) -> str:
    """Return the lowest id minted at or after at: ids compare as their creation order."""
    return int(at.timestamp()).to_bytes(_TIMESTAMP_BYTES, "big").hex() + "0" * (_RANDOM_BYTES * 2)
