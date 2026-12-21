"""A non-ASCII character in a sandbox execute token's signature crashes the route with a TypeError, not a 401.

Run from the repo root:
  uv run --frozen --package gaia --group verification python verification/python-protocols/awaiting_founder/auth_sandbox_token/repro.py
Real: claims_from_authorization -> verify_execute_token (its HMAC compare). Stubbed: the signing secret.
"""

from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.services.sandbox import execute_token
from app.utils.errors import AppError

ANSWERS = []
with patch.object(execute_token, "_secret", lambda: b"k" * 32):
    for header in ("Bearer abc.def", "Bearer abc.d\u00e9"):
        try:
            execute_token.claims_from_authorization(header)
        except AppError as refused:
            ANSWERS.append((header, f"AppError {refused.status_code}"))
        except Exception as crashed:
            ANSWERS.append((header, f"{type(crashed).__name__}: {crashed}"))
for header, answer in ANSWERS:
    print(f"{header!r} -> {answer}")
broken = any("TypeError" in answer for _, answer in ANSWERS)
print(
    "REPRODUCED: a bad token answers with a crash (HTTP 500), not 401"
    if broken
    else "not reproduced"
)
sys.exit(0 if broken else 1)
