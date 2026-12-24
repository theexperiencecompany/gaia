"""Where a proactive message went: the property kinds every proactive delivery event shares.

A message GAIA sends on its own (a fired reminder, a workflow result, a tracked
todo's result, an unnamed agent notification) goes to one place. These name
that place and the rule that chose it, so routing is measurable on each event.
"""

from typing import Literal, TypedDict

#: A chat app (Telegram, WhatsApp, ...), the user's phone by push, or the GAIA app itself.
ProactiveDestinationKind = Literal["chat_app", "phone", "in_app"]

#: Why: it led the user's order, or no phone or chat app was usable.
ProactiveDestinationBasis = Literal["priority", "no_chat_app"]


class ProactiveDestination(TypedDict):
    """The destination properties of a delivery event; both None when the destination was never resolved."""

    destination: ProactiveDestinationKind | None
    destination_basis: ProactiveDestinationBasis | None


__all__ = ["ProactiveDestination", "ProactiveDestinationBasis", "ProactiveDestinationKind"]
