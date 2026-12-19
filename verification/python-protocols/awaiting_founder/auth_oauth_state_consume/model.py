"""One OAuth state token admits one callback: a second callback with it is refused.

Rule: the callbacks admitted by one state token never exceed one.
Why: a double-fired provider redirect or a replayed callback URL would otherwise connect or link twice.

Code, one atomic step per await (apps/api/app/services/oauth/oauth_state_service.py):
  start    validate_and_consume_oauth_state, two callbacks of one token
  read     :103 HGETALL the token's hash; empty -> refused
  delete   :124 DEL the hash, then the callback is admitted (:126-133)
"""

from typing import Literal

Tap = Literal["a", "b"]

stored = True
admitted = 0

phase: dict[str, str] = {"a": "idle", "b": "idle"}
saw_state: dict[str, bool] = {"a": False, "b": False}


def start(tap: Tap) -> None:
    if phase[tap] != "idle":
        return
    phase[tap] = "read"


def read(tap: Tap) -> None:
    if phase[tap] != "read":
        return
    saw_state[tap] = stored
    phase[tap] = "delete" if stored else "done"


def delete(tap: Tap) -> None:
    global stored, admitted
    if phase[tap] != "delete":
        return
    stored = False
    admitted += 1
    phase[tap] = "done"


def one_callback_per_token() -> bool:
    return admitted <= 1
