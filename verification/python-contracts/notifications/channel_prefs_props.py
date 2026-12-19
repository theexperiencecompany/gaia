"""Channel preferences: normalize_channel_preferences, apps/api/app/services/notification/channel_preferences.py:7.

Rules: a user who never set preferences gets the default for every channel; a stored value is
read as a boolean for its own channel and moves no other; a key that is no channel is dropped.
Why: a channel switched on or off that the user never chose sends a Telegram ping they declined,
or silences one they wanted. The result feeds the notification router (orchestrator.py:226).
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.constants.notifications import DEFAULT_CHANNEL_PREFERENCES
from app.services.notification.channel_preferences import normalize_channel_preferences

CHANNELS = list(DEFAULT_CHANNEL_PREFERENCES)


def never_set_means_the_defaults(unset: bool) -> None:
    """Check no preferences at all (None or empty) give every channel its default."""
    assert normalize_channel_preferences(None if unset else {}) == DEFAULT_CHANNEL_PREFERENCES


def a_stored_value_moves_only_its_channel(index: int, value: int) -> None:
    """Check one stored value is read as a boolean for its channel and the rest keep their default."""
    assert 0 <= index < len(CHANNELS)
    channel = CHANNELS[index]
    result = normalize_channel_preferences({channel: value})
    assert result[channel] is bool(value)
    assert {c: v for c, v in result.items() if c != channel} == {
        c: v for c, v in DEFAULT_CHANNEL_PREFERENCES.items() if c != channel
    }


def a_key_that_is_no_channel_is_dropped(name: str, value: bool) -> None:
    """Check a key outside the channel list changes nothing."""
    assert name not in DEFAULT_CHANNEL_PREFERENCES
    assert normalize_channel_preferences({name: value}) == DEFAULT_CHANNEL_PREFERENCES
