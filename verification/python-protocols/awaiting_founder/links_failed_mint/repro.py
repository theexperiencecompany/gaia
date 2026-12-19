"""A shared file whose bytes cannot be stored fails the tool call that wrote it, not just its link.

Run from the repo root, under `bash scripts/ci/test-services.sh exec --`:
  uv run --frozen --package gaia --group verification python verification/python-protocols/awaiting_founder/links_failed_mint/repro.py
Real: attach_link, share, publish and the short_links repository over a migrated Postgres. Stubbed at
their seams (inputs, not state): the file read from the workspace and the blob store's put, which
raises as an unreachable store would.
"""

import asyncio
from dataclasses import replace
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[4] / "apps" / "api"))
sys.path.insert(0, str(HERE.parents[2]))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

# isort: split
from harness.interleave import Scheduler
from harness.postgres import gated_postgres

from app.db.repositories.errors import RepositoryError
from app.models.short_link_models import ShortLinkTargetType, WorkspaceFileTarget
from app.services.links import service
from app.services.links.registry import REGISTRY
from app.services.links.spec import SnapshotSource
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.ids import new_object_id

TARGET = WorkspaceFileTarget(
    type=ShortLinkTargetType.WORKSPACE_FILE, conversation_id="conv-1", path="report.md"
)


async def read_file(_owner: str, _target: object) -> SnapshotSource:
    return SnapshotSource(
        filename="report.md", declared_mime="text/markdown", size_bytes=5, data=b"hello"
    )


class UnreachableStore:
    async def put(self, *_args: object, **_kwargs: object) -> None:
        raise OSError("blob store unreachable")


class WorkingStore:
    async def put(self, *_args: object, **_kwargs: object) -> None:
        return None

    async def delete(self, *_args: object, **_kwargs: object) -> None:
        return None


async def attempt(label: str, user_id: str) -> str:
    try:
        link = await service.attach_link(user_id, TARGET)
    except Exception as error:
        print(f"{label}: attach_link RAISED {type(error).__name__}: {error}")
        return "raised"
    print(f"{label}: attach_link returned {link}")
    return "returned"


async def main() -> int:
    user_id = new_object_id()
    registry = {
        **REGISTRY,
        ShortLinkTargetType.WORKSPACE_FILE: replace(
            REGISTRY[ShortLinkTargetType.WORKSPACE_FILE], source=read_file
        ),
    }
    async with gated_postgres(Scheduler()) as db:
        await db.execute("INSERT INTO users (id, email) VALUES ($1, $2)", user_id, "o@example.com")
        with (
            patch.object(service, "REGISTRY", registry),
            analytics_context(worker_context(Trigger.SYSTEM)),
            patch.object(service, "capture"),
            patch("app.services.links.content.capture"),
        ):
            with patch("app.services.links.content.link_content_store", lambda: UnreachableStore()):
                blob = await attempt("blob store down  ", user_id)
            with (
                patch("app.services.links.content.link_content_store", lambda: WorkingStore()),
                patch.object(
                    service.short_link_repository,
                    "insert_unless_taken",
                    side_effect=RepositoryError("insert failed"),
                ),
            ):
                row = await attempt("link row insert fails", user_id)
    print(
        "REPRODUCED: a storage failure escapes attach_link and fails the message that carries the link"
        if blob == "raised" and row == "returned"
        else "not reproduced"
    )
    return 0 if blob == "raised" and row == "returned" else 1


sys.exit(asyncio.run(main()))
