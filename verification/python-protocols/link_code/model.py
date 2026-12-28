"""One-tap platform link codes: a code links an account at most once, and a refused tap can be retried.

Rules: (1) the link's side effects (complete_platform_link: the link row, the greeting) run at most
once per code; (2) a tap refused before linking leaves the code redeemable: once every tap ended
with no link written, the code's record is still there (unless its TTL ran out) and nobody holds
its claim; (3) a tap is
told the code expired only when it was spent or is gone.

Why: Telegram resends /start and mobile clients re-fire deep links, so two taps of one code race.
A double run greets the user twice; a refused tap that burns the code strands them mid-onboarding.

Code, one atomic step per await (apps/api/app/):
  start        api/v1/endpoints/bot_links.py:291 _redeem_offer, two yeses to one offered code
  set_nx       services/platform_link_code_service.py:186 SET claim 1 NX EX 300 (3 attempts, :185)
  get_claim    :197 GET claim on a lost SET NX: "1" twin in flight, "spent" spent, gone -> retry;
               503 after the last attempt (:203)
  get_payload  :210 GET the code's record; gone -> release (:212)
  link         bot_links.py:338 require_platform_plan (refused -> release, :368) then
               :352 complete_platform_link (PostLinkSideEffectError after the link, :359)
  release      :219 DEL claim
  spend_marker :232 SET claim spent EX ttl (discard_platform_link_code)
  spend_record :240 DEL the code's record
  resolve      bot_links.py:304 resolve_bot_user: is this platform account already linked?
  lapse        the code record's TTL running out before a tap
Not modelled: the offer before the yes (one Redis read, dropped after a link), and a process dying between the link and the spend (the claim's 5-minute TTL is the
recovery net there).
"""

from typing import Literal

Tap = Literal["a", "b"]
Scenario = Literal["links", "refused", "fails_after_link"]
MAX_ATTEMPTS = 3

claim = ""  # "" | held | spent
code_exists = True
links = 0
linked = False
lapsed = False

phase: dict[str, str] = {"a": "idle", "b": "idle"}
scenario: dict[str, str] = {"a": "", "b": ""}
tries: dict[str, int] = {"a": 0, "b": 0}
in_flight: dict[str, bool] = {"a": False, "b": False}
answer: dict[str, str] = {"a": "", "b": ""}


def start(tap: Tap, what: Scenario) -> None:
    if phase[tap] != "idle":
        return
    scenario[tap] = what
    phase[tap] = "set_nx"


def set_nx(tap: Tap) -> None:
    global claim
    if phase[tap] != "set_nx":
        return
    tries[tap] += 1
    if claim == "":
        claim = "held"
        phase[tap] = "get_payload"
        return
    phase[tap] = "get_claim"


def get_claim(tap: Tap) -> None:
    if phase[tap] != "get_claim":
        return
    if claim != "":
        in_flight[tap] = claim == "held"
        phase[tap] = "resolve"
        return
    if tries[tap] >= MAX_ATTEMPTS:
        answer[tap] = "busy"
        phase[tap] = "done"
        return
    phase[tap] = "set_nx"


def get_payload(tap: Tap) -> None:
    if phase[tap] != "get_payload":
        return
    if code_exists:
        phase[tap] = "link"
        return
    phase[tap] = "release_gone"


def link(tap: Tap) -> None:
    global links, linked
    if phase[tap] != "link":
        return
    if scenario[tap] == "refused":
        phase[tap] = "release_refused"
        return
    links += 1
    linked = True
    phase[tap] = "spend_marker"


def release(tap: Tap) -> None:
    global claim
    if phase[tap] == "release_refused":
        claim = ""
        answer[tap] = "refused"
        phase[tap] = "done"
        return
    if phase[tap] == "release_gone":
        claim = ""
        phase[tap] = "resolve"


def spend_marker(tap: Tap) -> None:
    global claim
    if phase[tap] != "spend_marker":
        return
    claim = "spent"
    phase[tap] = "spend_record"


def spend_record(tap: Tap) -> None:
    global code_exists
    if phase[tap] != "spend_record":
        return
    code_exists = False
    answer[tap] = "linked" if scenario[tap] == "links" else "raised_after_link"
    phase[tap] = "done"


def resolve(tap: Tap) -> None:
    if phase[tap] != "resolve":
        return
    if linked or in_flight[tap]:
        answer[tap] = "linked_without_acting"
    else:
        answer[tap] = "expired"
    phase[tap] = "done"


def lapse() -> None:
    global code_exists, lapsed
    if not code_exists or links > 0:
        return
    code_exists = False
    lapsed = True


def links_at_most_once() -> bool:
    return links <= 1


def a_refused_code_stays_redeemable() -> bool:
    ended = phase["a"] in ("idle", "done") and phase["b"] in ("idle", "done")
    refused = answer["a"] == "refused" or answer["b"] == "refused"
    return not (ended and refused and links == 0) or ((code_exists or lapsed) and claim == "")


def expired_only_when_spent_or_gone() -> bool:
    expired = answer["a"] == "expired" or answer["b"] == "expired"
    return not expired or not code_exists or claim == "spent"
