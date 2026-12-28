"""Brutal unit tests for event-driven workspace materialization.

Covers the pieces that moved per-user workspace work off the chat turn:
- workspace_sync.sync_stale_user_workspaces (the startup/CLI bulk sync)
- workspace_sync.init_system_subtree / resync_stale_user_workspaces
- integrations_fs.sync_user_integrations (connect/disconnect VFS sync)
- user_integrations.get_connected_integration_ids (the shared filter)
- the connect-path wiring in update_user_integration_status
- the registration-path wiring in oauth_service.store_user_info

The JuiceFS + Postgres boundaries are mocked; these test decision logic to its
limits (no mount, empty sets, stale vs current markers, force, partial
failure, new-vs-existing user), not the filesystem.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.integrations import IntegrationStatus
from app.constants.user_activity import ActivityStatus
from app.db.repositories.user_integrations import ConnectTransition
from app.models.integration_models import UserIntegrationDocument
from app.models.user_models import UserDocument
from app.services.integrations import user_integrations
from app.services.integrations.user_integration_status import update_user_integration_status
from app.services.integrations.user_integrations import (
    get_connected_integration_ids,
    get_user_integration_records,
)
from app.services.integrations_fs import sync_user_integrations
from app.services.oauth.oauth_service import store_user_info
from app.services.storage import juicefs
from app.services.storage.workspace_path import WorkspacePath
from app.services.workspace_sync import (
    WorkspaceSyncResult,
    init_system_subtree,
    resync_stale_user_workspaces,
    sync_stale_user_workspaces,
)
from tests.integration_account_factories import make_integration_record

WS = "app.services.workspace_sync"
IFS = "app.services.integrations_fs"
UINT = "app.services.integrations.user_integrations"
USTATUS = "app.services.integrations.user_integration_status"
OAUTH = "app.services.oauth.oauth_service"
NEW_USER_ID = "6812f0b3c9a14e2b7d5a91c1"
EXISTING_USER_ID = "6812f0b3c9a14e2b7d5a91c2"
JFS = "app.services.storage.juicefs"


# _is_mounted must require a REAL mountpoint, not just an existing dir — a
# never-converged mount over a pre-created /mnt/jfs would silently route
# writes to local disk.


def test_is_mounted_rejects_plain_existing_dir(tmp_path):
    # tmp_path exists and is a directory, but is NOT a mountpoint.
    with patch.object(juicefs, "_mount_root", return_value=tmp_path):
        assert juicefs._is_mounted() is False


def test_is_mounted_false_for_missing_path():
    with patch.object(juicefs, "_mount_root", return_value=Path("/no/such/mount/xyz123")):
        assert juicefs._is_mounted() is False


# ---------------------------------------------------------------------------
# workspace_sync.sync_stale_user_workspaces
# ---------------------------------------------------------------------------


@pytest.fixture
def wsync():
    """Patch every external dependency of sync_stale_user_workspaces."""
    with (
        patch(f"{WS}._is_mounted", return_value=True) as is_mounted,
        patch(f"{WS}.library_hash", return_value="HASH_CURRENT"),
        patch(
            f"{WS}.user_workspace_path", side_effect=lambda uid: WorkspacePath(Path(f"/fake/{uid}"))
        ),
        patch(f"{WS}.read_skills_marker") as read_marker,
        patch(f"{WS}.provision_user_workspace", new_callable=AsyncMock) as provision,
        patch(
            f"{WS}.get_connected_integration_ids",
            new_callable=AsyncMock,
            return_value={"gmail"},
        ) as connected,
        patch(f"{WS}.user_repository") as users,
    ):
        by_status: dict[ActivityStatus, list[str]] = {}
        users.find_activity_rows = AsyncMock(
            side_effect=lambda status: [
                SimpleNamespace(id=uid) for uid in by_status.get(status, [])
            ]
        )
        users.list_all_ids = AsyncMock()

        def set_active(ids: list[str]) -> None:
            by_status[ActivityStatus.ACTIVE] = ids

        yield SimpleNamespace(
            is_mounted=is_mounted,
            read_marker=read_marker,
            provision=provision,
            connected=connected,
            by_status=by_status,
            find_by_status=users.find_activity_rows,
            all_ids=users.list_all_ids,
            set_active=set_active,
        )


async def test_the_marker_is_read_from_the_users_own_workspace(wsync):
    wsync.set_active(["u1"])
    wsync.read_marker.return_value = "HASH_CURRENT"

    await _run_sync()

    wsync.read_marker.assert_called_once_with(WorkspacePath(Path("/fake/u1")))


async def _run_sync(**kwargs):
    return await sync_stale_user_workspaces(**kwargs)


async def test_no_mount_short_circuits(wsync):
    wsync.is_mounted.return_value = False
    result = await _run_sync()
    assert result == WorkspaceSyncResult(scanned=0, synced=0, skipped=0)
    wsync.find_by_status.assert_not_called()
    wsync.provision.assert_not_called()


async def test_all_stale_provisioned(wsync):
    wsync.set_active(["u1", "u2"])
    wsync.read_marker.side_effect = ["OLD", "OLD"]
    result = await _run_sync()
    assert result == WorkspaceSyncResult(scanned=2, synced=2, skipped=0)
    assert wsync.provision.await_count == 2


async def test_current_marker_skipped(wsync):
    wsync.set_active(["u1", "u2"])
    wsync.read_marker.side_effect = ["HASH_CURRENT", "HASH_CURRENT"]
    result = await _run_sync()
    assert result == WorkspaceSyncResult(scanned=2, synced=0, skipped=2)
    wsync.provision.assert_not_called()


async def test_mixed_stale_and_current(wsync):
    wsync.set_active(["fresh", "stale"])
    wsync.read_marker.side_effect = ["HASH_CURRENT", "OLD"]
    result = await _run_sync()
    assert result == WorkspaceSyncResult(scanned=2, synced=1, skipped=1)
    wsync.provision.assert_awaited_once_with("stale", {"gmail"})


async def test_force_ignores_marker(wsync):
    wsync.set_active(["u1", "u2"])
    # read_marker must never be consulted when force=True
    wsync.read_marker.side_effect = AssertionError("marker read despite force")
    result = await _run_sync(force=True)
    assert result == WorkspaceSyncResult(scanned=2, synced=2, skipped=0)


async def test_one_user_failure_does_not_abort_batch(wsync):
    wsync.set_active(["bad", "good"])
    wsync.read_marker.side_effect = ["OLD", "OLD"]
    wsync.provision.side_effect = [RuntimeError("boom"), None]
    result = await _run_sync()
    # 'bad' raised, 'good' still provisioned; neither aborts the run.
    assert result == WorkspaceSyncResult(scanned=2, synced=1, skipped=0)
    assert wsync.provision.await_count == 2


async def test_active_only_false_uses_all_users(wsync):
    wsync.all_ids.return_value = ["a", "b", "c"]
    wsync.read_marker.side_effect = ["OLD", "OLD", "OLD"]
    result = await _run_sync(active_only=False)
    assert result.scanned == 3
    wsync.all_ids.assert_awaited_once()
    wsync.find_by_status.assert_not_called()


async def test_active_only_syncs_active_and_idle_but_never_dormant(wsync):
    wsync.by_status[ActivityStatus.ACTIVE] = ["active"]
    wsync.by_status[ActivityStatus.IDLE] = ["idle"]
    wsync.by_status[ActivityStatus.DORMANT] = ["dormant"]
    wsync.read_marker.side_effect = ["OLD", "OLD"]
    result = await _run_sync()
    assert result == WorkspaceSyncResult(scanned=2, synced=2, skipped=0)
    provisioned = [c.args[0] for c in wsync.provision.await_args_list]
    assert provisioned == ["active", "idle"]


async def test_empty_user_set(wsync):
    wsync.set_active([])
    result = await _run_sync()
    assert result == WorkspaceSyncResult(scanned=0, synced=0, skipped=0)
    wsync.provision.assert_not_called()


async def test_provision_receives_connected_ids(wsync):
    wsync.set_active(["u1"])
    wsync.read_marker.side_effect = ["OLD"]
    wsync.connected.return_value = {"slack", "notion"}
    await _run_sync()
    wsync.provision.assert_awaited_once_with("u1", {"slack", "notion"})


# ---------------------------------------------------------------------------
# workspace_sync startup wrappers
# ---------------------------------------------------------------------------


async def test_init_system_subtree_waits_for_mount_then_materializes():
    calls = []
    aget = AsyncMock(side_effect=lambda name: calls.append(("mount", name)))
    subtree = AsyncMock(side_effect=lambda: calls.append(("subtree",)))
    with (
        patch(f"{WS}.providers", SimpleNamespace(aget=aget)),
        patch(f"{WS}.ensure_system_subtree", subtree),
    ):
        await init_system_subtree()
    assert calls == [("mount", "juicefs_mount"), ("subtree",)]


async def test_resync_runs_active_only():
    with (
        patch(f"{WS}.providers", SimpleNamespace(aget=AsyncMock())),
        patch(f"{WS}.sync_stale_user_workspaces", new_callable=AsyncMock) as sync,
    ):
        await resync_stale_user_workspaces()
    sync.assert_awaited_once_with(active_only=True)


# ---------------------------------------------------------------------------
# integrations_fs.sync_user_integrations
# ---------------------------------------------------------------------------


async def test_sync_user_integrations_materializes_connected_set():
    with (
        patch(
            f"{IFS}.get_connected_integration_ids",
            new_callable=AsyncMock,
            return_value={"gmail", "slack"},
        ),
        patch(f"{IFS}.materialize_user_integrations", new_callable=AsyncMock) as mat,
    ):
        rc = await sync_user_integrations("user-1")
    assert rc == 0
    mat.assert_awaited_once_with("user-1", {"gmail", "slack"})


async def test_sync_user_integrations_empty_set_still_materializes():
    """A full disconnect leaves an empty set — must still rewrite the catalog."""
    with (
        patch(
            f"{IFS}.get_connected_integration_ids",
            new_callable=AsyncMock,
            return_value=set(),
        ),
        patch(f"{IFS}.materialize_user_integrations", new_callable=AsyncMock) as mat,
    ):
        await sync_user_integrations("user-1")
    mat.assert_awaited_once_with("user-1", set())


# ---------------------------------------------------------------------------
# get_connected_integration_ids — the shared filter
# ---------------------------------------------------------------------------


def _record(integration_id: str, status: IntegrationStatus) -> UserIntegrationDocument:
    return make_integration_record(
        user_id="u", integration_id=integration_id, primary=None, status=status
    )


def _statuses(records: list[UserIntegrationDocument]) -> dict[str, IntegrationStatus]:
    return {record.integration_id: record.status for record in records}


@pytest.mark.parametrize(
    "docs, expected",
    [
        ([], set()),
        ([("gmail", IntegrationStatus.CONNECTED)], {"gmail"}),
        ([("gmail", IntegrationStatus.CREATED)], set()),
        ([("gmail", IntegrationStatus.EXPIRED)], set()),
        ([("x", IntegrationStatus.CONNECTED), ("x", IntegrationStatus.CONNECTED)], {"x"}),
        (
            [
                ("a", IntegrationStatus.CONNECTED),
                ("b", IntegrationStatus.CREATED),
                ("c", IntegrationStatus.CONNECTED),
            ],
            {"a", "c"},
        ),
    ],
)
async def test_get_connected_integration_ids_filter(
    docs: list[tuple[str, IntegrationStatus]], expected: set[str]
) -> None:
    with patch(
        f"{UINT}.get_user_integration_records",
        new_callable=AsyncMock,
        return_value=[_record(iid, status) for iid, status in docs],
    ):
        assert await get_connected_integration_ids("u") == expected


@asynccontextmanager
async def _stale_posthog_credential() -> AsyncGenerator[MagicMock]:
    """Workspace seams with posthog connected in the integrations table but dead in the provider."""
    record = _record("posthog", IntegrationStatus.CONNECTED)

    async def _list_for_user(user_id: str) -> list[UserIntegrationDocument]:
        return [record] if user_id == "u" else []

    with (
        patch(
            f"{UINT}.user_integration_repository.list_for_user",
            new_callable=AsyncMock,
            side_effect=_list_for_user,
        ),
        patch(f"{UINT}.MCPTokenStore", create=True) as token_store_class,
    ):
        token_store_class.return_value.are_connected = AsyncMock(return_value={"posthog": False})
        yield token_store_class


@pytest.mark.regression
async def test_user_integration_records_reflect_posthog_credential_status():
    async with _stale_posthog_credential() as token_store_class:
        result = await get_user_integration_records("u")

    assert _statuses(result) == {"posthog": IntegrationStatus.CREATED}
    token_store_class.assert_called_once_with("u")
    token_store_class.return_value.are_connected.assert_awaited_once_with(["posthog"])


@pytest.mark.regression
async def test_connected_ids_use_live_posthog_credential_state():
    async with _stale_posthog_credential() as token_store_class:
        assert await get_connected_integration_ids("u") == set()

    token_store_class.assert_called_once_with("u")


async def test_mcp_record_without_stored_config_keeps_its_status():
    """An MCP record with no stored config keeps its status without crashing."""
    with (
        patch(
            f"{UINT}.user_integration_repository.list_for_user",
            new_callable=AsyncMock,
            return_value=[_record("odd-mcp", IntegrationStatus.CONNECTED)],
        ),
        patch(f"{UINT}.get_integration_by_id") as mock_lookup,
        patch(f"{UINT}.MCPTokenStore", create=True) as token_store_class,
    ):
        mock_lookup.return_value = MagicMock(managed_by="mcp", mcp_config=None)

        result = await get_user_integration_records("u")

    assert _statuses(result) == {"odd-mcp": IntegrationStatus.CONNECTED}
    token_store_class.assert_not_called()


async def test_custom_auth_filter_returns_only_mcp_integrations_needing_auth():
    """The custom credential check mirrors the platform filter exactly."""
    docs = [
        MagicMock(integration_id="a", managed_by="mcp", requires_auth=True),
        MagicMock(integration_id="b", managed_by="mcp", requires_auth=False),
        MagicMock(integration_id="c", managed_by="composio", requires_auth=True),
    ]
    with patch(f"{UINT}.integration_repository") as mock_repo:
        mock_repo.find_by_ids = AsyncMock(return_value=docs)

        assert await user_integrations.get_custom_auth_mcp_ids(["a", "b", "c"]) == ["a"]

    mock_repo.find_by_ids.assert_awaited_once_with(["a", "b", "c"])


async def test_custom_auth_filter_empty_list_skips_the_query():
    with patch(f"{UINT}.integration_repository") as mock_repo:
        mock_repo.find_by_ids = AsyncMock()

        assert await user_integrations.get_custom_auth_mcp_ids([]) == []

    mock_repo.find_by_ids.assert_not_awaited()


async def test_custom_and_platform_records_reconcile_independently():
    """Platform and custom checks share one credential batch but filter separately."""
    records = [
        _record("github", IntegrationStatus.CONNECTED),
        _record("custom-uuid", IntegrationStatus.CONNECTED),
    ]
    custom_doc = MagicMock(integration_id="custom-uuid", managed_by="mcp", requires_auth=True)

    async def _find(ids: list[str]) -> list[object]:
        return [custom_doc] if custom_doc.integration_id in ids else []

    async def _check(ids: list[str]) -> dict[str, bool]:
        return dict.fromkeys(ids, False)

    with (
        patch(
            f"{UINT}.user_integration_repository.list_for_user",
            new_callable=AsyncMock,
            return_value=records,
        ),
        patch(f"{UINT}.integration_repository") as mock_repo,
        patch(f"{UINT}.MCPTokenStore", create=True) as token_store_class,
    ):
        mock_repo.find_by_ids = AsyncMock(side_effect=_find)
        token_store_class.return_value.are_connected = AsyncMock(side_effect=_check)

        result = await get_user_integration_records("u")

    assert _statuses(result) == {
        "github": IntegrationStatus.CONNECTED,
        "custom-uuid": IntegrationStatus.CREATED,
    }
    mock_repo.find_by_ids.assert_awaited_once_with(["custom-uuid"])
    token_store_class.return_value.are_connected.assert_awaited_once_with(["custom-uuid"])


# ---------------------------------------------------------------------------
# connect-path wiring: update_user_integration_status
# ---------------------------------------------------------------------------


async def test_connect_schedules_sync():
    repo = MagicMock()
    repo.set_status = AsyncMock(return_value=True)
    repo.mark_connected = AsyncMock(return_value=ConnectTransition(True, False))
    with (
        patch(f"{USTATUS}.user_integration_repository", repo),
        patch(f"{USTATUS}.websocket_manager", announce=AsyncMock()),
        patch(f"{USTATUS}.schedule_user_integrations_sync") as sched,
    ):
        ok = await update_user_integration_status("u", "gmail", IntegrationStatus.CONNECTED)
    assert ok is True
    sched.assert_called_once_with("u")


async def test_created_status_does_not_schedule_sync():
    repo = MagicMock()
    repo.set_status = AsyncMock(return_value=True)
    with (
        patch(f"{USTATUS}.user_integration_repository", repo),
        patch(f"{USTATUS}.websocket_manager", announce=AsyncMock()),
        patch(f"{USTATUS}.schedule_user_integrations_sync") as sched,
    ):
        await update_user_integration_status("u", "gmail", IntegrationStatus.CREATED)
    sched.assert_not_called()


# ---------------------------------------------------------------------------
# registration-path wiring: oauth_service.store_user_info
# ---------------------------------------------------------------------------


def _oauth_patches(repo, sched):
    return (
        patch(f"{OAUTH}.user_repository", repo),
        patch(f"{OAUTH}.schedule_user_provision", sched),
        patch(f"{OAUTH}.track_login", MagicMock()),
        patch(f"{OAUTH}.track_signup", MagicMock()),
        # Signup queues its ESP deliveries on the worker rather than sending
        # them here; stub the pool so the enqueue never reaches a real Redis.
        patch(f"{OAUTH}.RedisPoolManager.get_pool", new_callable=AsyncMock),
    )


async def test_new_user_provisions_workspace():
    repo = MagicMock()
    repo.get_by_email = AsyncMock(return_value=None)  # no existing user
    repo.get_or_create_by_email = AsyncMock(
        return_value=(UserDocument(id=NEW_USER_ID, name="Ada", email="ada@x.com"), True)
    )
    sched = MagicMock()
    p = _oauth_patches(repo, sched)
    with p[0], p[1], p[2], p[3], p[4]:
        user_id, is_new = await store_user_info("Ada", "ada@x.com", None, auth_method=None)
    assert is_new is True
    sched.assert_called_once_with(NEW_USER_ID)


async def test_existing_user_does_not_provision():
    repo = MagicMock()
    repo.get_by_email = AsyncMock(
        return_value=UserDocument(
            id=EXISTING_USER_ID, name="Ada", email="ada@x.com", picture="p.png"
        )
    )
    repo.update = AsyncMock()
    sched = MagicMock()
    p = _oauth_patches(repo, sched)
    with p[0], p[1], p[2], p[3], p[4]:
        user_id, is_new = await store_user_info("Ada", "ada@x.com", None, auth_method=None)
    assert is_new is False
    sched.assert_not_called()
