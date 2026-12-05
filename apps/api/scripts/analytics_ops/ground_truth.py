"""Postgres ground truth for analytics_ops, read through a URL the caller exports; nothing here writes.

The reads go through the app's repositories on an engine pointed at ANALYTICS_POSTGRES_URL. Give
it a read-only role: the engine migrates on connect, which is a no-op on a database already at
head and fails loud, writing nothing, on one that is behind this checkout.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
import os
from typing import TypeVar
from urllib.parse import urlsplit

from app.config.settings import settings
from app.db.postgresql import run_with_postgres

from .posthog_api import TargetName

POSTGRES_URL_ENV = "ANALYTICS_POSTGRES_URL"
# The hosts a local stack's Postgres answers on: the shell, and the compose service name.
LOCAL_POSTGRES_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "postgres"})

_T = TypeVar("_T")


def analytics_postgres_url() -> str:
    """Return ANALYTICS_POSTGRES_URL; exit 1 naming the variable when it is unset."""
    url = os.environ.get(POSTGRES_URL_ENV)
    if not url:
        raise SystemExit(
            f"{POSTGRES_URL_ENV} is not set. Export a read-only Postgres URL: local is "
            "postgresql://postgres:postgres@localhost:5432/langgraph; for prod, build it in the "
            "shell from the read-only role's credentials, never in a file."
        )
    return url


def read_truth(work: Coroutine[object, object, _T]) -> _T:
    """Run a ground-truth read against ANALYTICS_POSTGRES_URL and return its result."""
    settings.POSTGRES_URL = analytics_postgres_url()
    return asyncio.run(run_with_postgres(work))


def require_postgres_for(target: TargetName, url: str) -> None:
    """Exit 1 unless the Postgres at url is the deployment target's PostHog project tracks.

    The e2e project tracks the local stack and prod tracks the remote database; a mismatch
    matches one deployment's users to the other's persons.
    """
    netloc = urlsplit(url).netloc.rsplit("@", 1)[-1]
    hosts = {urlsplit(f"//{host}").hostname or "" for host in netloc.split(",")}
    local = hosts <= LOCAL_POSTGRES_HOSTS
    if (target is TargetName.PROD) == local:
        expected = "a remote prod" if target is TargetName.PROD else "a local"
        raise SystemExit(
            f"refusing to write to the {target.value} project from Postgres at {sorted(hosts)}: "
            f"{POSTGRES_URL_ENV} must point at {expected} Postgres"
        )
