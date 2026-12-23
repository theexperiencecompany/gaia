"""A process that keeps a copy of stored settings, told of changes over a Redis channel that forgets.

Rule: a process that is listening, with nothing left to hear, holds what is stored.

Why: Redis keeps no message for a subscriber that is not connected. A toolkit, a credential or a
device revoke saved while the connection was down reached this process never: it ran on the old
one until its next restart.

Code, one atomic step each:
  save        services/composio/user_toolkits.py save_user_toolkit: the COMMIT
  publish     services/runtime/config_updates.py publish_config_update, after the commit
  drop        Redis closes the subscriber's connection; what it had not read is gone
  subscribe   core/channel_listener.py _listen: SUBSCRIBE, and its acknowledgement
  catch_up    core/runtime_config_subscriber.py _reload_everything, on the acknowledgement
  hear        core/runtime_config_subscriber.py _apply_update, on one message
  notice      core/channel_listener.py run: the read fails and the listener subscribes again
Not modelled: a publish Redis refuses (logged; the change waits for the next one or a reconnect).
"""

from typing import Literal

Listener = Literal["down", "subscribed", "listening"]

stored = 0
held = 0
unpublished = 0
connected = False
listener: Listener = "down"
inbox = 0
drops = 0


def save() -> None:
    global stored, unpublished
    if stored < 2:
        stored += 1
        unpublished += 1


def publish() -> None:
    global unpublished, inbox
    if unpublished > 0:
        unpublished -= 1
        if connected:
            inbox += 1


def drop() -> None:
    global connected, inbox, drops
    if connected and drops < 1:
        drops += 1
        connected = False
        inbox = 0


def subscribe() -> None:
    global connected, listener
    if listener == "down":
        connected = True
        listener = "subscribed"


def catch_up() -> None:
    global held, listener
    if listener == "subscribed":
        held = stored
        listener = "listening"


def hear() -> None:
    global held, inbox
    if listener == "listening" and inbox > 0:
        inbox -= 1
        held = stored


def notice() -> None:
    global listener
    if listener == "listening" and not connected:
        listener = "down"


def a_listener_with_nothing_to_hear_holds_what_is_stored() -> bool:
    settled = listener == "listening" and connected and inbox == 0 and unpublished == 0
    return not settled or held == stored
