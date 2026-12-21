"""Monthly usage heads-up: the once-a-month gate is taken before the notice is sent and never given back.

Rules: (1) the heads-up reaches the user at most once per allowance month; (2) a call the gate
suppresses has an earlier call that sent the notice. Rule 2 fails: see the report in this folder's
repro.py.

Why: the gate is a Redis SET NX held for 32 days (MONTHLY_BUDGET_TTL_SECONDS). The notice is
already idempotent on its own id, so the gate only saves a database call on the hot path. A notify
that raises after the claim is swallowed (the function logs a warning), so the user never hears that
the month's allowance is nearly spent, and the next calls all find the gate held.

Code (apps/api/app/services/usage_heads_up.py), one atomic step per await:
  due     :23 called from the LLM-accounting middleware (agents/middleware/accounting.py:353) on
          every model call once the month is in the heads-up band
  claim   :31 SET cost_budget_near_notified:<user>:<window> 1 NX EX 32 days; lost -> return
  notify  :34 notification_service.notify(id=notification_id(user, "usage_heads_up", window))
          raising -> except Exception (:49) logs a warning; the claim stays
"""

claimed = False
sent = 0
suppressed_with_nothing_sent = False
calls = 0


def due(notify_fails: bool) -> None:
    global claimed, sent, suppressed_with_nothing_sent, calls
    if calls >= 3:
        return
    calls += 1
    if claimed:
        if sent == 0:
            suppressed_with_nothing_sent = True
        return
    claimed = True
    if notify_fails:
        return
    sent += 1


def sent_at_most_once() -> bool:
    return sent <= 1


def gate_suppresses_only_after_a_send() -> bool:
    return not suppressed_with_nothing_sent
