"""A sandbox run's token buys at most max_calls calls, and its counter always expires.

Rules: (1) however calls race, no more than MAX_CALLS pass the budget for one run; (2) a run's
counter key always gets its TTL (it is never left to live forever).
Why: sandbox code is model-written and has no approval gate; the budget is the wall that bounds a
runaway or injected script's use of the user's connected accounts.

Code, one atomic step per await (apps/api/app/services/sandbox/token_budget.py, enforce_token_budget):
  start         :37 a call arrives with a valid token
  incr_total    :39 INCR sandbox_execute:calls:<run>
  expire_total  :41 EXPIRE on the first INCR only; then :42 over the cap -> 429
  incr_rate     :50 INCR the per-minute bucket (cap far above MAX_CALLS here)
  expire_rate   :52 EXPIRE on the bucket's first INCR
Not modelled: a process dying between INCR and EXPIRE (the key is per run and then lives forever).
"""

from typing import Literal

Tap = Literal["a", "b", "c"]
MAX_CALLS = 2

total = 0
total_ttl = False
rate = 0
passed = 0

phase: dict[str, str] = {"a": "idle", "b": "idle", "c": "idle"}
got: dict[str, int] = {"a": 0, "b": 0, "c": 0}


def start(tap: Tap) -> None:
    if phase[tap] != "idle":
        return
    phase[tap] = "incr_total"


def incr_total(tap: Tap) -> None:
    global total
    if phase[tap] != "incr_total":
        return
    total += 1
    got[tap] = total
    if total == 1:
        phase[tap] = "expire_total"
    elif total > MAX_CALLS:
        phase[tap] = "refused"
    else:
        phase[tap] = "incr_rate"


def expire_total(tap: Tap) -> None:
    global total_ttl
    if phase[tap] != "expire_total":
        return
    total_ttl = True
    phase[tap] = "refused" if got[tap] > MAX_CALLS else "incr_rate"


def incr_rate(tap: Tap) -> None:
    global rate, passed
    if phase[tap] != "incr_rate":
        return
    rate += 1
    if rate == 1:
        phase[tap] = "expire_rate"
        return
    passed += 1
    phase[tap] = "done"


def expire_rate(tap: Tap) -> None:
    global passed
    if phase[tap] != "expire_rate":
        return
    passed += 1
    phase[tap] = "done"


def at_most_max_calls_pass() -> bool:
    return passed <= MAX_CALLS


def the_counter_always_expires() -> bool:
    return total == 0 or total_ttl or any(phase[t] == "expire_total" for t in phase)
