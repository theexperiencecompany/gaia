"""Per-session host paths.

Internal-to-the-sessions package: session_base is session_root with the
mount-required half of the safety contract, enforced exactly once.
"""

from __future__ import annotations

from app.services.storage.juicefs import _require_mount, session_root
from app.services.storage.workspace_path import WorkspacePath


def session_base(user_id: str, conv_id: str) -> WorkspacePath:
    """Return the validated session path; raises JuiceFSUnavailable if unmounted."""
    _require_mount()
    return session_root(user_id, conv_id)
