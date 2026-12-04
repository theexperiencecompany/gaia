"""What a Jev burst says in browser_act's answer: the actions it took, or why it stopped short.

Written from the burst's own record; the page itself is in the snapshot browser_act answers with.
"""

from __future__ import annotations

from app.services.browser.jev.loop import BurstResult


def burst_line(result: BurstResult) -> str:
    """Say what the burst did, action by action, so a field Jev missed or mistook shows."""
    taken = "; ".join(step.describe() for step in result.steps) or "none"
    return f"Jev filled these in one burst. Its actions: {taken}."


def stopped_line(result: BurstResult) -> str:
    """Say that the burst stopped before the fields were filled, so they ran one at a time instead."""
    return (
        f"Jev stopped before filling every field ({result.stop.value}: {result.detail}); "
        "the steps then ran one at a time."
    )
