"""Removing a self-host member stops everything running for them, and a repeat finishes a failed one.

Rules: (1) a removal that reports success has stopped every item (a workflow and a reminder here);
(2) a failing item never keeps the rest from being attempted in the same removal; (3) repeating a
removal retries exactly the items still running, until it succeeds.
Why: a removed member's automations must not keep acting on accounts the instance shares, and the
admin's only tool for a half-finished removal is removing again.

Code (apps/api/app/services/member_offboarding.py, stop_acting_for_removed_member), one step each:
  begin    :29 the steps are built from what still runs (find_activated_for_user, find_scheduled_for_user)
  stop_w   :64 WorkflowService.deactivate_workflow (reason MEMBER_REMOVED); an exception is logged, the loop goes on
  stop_r   :64 reminder_scheduler.pause_for_reason, after the workflow steps in list order
  finish   :74 an AppError 503 when any step failed, else the removal succeeded
"""

from typing import Literal

w = "running"  # running | stopped | failed
r = "running"
phase = "idle"  # idle | removing | finished
reported = ""  # "" | ok | incomplete


def begin() -> None:
    global phase, w, r, reported
    if phase == "removing":
        return
    if phase == "finished" and reported == "ok":
        return
    w = "running" if w == "failed" else w
    r = "running" if r == "failed" else r
    reported = ""
    phase = "removing"


def stop_w(works: Literal[True, False]) -> None:
    global w
    if phase != "removing" or w != "running":
        return
    w = "stopped" if works else "failed"


def stop_r(works: Literal[True, False]) -> None:
    global r
    if phase != "removing" or r != "running" or w == "running":
        return
    r = "stopped" if works else "failed"


def finish() -> None:
    global phase, reported
    if phase != "removing" or w == "running" or r == "running":
        return
    reported = "incomplete" if "failed" in (w, r) else "ok"
    phase = "finished"


def success_means_everything_stopped() -> bool:
    return reported != "ok" or (w == "stopped" and r == "stopped")


def a_failure_still_attempts_the_rest() -> bool:
    return phase != "finished" or (w != "running" and r != "running")


def a_failed_removal_says_so() -> bool:
    return phase != "finished" or ("failed" in (w, r)) == (reported == "incomplete")
