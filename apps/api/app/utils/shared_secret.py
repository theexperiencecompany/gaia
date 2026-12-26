"""Checking a secret this deployment shares with one caller, such as a scraper or a dashboard."""

import secrets


def holds_secret(presented: str | None, expected: str | None) -> bool:
    """Whether a caller presented the secret, in constant time; nobody holds one that is unset or blank."""
    if presented is None or not expected:
        return False
    return secrets.compare_digest(presented.encode(), expected.encode())
