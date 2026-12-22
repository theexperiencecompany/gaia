"""Deterministic hints over fetched mail: areas a quick scan thinks a message touches.

A hint is only a nudge for the Inbox desk's LLM to look closely at a message (and
not skip it as automated noise). It never decides anything, extracts no truth and
performs no action. Each area adds its own small pack of word shapes; the
scanner returns flat "area:tag" strings in a stable order.
"""

import re

_HINT_PACKS: tuple[tuple[str, tuple[tuple[str, tuple[str, ...]], ...]], ...] = (
    (
        "crm",
        (
            (
                "lead",
                (
                    "new lead",
                    "lead",
                    "prospect",
                    "demo request",
                    "requested a demo",
                    "inbound inquiry",
                    "contact form",
                    "website form",
                    "sales inquiry",
                ),
            ),
            (
                "deal",
                (
                    "deal",
                    "opportunity",
                    "pipeline",
                    "proposal",
                    "quote",
                    "rfp",
                    "contract",
                    "renewal",
                    "negotiation",
                    "close date",
                ),
            ),
            (
                "contact",
                (
                    "new contact",
                    "contact details",
                    "introduced me to",
                    "please reach out to",
                    "warm introduction",
                ),
            ),
        ),
    ),
    (
        "tasks",
        (
            (
                "deadline",
                (
                    "deadline",
                    "due by",
                    "submit by",
                    "must be submitted",
                    "action required",
                    "respond by",
                    "please confirm",
                    "approval needed",
                    "sign and return",
                    "sign this",
                ),
            ),
        ),
    ),
    (
        "money",
        (
            (
                "payment",
                (
                    "payment due",
                    "pay your bill",
                    "bill due",
                    "invoice",
                    "amount due",
                    "overdue",
                    "failed payment",
                    "declined card",
                    "insufficient funds",
                    "billing",
                ),
            ),
            (
                "renewal",
                ("renewal", "renew", "expires", "expiring", "subscription renews", "auto-renew"),
            ),
        ),
    ),
    (
        "shipping",
        (
            (
                "package",
                (
                    "tracking number",
                    "out for delivery",
                    "shipment",
                    "package",
                    "parcel",
                    "delivered",
                    "order shipped",
                    "delivery update",
                ),
            ),
        ),
    ),
    (
        "security",
        (
            (
                "account",
                (
                    "suspicious sign-in",
                    "new sign-in",
                    "new device",
                    "password changed",
                    "account locked",
                    "account suspended",
                    "verification code",
                    "unauthorized",
                    "two-factor",
                    "recovery",
                ),
            ),
        ),
    ),
)

_HINT_PATTERNS: tuple[tuple[str, str, tuple[tuple[str, re.Pattern[str]], ...]], ...] = tuple(
    (
        area,
        tag,
        tuple(
            (phrase, re.compile(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])"))
            for phrase in phrases
        ),
    )
    for area, tags in _HINT_PACKS
    for tag, phrases in tags
)


def mail_hints(*, subject: str, snippet: str = "", body: str | None = None) -> tuple[str, ...]:
    """Return area:tag hints for one mail in a stable order; empty when nothing matched."""
    body_text = body or ""  # pragma: no mutate — an empty body adds nothing a hint can match
    text = " ".join(part for part in (subject, snippet, body_text) if part).lower()
    found: list[str] = []
    for area, tag, patterns in _HINT_PATTERNS:
        if any(pattern.search(text) for _, pattern in patterns):
            found.append(f"{area}:{tag}")
    return tuple(dict.fromkeys(found))
