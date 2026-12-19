"""Voice room identity: user_id_from_room (apps/voice-agent/src/utils.py:67) reads what /token mints.

Rules: a room named the way /token names it (voice_session_{user_id}_{uuid hex}, voice.py:82)
gives back exactly that user; a name that is not of that form, or whose id part is not a user id,
is refused with ValueError, never read as some other user.
Why: the room name is the only thing tying a session's analytics and credentials to a user, and
metadata is trusted only from the participant named user_<that id> (agent.py:303).
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps" / "voice-agent"))
from src.utils import user_id_from_room

from shared.py.analytics.identity import is_user_id

HEX = "0123456789abcdef"


def a_minted_room_names_its_user(user_digits: list[int], suffix_digits: list[int]) -> None:
    """Check the id in a minted room name is the id the agent recovers."""
    assert len(user_digits) == 24
    assert all(0 <= d < 16 for d in user_digits)
    assert 1 <= len(suffix_digits) <= 8
    assert all(0 <= d < 16 for d in suffix_digits)
    user_id = "".join(HEX[d] for d in user_digits)
    room = f"voice_session_{user_id}_{''.join(HEX[d] for d in suffix_digits)}"
    assert user_id_from_room(room).value == user_id


def any_room_name_gives_a_user_id_or_is_refused(room: str) -> None:
    """Check a recovered id is always a real user id, so an odd name never becomes another identity."""
    assert len(room) <= 48
    try:
        recovered = user_id_from_room(room)
    except ValueError:
        return
    assert is_user_id(recovered.value)
    assert room.startswith("voice_session_")
