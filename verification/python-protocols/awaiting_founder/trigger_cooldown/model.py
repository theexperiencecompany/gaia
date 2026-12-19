# A tracked todo's NOTIFY/COMPLETE/UNBLOCK watch receiving events inside one cooldown window.
# Mirrors apps/api/app/services/triggers/subscription_dispatch.py:
#   _claim_repeat (:373)  -> Postgres slot per subject, given back on failure (:255, :316)
#   _coalesced_run (:282) -> Redis SET NX cooldown slot (_claim_slot :437), never given back
#   fire_subscription (:323) -> claim_fire, _perform_action; failure -> release_fire (:350), raise
#   dispatch_to_todo (:130) logs the raise; the ARQ dispatch task has no retry.
# Rule: an event is dropped by the cooldown only when an action actually ran in that window.
from typing import Literal

cooldown_held = False
ran_in_window = False
fires_left = 2
repeat_held = False
dropped_after_failure = False
events = 0


def event(action_fails: bool, subject_repeat: Literal[False]) -> None:
    global cooldown_held, ran_in_window, fires_left, repeat_held, dropped_after_failure, events
    if events >= 3:
        return
    events += 1
    if repeat_held:  # _claim_repeat returned None
        return
    repeat_held = subject_repeat
    if cooldown_held:  # _coalesced_run -> None: cooldown_suppressed
        repeat_held = False  # :259 gives the repeat slot back
        if not ran_in_window:
            dropped_after_failure = True
        return
    cooldown_held = True  # _claim_slot SET NX succeeded
    if fires_left == 0:
        repeat_held = False
        return
    fires_left -= 1  # claim_fire
    if action_fails:
        fires_left += 1  # release_fire
        repeat_held = False  # _release_repeat
        return  # cooldown key stays for cooldown_seconds (default 900)
    ran_in_window = True


def window_ends() -> None:
    global cooldown_held, ran_in_window
    if not cooldown_held:
        return
    cooldown_held = False
    ran_in_window = False


def never_drops_after_a_failed_action() -> bool:
    return not dropped_after_failure
