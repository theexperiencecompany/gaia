"""A link GAIA attaches opens for the owner alone, and never re-shares a target the owner turned off.

Rules: (1) once a target's newest link is stopped, expired or taken down, GAIA attaching a link
does not make it live again; only the owner sharing does; (2) a link GAIA minted opens for the
owner alone until the owner widens it.
Why: a private file or brief must not become reachable by anyone holding a URL without the owner
choosing it, and "stop sharing" must stick across the next brief, file or workflow result.

Code (apps/api/app/services/links/service.py), one atomic step each:
  attach   :241 attach_link: latest link's state; SHARING_OFF -> None; live -> reused; none -> share(OWNER)
  share    :155 the owner sharing: a live link is returned, else a fresh one at the chosen access
  widen    :290 update_settings by the owner
  stop     :373 stop_sharing: the live link is revoked (reason OWNER)
  expire   a live link's expires_at passes
  takedown the link is revoked for a takedown
"""

from typing import Literal

state = "none"  # none | live | off
access = "owner"  # owner | wide
origin = "owner"  # who minted the live link: owner | gaia
widened = False
off_by_owner_or_system = False
off_how = ""


def attach() -> None:
    global state, access, origin, widened
    if state == "none":
        state = "live"
        access = "owner"
        origin = "gaia"
        widened = False


def share(wide: Literal[True, False]) -> None:
    global state, access, origin, widened, off_by_owner_or_system
    if state == "live":
        return
    state = "live"
    access = "wide" if wide else "owner"
    origin = "owner"
    widened = False
    off_by_owner_or_system = False


def widen() -> None:
    global access, widened
    if state != "live" or access == "wide":
        return
    access = "wide"
    widened = True


def turn_off(how: Literal["stopped", "expired", "taken_down"]) -> None:
    global state, off_by_owner_or_system, off_how
    if state != "live":
        return
    state = "off"
    off_how = how
    off_by_owner_or_system = True


def an_off_target_stays_off_until_the_owner_shares() -> bool:
    return not (off_by_owner_or_system and state == "live")


def a_gaia_link_opens_for_the_owner_alone() -> bool:
    return state != "live" or origin == "owner" or access == "owner" or widened
