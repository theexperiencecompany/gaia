"""Fingerprint of the task a playbook was written for.

A playbook freezes the calls that did what one particular task asked. When the user edits what it
asks, the frozen calls answer a question nobody asked any more, so the hash is compared before a
replay and a mismatch sends the run back to the agent.
"""

import hashlib
import json
from typing import Final

#: As the migration that rewrote the first ones joined them.
_COMPACT: Final = (",", ":")


def task_hash(title: str, body: str | None) -> str:
    """Return a stable digest of what a task asks for: its words, not how it starts or is told."""
    asked = json.dumps([title, body or ""], ensure_ascii=False, separators=_COMPACT)
    return hashlib.sha256(asked.encode()).hexdigest()
