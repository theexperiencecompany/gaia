"""iMessage Photon seats: a seat the user holds is always the linked number or tracked for the sweep.

Rules: (1) a Photon seat is never held with nothing pointing at it (the linked number, the user's
pending record, or a loud error log naming it). Rule 1 fails: see the report in this folder's repro.py.

Why: Photon's shared pool charges per registered number. A release that fails (Photon unreachable)
must leave the number in the pending record, because the hourly sweep finds seats only there.
unlink_account does that (platform_link_service.py:686-707); the other two release sites do not.

Code (apps/api/app/services/platform_link_service.py), one step per await:
  connect  :402-406  register_shared_user(n) takes the seat, then register_pending_imessage_number
                     (:236-256) releases the user's previous pending number (:243, result ignored)
                     and the record is replaced by n (pending_platform_registrations.record)
  link     :202-217  /auth from n: link written, then _clear_pending_imessage_registration deletes the
                     pending record (:213) and releases a different registered number (:217, result
                     ignored)
  unlink   :625-707  releases pending+linked numbers; one failed release is handed back to the
                     pending record (:689), a second is logged loudly with its number (:699-706)
  sweep    :259-284  releases abandoned pending numbers older than the TTL; a failed release keeps
                     the record
"""

from typing import Literal

Number = Literal["a", "b"]

held = {"a": False, "b": False}  # a Photon seat is registered for the number
pending = ""  # the user's one pending-registration record
linked = ""
logged = {"a": False, "b": False}  # named in the "release these by hand" error log


def connect(n: Number, release_previous_ok: bool) -> None:
    global pending
    if linked != "":
        return
    held[n] = True
    if pending != "" and pending != n and release_previous_ok:
        held[pending] = False
    pending = n


def link(n: Number, release_stale_ok: bool) -> None:
    global pending, linked
    if linked != "":
        return
    linked = n
    stale = pending
    pending = ""
    if stale != "" and stale != n and release_stale_ok:
        held[stale] = False


def unlink(release_pending_ok: bool, release_linked_ok: bool) -> None:
    global pending, linked
    if linked == "" and pending == "":
        return
    first_unreleased = ""
    if pending != "":
        if release_pending_ok:
            held[pending] = False
        else:
            first_unreleased = pending
    if linked != "" and linked != pending:
        if release_linked_ok:
            held[linked] = False
        elif first_unreleased == "":
            first_unreleased = linked
        else:
            logged[linked] = True
    linked = ""
    pending = first_unreleased


def sweep(release_ok: bool) -> None:
    global pending
    if pending == "":
        return
    if pending == linked:
        pending = ""
        return
    if release_ok:
        held[pending] = False
        pending = ""


def no_seat_is_stranded() -> bool:
    return all(not held[n] or n in (linked, pending) or logged[n] for n in ("a", "b"))
