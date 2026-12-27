"""What the CDP gate stopped, and the exact actions the API has since allowed: one session's record.

A refusal is kept here, on the host, under an id the sandbox only relays: the API reads
what was stopped from the host itself, so the model can neither forge nor reword what
the user is asked to approve. A permit opens exactly one stopped action, once.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
import hashlib
import secrets
import textwrap
import time

from app.browser_host.sandbox_wire import RefusalKind
from app.browser_host.wire import RefusalInfo
from app.constants.browser import BROWSER_REFUSAL_SUMMARY_MAX_CHARS, IrreversibleKind, UserOnlyStep

#: Refusals a session keeps; the oldest goes first. A cell stops at its first refusal.
_REFUSALS_KEPT = 32
#: How long a permit stays usable: the stopped cell is rerun right after the approval.
PERMIT_TTL_SECONDS = 120.0


class PermitAction(StrEnum):
    """What a permit lets through."""

    CLICK = "click"
    ENTER = "enter"
    SPACE = "space"
    #: Answering OK to a dialog.
    DIALOG = "dialog"
    #: One piece of page JavaScript.
    CODE = "code"
    #: Page JavaScript on a page holding a secret: it stands until it lapses.
    SECRET_READ = "secret_read"  # nosec B105 -- a permit action name, not a credential


def code_hash(code: str) -> str:
    """Return the key a piece of page JavaScript is permitted under."""
    return hashlib.sha256(code.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class SecretDocument:
    """A document GAIA typed a secret into: its frame and the load that made it."""

    frame_id: str
    loader_id: str


@dataclass(frozen=True, slots=True)
class PermitKey:
    """One exact action: a press or key on an element, a dialog answer, or one piece of JavaScript."""

    #: The page target the action is on, so a permit outlives the connection that was refused.
    page: str
    action: PermitAction
    #: The element's backendNodeId, or the code's hash; "" for a dialog.
    subject: str


@dataclass(frozen=True, slots=True)
class Held:
    """What whoever decides on a stopped step is told: the page JavaScript, or the control a press would reach (JSON), and its price."""

    code: str = ""
    control: str = ""
    #: The page's lines that name money or the card.
    money: Sequence[str] = ()


@dataclass(frozen=True, slots=True)
class Refusal:
    """One stopped command, as the gate saw it."""

    refusal_id: str
    kind: RefusalKind
    #: What it would have done, in the user's words ("Click "Submit application"").
    summary: str
    #: The page it happened on.
    url: str
    #: What a NEEDS_APPROVAL step commits; None when its words name no final step.
    final: IrreversibleKind | None
    #: Which step only the user takes, for a USER_ONLY refusal.
    user_only: UserOnlyStep | None
    #: The page JavaScript a NEEDS_CHECK refusal holds, "" otherwise.
    code: str
    #: The control a NEEDS_CHECK press would reach, described for the judge as JSON, "" otherwise.
    control: str
    #: The permit that would let it through; None when it can never be permitted.
    permit: PermitKey | None
    #: For a payment, or a step that may prove one, the page's lines that name money or the card at the stop.
    money: tuple[str, ...] = ()

    def info(self) -> RefusalInfo:
        """Return the refusal as the API reads it: its permit only as whether one can be given."""
        return RefusalInfo(
            refusal_id=self.refusal_id,
            kind=self.kind,
            summary=self.summary,
            url=self.url,
            final=self.final,
            user_only=self.user_only,
            code=self.code,
            control=self.control,
            permittable=self.permit is not None,
            money=list(self.money),
        )


@dataclass(slots=True)
class GateRecord:
    """A session's refusals and live permits."""

    refusals: OrderedDict[str, Refusal] = field(default_factory=OrderedDict)
    permits: dict[PermitKey, float] = field(default_factory=dict)
    #: The permits the user approved; one a harmless verdict opened never answers a dialog.
    approved: set[PermitKey] = field(default_factory=set)

    def refuse(
        self,
        kind: RefusalKind,
        summary: str,
        *,
        url: str = "",
        step: IrreversibleKind | UserOnlyStep | None = None,
        held: Held = Held(),
        permit: PermitKey | None = None,
    ) -> Refusal:
        """Keep a refusal of the final or user-only step it names and return it, dropping the oldest past the limit."""
        refusal = Refusal(
            refusal_id=secrets.token_urlsafe(9),
            kind=kind,
            summary=_bounded(summary),
            url=url,
            final=step if isinstance(step, IrreversibleKind) else None,
            user_only=step if isinstance(step, UserOnlyStep) else None,
            code=held.code,
            control=held.control,
            money=tuple(held.money),
            permit=permit,
        )
        self.refusals[refusal.refusal_id] = refusal
        while len(self.refusals) > _REFUSALS_KEPT:
            self.refusals.popitem(last=False)
        return refusal

    def judge(self, refusal_id: str, final: IrreversibleKind, summary: str) -> Refusal:
        """Record that a held step is a final one: it now waits on the user's approval.

        KeyError when the refusal is unknown or was not held for a check.
        """
        held = self.refusals[refusal_id]
        if held.kind is not RefusalKind.NEEDS_CHECK:
            raise KeyError(refusal_id)
        judged = replace(
            held, kind=RefusalKind.NEEDS_APPROVAL, final=final, summary=_bounded(summary)
        )
        self.refusals[refusal_id] = judged
        return judged

    def permit(self, refusal_id: str) -> Refusal:
        """Open the one action a refusal stopped; raise KeyError when it is unknown or never permitted."""
        refusal = self.refusals[refusal_id]
        if refusal.permit is None:
            raise KeyError(refusal_id)
        self.permits[refusal.permit] = time.monotonic() + PERMIT_TTL_SECONDS
        if refusal.kind is RefusalKind.NEEDS_APPROVAL:
            self.approved.add(refusal.permit)
        else:
            self.approved.discard(refusal.permit)
        return refusal

    def holds(self, key: PermitKey) -> bool:
        """Whether a permit for this action stands, without spending it."""
        deadline = self.permits.get(key)
        return deadline is not None and deadline >= time.monotonic()

    def take(self, key: PermitKey) -> bool:
        """Spend the permit for this exact action; False when there is none or it lapsed."""
        deadline = self.permits.pop(key, None)
        return deadline is not None and deadline >= time.monotonic()

    def follow_with_dialog(self, key: PermitKey) -> None:
        """Let the confirm a step the user approved opens be answered OK: they approved the step, not half of it."""
        if key not in self.approved:
            return
        self.approved.discard(key)
        self.permits[dialog_permit(key.page)] = time.monotonic() + PERMIT_TTL_SECONDS

    def end_dialog_follow(self, page: str) -> None:
        """Close what follow_with_dialog opened once the step's dispatch is over: a later confirm asks again."""
        self.permits.pop(dialog_permit(page), None)


def _bounded(summary: str) -> str:
    return textwrap.shorten(summary, BROWSER_REFUSAL_SUMMARY_MAX_CHARS, placeholder="…")


def dialog_permit(page: str) -> PermitKey:
    """Return the permit to answer OK to a dialog on page."""
    return PermitKey(page, PermitAction.DIALOG, "")
