"""Row and analytics identity: shared/py/ids.py and shared/py/analytics/identity.py.

Rules: object_id_floor (ids.py:39) is a valid id that decodes to its own second, sorts below
every id minted in that second and orders as time does; is_user_id (identity.py:32) and
is_object_id (ids.py:29) accept exactly the same strings.
Why: the floor is how rows created before a cutoff are queried by id (users.py:658, with recent
cutoffs), and a distinct_id the analytics check reads differently from the row id splits one
person into two PostHog profiles.
"""

from datetime import UTC, datetime

from shared.py.analytics.identity import is_user_id
from shared.py.ids import is_object_id, object_id_floor, object_id_time


def floor_is_an_ordered_id(earlier_seconds: int, later_seconds: int, random_part: int) -> None:
    """Check the floor decodes to its second, sorts below its second's ids and orders as time does."""
    assert 1_500_000_000 <= earlier_seconds <= later_seconds < 2**32
    assert 0 <= random_part < 2**64
    earlier = datetime.fromtimestamp(earlier_seconds, UTC)
    later = datetime.fromtimestamp(later_seconds, UTC)
    floor = object_id_floor(earlier)
    assert is_object_id(floor)
    assert object_id_time(floor) == earlier
    assert floor <= floor[:8] + f"{random_part:016x}"
    assert floor <= object_id_floor(later)


def user_id_checks_agree(value: str) -> None:
    """Check the analytics user-id test and the row-id test accept exactly the same strings."""
    assert len(value) <= 32
    assert is_user_id(value) == is_object_id(value)
