"""One OAuth state token admits one callback: a second callback with it is refused.

Rule: the callbacks admitted by one state token never exceed one.
Why: a double-fired provider redirect or a replayed callback URL would otherwise connect or link twice.

Code, one atomic step per await (apps/api/app/services/oauth/oauth_state_service.py):
  start    validate_and_consume_oauth_state, two callbacks of one token
  consume  MULTI: HGETALL the token's hash, DEL it, EXEC; a hash -> admitted, empty -> refused
"""

from typing import Literal

Tap = Literal["a", "b"]

stored = True
admitted = 0

phase: dict[str, str] = {"a": "idle", "b": "idle"}


def start(tap: Tap) -> None:
    if phase[tap] != "idle":
        return
    phase[tap] = "consume"


def consume(tap: Tap) -> None:
    global stored, admitted
    if phase[tap] != "consume":
        return
    if stored:
        stored = False
        admitted += 1
    phase[tap] = "done"


def one_callback_per_token() -> bool:
    return admitted <= 1
