"""Rule auth.paywall_deny_by_default: list every mounted route the paid-only gate lets through for free.

Run from apps/api (the app mounts app/static relative to it), no services needed:
  cd apps/api && uv run --frozen --package gaia --group verification python ../../verification/python-protocols/auth_paywall_gate/probe_free_routes.py
Real: the mounted app and entitlement_allowlist.is_free_path. It prints; whether each prefix deserves to be free is a review call.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

# isort: split
from fastapi.routing import iter_route_contexts

from app.api.v1.middleware.entitlement_allowlist import FREE_PATH_PREFIXES, is_free_path
from app.main import app

mounted = {ctx.path for ctx in iter_route_contexts(app.routes)}
free = sorted(path for path in mounted if is_free_path(path))
print(f"mounted routes: {len(mounted)}, free: {len(free)}")
by_prefix: dict[str, list[str]] = {}
for path in free:
    owner = next((prefix for prefix in FREE_PATH_PREFIXES if path.startswith(prefix)), "exact")
    by_prefix.setdefault(owner, []).append(path)
for prefix, paths in by_prefix.items():
    shown = paths if len(paths) <= 4 else [*paths[:3], "..."]
    print(f"{prefix}  ({len(paths)})  {shown}")
