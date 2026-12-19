# Editing an integration workflow whose trigger_config is sent with the edit (the web modal always does).
# Mirrors apps/api/app/services/workflow/service.py update_workflow:
#   :535 _register_integration_triggers   -> Composio create; an identical config upserts onto the SAME instance
#   :541 TriggerService.unregister_triggers(old ids, workflow_id) -> refcount EXCLUDES this workflow, so the
#        old ids are deleted on Composio even when the new registration just returned the same ids
#   :582 update_for_user                  -> the row now names the new ids
#   :593 on a failed write: unregister the NEW ids (old ones were already deleted at :541)
# Rule: when an edit ends, every trigger id the row stores is live on Composio.

same_config = False
phase = "idle"  # idle | registered | unregistered | done
live_old = True
live_new = False
stored = "old"  # which ids the row names


def edit(same: bool) -> None:
    global same_config, phase
    if phase != "idle":
        return
    same_config = same
    phase = "start"


def register(ok: bool) -> None:
    global phase, live_new
    if phase != "start":
        return
    if not ok:
        phase = "done"  # TriggerRegistrationError: nothing changed, old still live
        return
    live_new = True
    phase = "registered"


def unregister_old() -> None:
    global phase, live_old, live_new
    if phase != "registered":
        return
    live_old = False
    if same_config:
        live_new = False  # one instance: deleting the old id deletes the new one
    phase = "unregistered"


def write(ok: bool) -> None:
    global phase, stored, live_new, live_old
    if phase != "unregistered":
        return
    if ok:
        stored = "new"
    else:
        live_new = False  # compensation :593 unregisters the new ids
        if same_config:
            live_old = False
    phase = "done"


def stored_triggers_are_live() -> bool:
    if phase != "done":
        return True
    return live_old if stored == "old" else live_new
