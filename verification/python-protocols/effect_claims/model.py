"""Exactly-once proxied tool calls: a call's effect happens at most once across every rerun of it.

Rules: (1) the tool acts at most once per (thread, tool call id); (2) a rerun answers with a kept
result only after the tool acted; (3) a rerun is told "check the effect" (EffectInterrupted) only
when an earlier run took the claim and stopped without settling it (crashed, timed out, raised).

Why: the executor replays a superstep after a crash and a resumed run re-issues its tool calls
under the same ids; acting twice sends an email or creates a document twice.

Code (apps/api/app/agents/tools/execute/), one atomic step per await:
  start     dispatch.py:302 dispatch_tool -> _admit (:177) -> _earlier_run (:427)
  set_nx    effect_claims.py:66   SET key "" NX EX                 (EffectClaim.take)
  get       effect_claims.py:68   GET key; empty or gone -> EffectInterrupted (:69-70)
  account   dispatch.py:194       choose_account; refused -> release (:198)
  release   effect_claims.py:89   DEL key                          (refused, or paused)
  invoke    dispatch.py:420       invoke_tool; GraphBubbleUp -> release (:423-426);
                                  TimeoutError (:338) and other errors leave the claim in flight
  keep      effect_claims.py:85   SET key <result> EX              (dispatch.py:373)
  crash     a process dying at any await: the claim stays as it is
Runs of one call never overlap: the executor busy lock lets one run of a thread act at a time, so
the rerun r2 starts only after r1 ended. The claim's TTL (2 days) is not modelled.
"""

from typing import Literal

Run = Literal["r1", "r2"]
# What happens to a run past its claim: its account is refused, or the tool runs one of four ways.
Outcome = Literal[
    "account_refused", "acts", "pauses", "times_out_after_acting", "fails_before_acting"
]

claim = "absent"  # absent | in_flight | kept
effects = 0

phase: dict[str, str] = {"r1": "idle", "r2": "idle"}
tool: dict[str, str] = {"r1": "", "r2": ""}
answer: dict[str, str] = {"r1": "", "r2": ""}
took: dict[str, bool] = {"r1": False, "r2": False}


def start(run: Run, outcome: Outcome) -> None:
    if phase[run] != "idle":
        return
    if run == "r2" and phase["r1"] not in ("done", "crashed"):
        return
    tool[run] = outcome
    phase[run] = "set_nx"


def set_nx(run: Run) -> None:
    global claim
    if phase[run] != "set_nx":
        return
    if claim == "absent":
        claim = "in_flight"
        took[run] = True
        phase[run] = "account"
        return
    phase[run] = "get"


def get(run: Run) -> None:
    if phase[run] != "get":
        return
    if claim == "kept":
        answer[run] = "replayed"
    else:
        answer[run] = "interrupted"
    phase[run] = "done"


def account(run: Run) -> None:
    if phase[run] != "account":
        return
    if tool[run] != "account_refused":
        phase[run] = "invoke"
        return
    answer[run] = "account_refused"
    phase[run] = "release"


def invoke(run: Run) -> None:
    global effects
    if phase[run] != "invoke":
        return
    if tool[run] == "acts":
        effects += 1
        phase[run] = "keep"
        return
    if tool[run] == "pauses":
        answer[run] = "paused"
        phase[run] = "release"
        return
    if tool[run] == "times_out_after_acting":
        effects += 1
        answer[run] = "timed_out"
        phase[run] = "done"
        return
    answer[run] = "raised"
    phase[run] = "done"


def release(run: Run) -> None:
    global claim
    if phase[run] != "release":
        return
    claim = "absent"
    phase[run] = "done"


def keep(run: Run) -> None:
    global claim
    if phase[run] != "keep":
        return
    claim = "kept"
    answer[run] = "ran"
    phase[run] = "done"


def crash(run: Run) -> None:
    if phase[run] in ("idle", "done", "crashed"):
        return
    phase[run] = "crashed"


def acts_at_most_once() -> bool:
    return effects <= 1


def replays_only_what_ran() -> bool:
    replayed = answer["r1"] == "replayed" or answer["r2"] == "replayed"
    return not replayed or effects >= 1


def _unsettled(run: str) -> bool:
    return took[run] and (phase[run] == "crashed" or answer[run] in ("timed_out", "raised"))


def interrupted_only_after_an_unsettled_claim() -> bool:
    interrupted = answer["r1"] == "interrupted" or answer["r2"] == "interrupted"
    return not interrupted or _unsettled("r1") or _unsettled("r2")
