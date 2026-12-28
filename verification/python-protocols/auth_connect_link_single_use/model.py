"""A login-free connect link opens OAuth for one integration exactly once, within its lifetime.

Rules: (1) however many opens race, one is admitted per link; (2) an expired link admits nobody;
(3) looking at a link (the preview page) never spends it.
Why: the link is the credential; a forwarded or double-clicked link must not connect a second
account, and an unfurling chat app must not burn the link before its owner opens it.

Code, one atomic step each (apps/api/app/services/connect_link_service.py):
  open      resolve_and_consume_connect_code: GETDEL connect_link:<code>; a record -> admitted
            The route first spends the page's one-time token (consume_confirmation); an open refused
            there never reaches this step, so it is not modelled.
  preview   preview_connect_code: GET (never deletes)
  lapse    the key's TTL (CONNECT_LINK_TTL_MINUTES) running out
"""

from typing import Literal

Tap = Literal["a", "b"]

stored = True
lapsed = False
admitted = 0
admitted_after_lapse = False
previews = 0

phase: dict[str, str] = {"a": "idle", "b": "idle"}


def start(tap: Tap) -> None:
    if phase[tap] != "idle":
        return
    phase[tap] = "open"


def open_link(tap: Tap) -> None:
    global stored, admitted, admitted_after_lapse
    if phase[tap] != "open":
        return
    if stored:
        stored = False
        admitted += 1
        admitted_after_lapse = admitted_after_lapse or lapsed
    phase[tap] = "done"


def preview() -> None:
    global previews
    if previews >= 1:
        return
    previews += 1


def lapse() -> None:
    global stored, lapsed
    if not stored:
        return
    stored = False
    lapsed = True


def one_open_per_link() -> bool:
    return admitted <= 1


def an_expired_link_admits_nobody() -> bool:
    return not admitted_after_lapse
