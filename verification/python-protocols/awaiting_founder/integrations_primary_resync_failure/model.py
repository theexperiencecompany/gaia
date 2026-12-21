"""A primary-account change moves the user's trigger registrations, or says it could not.

Rule: once a make-primary call has finished, the workflow's trigger is registered on the primary
account, or the user was told (an error) and the call can be repeated to finish the move.
Why: a workflow whose trigger sits on the old account never fires again and nothing tells the user.

Code, one atomic step each (apps/api/app/services/integrations/integration_account_lifecycle.py):
  make_primary  :298 _set_primary_account: save_accounts with the new primary (:311)
  register      :312 resync_primary_bound_triggers -> TriggerService.register_triggers per workflow
                (workflow/trigger_service.py:223); a failure is logged and returned in
                ResyncOutcome.failed, which :100-107 drops, so the call returns normally
  retry         :309 a second make-primary finds the account already primary and returns early
"""

from typing import Literal

primary = "old"
registered_on = "old"
phase = "idle"  # idle | saved | done
user_told = False


def make_primary() -> None:
    global primary, phase
    if phase != "idle":
        return
    primary = "new"
    phase = "saved"


def register(works: Literal[True, False]) -> None:
    global registered_on, phase
    if phase != "saved":
        return
    if works:
        registered_on = "new"
    phase = "done"


def retry() -> None:
    return


def workflow_follows_primary() -> bool:
    return phase != "done" or registered_on == primary or user_told
