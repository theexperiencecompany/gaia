"""Layer 3 — lifecycle core: create/resume/acquire, mount script, canary.

The sibling files cover death-eviction (test_lifecycle_eviction), pause
scheduling (test_lifecycle_pause) and cached-entry reuse
(test_lifecycle_reuse). This one attacks what they leave untouched: the
credential split that keeps the JuiceFS meta password out of a world-readable
/proc/<pid>/cmdline, the mount-script shipping path, the canary staleness
protocol, fresh-create vs resume routing in _acquire_or_create, and the
failure modes that must not leave a half-built sandbox in the pool or a lock
held forever.

Boundaries mocked: the e2b AsyncSandbox (create/connect/commands/files), the
sandbox repository, the tiered rate limiter, and the host-side JuiceFS seeding.
The pooling and lifecycle state machine is the real production code.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncGenerator, Awaitable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
import re
import time
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, call, patch

from e2b import AsyncSandbox, CommandExitException, NotFoundException, SandboxState
import pytest
from tests._harness.waits import never, quiet
from tests.helpers import captured_wide_event, last_await, present

from app.api.v1.middleware.tiered_rate_limiter import RateLimitExceededException
from app.config.settings import settings
from app.constants import sandbox as sandbox_limits
from app.constants.log_tags import LogTag
from app.constants.sandbox import (
    HEALTH_PROBE_RETRY_REQUEST_TIMEOUT_SECONDS,
    HEALTH_PROBE_RETRY_WAIT_TIMEOUT_SECONDS,
    SANDBOX_AGENTS_SETUP_TIMEOUT_SECONDS,
    SANDBOX_LIFETIME_SECONDS,
)
from app.models.sandbox_models import E2bSandboxDocument, E2bSandboxState, SandboxAcquisition
from app.services.agent_lab.agents_home import build_agents_setup_command
from app.services.agent_lab.sandbox_events import SandboxEventKind
from app.services.providers.provider_credentials_service import ProviderConfig
from app.services.sandbox import lifecycle, pool as pool_module
from app.services.sandbox.errors import SandboxAcquisitionError, SandboxRateLimitError
from app.services.sandbox.pool import PooledSandbox, SandboxPool, get_sandbox_pool
from app.services.sandbox.shard_router import shard_for
from app.services.storage import JuiceFSUnavailable
from shared.py.ids import new_object_id

# A Pro team's agent-lab lifetime; the dev default (1h) equals the regular one.
LAB_LIFETIME = 12 * 3600
# Far enough ahead that a record "last used an hour ago" in real time still reads idle.
NOW = datetime(2099, 1, 1, tzinfo=UTC)


def _uid() -> str:
    return new_object_id()


def _cmd_result(exit_code: int = 0, stdout: str = "", stderr: str = "") -> SimpleNamespace:
    """Stand-in for e2b's CommandResult."""
    return SimpleNamespace(exit_code=exit_code, stdout=stdout, stderr=stderr)


def _fake_sandbox(sandbox_id: str = "sbx-1") -> AsyncMock:
    """Build an AsyncSandbox that is alive, mounts cleanly and accepts file writes."""
    sbx = AsyncMock()
    sbx.sandbox_id = sandbox_id
    sbx.commands.run = AsyncMock(return_value=_cmd_result())
    sbx.is_running = AsyncMock(return_value=True)
    sbx.files.write = AsyncMock()
    sbx.files.read = AsyncMock(return_value="")
    sbx.set_timeout = AsyncMock()
    sbx.kill = AsyncMock()
    sbx.pause = AsyncMock()
    return sbx


def _sandbox_class(sbx: AsyncMock) -> MagicMock:
    """Return a replacement for the module-level AsyncSandbox symbol."""
    cls = MagicMock()
    cls.create = AsyncMock(return_value=sbx)
    cls.connect = AsyncMock(return_value=sbx)
    cls.kill = AsyncMock(return_value=True)
    return cls


# --------------------------------------------------------------------------
# _split_meta_url — the credential that must never reach argv
# --------------------------------------------------------------------------


def test_meta_password_never_stays_in_the_url_handed_to_the_juicefs_daemon() -> None:
    # /proc/<pid>/cmdline is world-readable in the sandbox, and the juicefs daemon
    # long-lives with this URL in its argv — leaving the password in it hands the
    # unprivileged sandbox user the metadata-DB credentials with one `cat`.
    url, password = lifecycle._split_meta_url("postgres://gaia:s3cr3t@db.internal:5432/jfs0")
    assert "s3cr3t" not in url, "the meta password must not survive in the URL argv"
    assert password == "s3cr3t", "the password must still be delivered out of band"


def test_meta_url_keeps_user_host_port_and_database_when_the_password_is_split_out() -> None:
    # Dropping the port or the database name from the sanitized URL silently
    # points the mount at the wrong metadata engine.
    url, _ = lifecycle._split_meta_url("postgres://gaia:s3cr3t@db.internal:5432/jfs0")
    assert url == "postgres://gaia@db.internal:5432/jfs0"


def test_meta_url_without_a_password_round_trips_unchanged() -> None:
    # Local/dev Postgres has no password; mangling the URL here would break
    # every dev mount.
    original = "postgres://gaia@localhost:5432/jfs0"
    assert lifecycle._split_meta_url(original) == (original, "")


def test_empty_meta_url_yields_an_empty_pair_instead_of_raising() -> None:
    # Unconfigured JUICEFS_META_URL_TEMPLATE must fall through to mount.sh's
    # ephemeral branch, not blow up the acquire path.
    assert lifecycle._split_meta_url("") == ("", "")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("p%40ss", "p@ss"),
        ("p%2Fword", "p/word"),
        ("a%3Ab", "a:b"),
        ("q%3Fmark", "q?mark"),
        ("h%23ash", "h#ash"),
        ("%40%2F%3A%3F%23", "@/:?#"),
    ],
    ids=["at", "slash", "colon", "question", "hash", "all reserved"],
)
def test_a_percent_encoded_meta_password_is_decoded_before_it_reaches_the_env(
    raw: str, expected: str
) -> None:
    # urlsplit().password does NOT decode; JuiceFS receives it out-of-band as
    # META_PASSWORD and treats it literally, so a reserved char in the password
    # authenticated wrong and mount.sh silently fell back to an ephemeral /workspace.
    _, password = lifecycle._split_meta_url(f"postgres://gaia:{raw}@db:5432/jfs0")
    assert password == expected


# --------------------------------------------------------------------------
# _mount_env — what the root process inside the sandbox receives
# --------------------------------------------------------------------------


def test_mount_env_delivers_the_meta_password_out_of_band_from_the_url() -> None:
    # JuiceFS only reads META_PASSWORD when the URL carries no password. If the
    # split is skipped, the password rides in argv AND META_PASSWORD is empty.
    with patch.object(
        settings,
        "JUICEFS_META_URL_TEMPLATE",
        "postgres://gaia:pw123@db:5432/jfs{shard}",
    ):
        env = lifecycle._mount_env("user-7", 3)
    assert env["META_PASSWORD"] == "pw123"
    assert "pw123" not in env["JFS_META_URL"]
    assert env["JFS_META_URL"] == "postgres://gaia@db:5432/jfs3", "shard must be substituted"
    assert env["USER_ID"] == "user-7"


def test_r2_credentials_are_stripped_of_secret_store_whitespace() -> None:
    # Infisical-fetched secrets pick up trailing newlines; AWS SigV4 then
    # rejects every request with a cryptic "InvalidSignature".
    with (
        patch.object(settings, "R2_ACCESS_KEY", "  AKIA123\n"),
        patch.object(settings, "R2_SECRET_KEY", "sec\n"),
        patch.object(settings, "R2_BUCKET", " bucket \n"),
        patch.object(settings, "R2_ACCOUNT_ID", "acct\t"),
    ):
        env = lifecycle._mount_env("u", 0)
    assert env["JFS_R2_KEY"] == "AKIA123"
    assert env["JFS_R2_SECRET"] == "sec"
    assert env["JFS_R2_BUCKET"] == "bucket"
    assert env["JFS_R2_ACCOUNT"] == "acct"


def test_unset_r2_settings_become_empty_strings_not_the_literal_none() -> None:
    # Development leaves these None; `str(None)` would ship the literal
    # "None" as an R2 key and produce an unreadable auth error.
    with (
        patch.object(settings, "R2_ACCESS_KEY", None),
        patch.object(settings, "R2_SECRET_KEY", None),
    ):
        env = lifecycle._mount_env("u", 0)
    assert env["JFS_R2_KEY"] == ""
    assert env["JFS_R2_SECRET"] == ""


# --------------------------------------------------------------------------
# _enforce_creation_limit
# --------------------------------------------------------------------------


async def test_rate_limited_creation_reports_the_reset_time_and_required_plan() -> None:
    # The user-facing message is the only thing the agent surfaces; losing the
    # reset time or the plan makes the limit look like an unexplained failure.
    reset = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    exc = RateLimitExceededException(
        feature="sandbox_creation", plan_required="pro", reset_time=reset
    )
    with patch.object(lifecycle, "enforce_rate_limit", AsyncMock(side_effect=exc)):
        with pytest.raises(SandboxRateLimitError) as caught:
            await lifecycle._enforce_creation_limit("u1")
    assert str(caught.value) == (
        f"sandbox creation limit reached; resets at {reset.isoformat()}"
        " (upgrade to PRO for higher limits)"
    )


async def test_rate_limit_detail_that_is_not_a_dict_still_blocks_creation() -> None:
    # A limiter that raises with a plain string detail must still be a hard
    # stop, not a crash inside the error handler that gets logged and ignored.
    exc = RateLimitExceededException(feature="sandbox_creation")
    exc.detail = "too many"
    with patch.object(lifecycle, "enforce_rate_limit", AsyncMock(side_effect=exc)):
        with pytest.raises(SandboxRateLimitError):
            await lifecycle._enforce_creation_limit("u1")


async def test_limiter_infrastructure_failure_blocks_creation_instead_of_passing() -> None:
    # Redis down must not become "limit check skipped" — that is an unmetered
    # path to provisioning E2B VMs.
    with patch.object(
        lifecycle, "enforce_rate_limit", AsyncMock(side_effect=ConnectionError("redis down"))
    ):
        with pytest.raises(SandboxAcquisitionError) as caught:
            await lifecycle._enforce_creation_limit("u1")
    assert not isinstance(caught.value, SandboxRateLimitError)


async def test_a_user_under_the_limit_is_allowed_through() -> None:
    with patch.object(lifecycle, "enforce_rate_limit", AsyncMock(return_value={})) as limiter:
        await lifecycle._enforce_creation_limit("u1")
    limiter.assert_awaited_once_with("u1", lifecycle.SANDBOX_CREATION_FEATURE_KEY)


# --------------------------------------------------------------------------
# _create_fresh_sandbox
# --------------------------------------------------------------------------


async def test_missing_e2b_api_key_fails_before_any_sandbox_is_provisioned() -> None:
    # Without the guard the SDK is called anyway and fails deep inside e2b with
    # an opaque auth error instead of naming the missing config.
    cls = _sandbox_class(_fake_sandbox())
    with (
        patch.object(lifecycle, "_resolved_e2b_api_key", AsyncMock(return_value=None)),
        patch.object(settings, "E2B_TEMPLATE_ID", "tpl"),
        patch.object(lifecycle, "AsyncSandbox", cls),
    ):
        with pytest.raises(SandboxAcquisitionError, match="E2B_API_KEY"):
            await lifecycle._create_fresh_sandbox("u1", 0, "tpl")
    cls.create.assert_not_awaited()


async def test_missing_template_id_fails_before_any_sandbox_is_provisioned() -> None:
    # A create with template=None would boot the default e2b image, which has
    # no JuiceFS tooling — the mount would then "succeed" as ephemeral and the
    # user's files would silently not persist.
    with (
        patch.object(settings, "E2B_TEMPLATE_ID", None),
        patch.object(lifecycle, "is_agent_lab_enabled", AsyncMock(return_value=False)),
    ):
        with pytest.raises(SandboxAcquisitionError, match="^E2B_TEMPLATE_ID is not configured$"):
            await lifecycle._template_for("u1")


async def test_a_flagged_user_without_an_agent_lab_template_fails_instead_of_running_small() -> (
    None
):
    # Falling back to the default template would hand an agent-lab user a
    # sandbox their coding agents get OOM-killed in.
    with (
        patch.object(settings, "E2B_TEMPLATE_ID", "gaia-coder"),
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", None),
        patch.object(lifecycle, "is_agent_lab_enabled", AsyncMock(return_value=True)),
    ):
        with pytest.raises(
            SandboxAcquisitionError, match="^E2B_AGENT_LAB_TEMPLATE_ID is not configured$"
        ):
            await lifecycle._template_for("u1")


async def test_the_agent_lab_flag_is_read_for_the_acquiring_user() -> None:
    flag = AsyncMock(return_value=True)
    with (
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", "gaia-coder-8gb"),
        patch.object(lifecycle, "is_agent_lab_enabled", flag),
    ):
        assert await lifecycle._template_for("u1") == "gaia-coder-8gb"
    flag.assert_awaited_once_with("u1")


async def test_fresh_sandbox_is_created_with_the_full_lifetime_and_owner_metadata() -> None:
    # The SDK's default timeout is minutes, not the hour we need; and the
    # user_id/shard_id metadata is what the reaper uses to attribute an orphan.
    sbx = _fake_sandbox("sbx-new")
    cls = _sandbox_class(sbx)
    with (
        patch.object(settings, "E2B_TEMPLATE_ID", "gaia-coder"),
        patch.object(lifecycle, "AsyncSandbox", cls),
        patch.object(lifecycle, "_run_mount_script", AsyncMock()),
    ):
        result = await lifecycle._create_fresh_sandbox("u1", 2, "gaia-coder")
    assert result is sbx
    kwargs = cls.create.await_args.kwargs
    assert kwargs["template"] == "gaia-coder"
    assert kwargs["timeout"] == SANDBOX_LIFETIME_SECONDS
    assert kwargs["metadata"] == {"user_id": "u1", "shard_id": "2"}
    # The resolved credential rides on the create call — the SDK must never
    # depend on an env var for it (the key may live only in the store).
    assert kwargs["api_key"] == "test-e2b-key"


async def test_a_fresh_sandbox_is_mounted_with_its_own_shard_credentials() -> None:
    # Skipping the mount (or mounting with another shard's meta URL) hands back
    # a sandbox whose /workspace is empty or belongs to the wrong volume.
    sbx = _fake_sandbox()
    mount = AsyncMock()
    with (
        patch.object(settings, "E2B_TEMPLATE_ID", "gaia-coder"),
        patch.object(settings, "JUICEFS_META_URL_TEMPLATE", "postgres://db/jfs{shard}"),
        patch.object(lifecycle, "AsyncSandbox", _sandbox_class(sbx)),
        patch.object(lifecycle, "_run_mount_script", mount),
    ):
        await lifecycle._create_fresh_sandbox("u1", 5, "gaia-coder")
    mount.assert_awaited_once()
    mounted_sbx, env = last_await(mount).args
    assert mounted_sbx is sbx
    assert env["JFS_META_URL"] == "postgres://db/jfs5"
    assert env["USER_ID"] == "u1"


# --------------------------------------------------------------------------
# _run_mount_script
# --------------------------------------------------------------------------


def _b64_payload(cmd: str) -> bytes:
    match = re.search(r"printf %s '([A-Za-z0-9+/=]+)'", cmd)
    assert match is not None, f"command is not the base64-shipping form: {cmd!r}"
    return base64.b64decode(match.group(1))


async def test_mount_script_ships_the_apis_current_copy_byte_for_byte() -> None:
    # The point of shipping the script at acquire time is that edits to
    # mount_juicefs.sh take effect without an E2B template rebuild. A mangled
    # or truncated payload would run a broken script as root.
    sbx = _fake_sandbox()
    await lifecycle._run_mount_script(sbx, {"USER_ID": "u1"})
    cmd = sbx.commands.run.await_args.args[0]
    assert _b64_payload(cmd) == lifecycle.MOUNT_SCRIPT_FILE.read_bytes()


async def test_mount_credentials_ride_in_env_and_never_in_the_command_argv() -> None:
    # argv is world-readable via /proc; only `envs` on the root process is safe.
    sbx = _fake_sandbox()
    env = {"USER_ID": "u1", "META_PASSWORD": "pw-abc", "JFS_R2_SECRET": "r2-secret"}
    await lifecycle._run_mount_script(sbx, env)
    call = sbx.commands.run.await_args
    assert "pw-abc" not in call.args[0]
    assert "r2-secret" not in call.args[0]
    assert call.kwargs["envs"] == env
    assert call.kwargs["user"] == "root", "envd must fork the script directly as root"
    # e2b's default is 60s; a cold JuiceFS mount can take longer.
    assert call.kwargs["timeout"] == sandbox_limits.SANDBOX_MOUNT_TIMEOUT_SECONDS


async def test_mount_script_falls_back_to_the_template_copy_when_the_api_file_is_unreadable() -> (
    None
):
    # A packaging change that drops scripts/ from the image must degrade to the
    # template-baked mount.sh, not fail every sandbox acquisition.
    sbx = _fake_sandbox()
    with patch.object(lifecycle, "MOUNT_SCRIPT_FILE", Path("/nonexistent/mount_juicefs.sh")):
        await lifecycle._run_mount_script(sbx, {})
    assert sbx.commands.run.await_args.args[0] == lifecycle.MOUNT_SCRIPT_PATH


async def test_a_crashed_mount_script_raises_with_its_stderr() -> None:
    # Swallowing a crashed mount hands back a sandbox with no /workspace at
    # all; every subsequent file tool then fails with a confusing ENOENT.
    # e2b raises CommandExitException on a non-zero exit (observed live on 2.37.1).
    sbx = _fake_sandbox()
    sbx.commands.run = AsyncMock(
        side_effect=CommandExitException(
            stdout="", stderr="mount: no juicefs", exit_code=3, error=None
        )
    )
    with pytest.raises(SandboxAcquisitionError, match=r"exit 3\): mount: no juicefs"):
        await lifecycle._run_mount_script(sbx, {})


async def test_a_fresh_sandbox_whose_mount_crashed_is_killed_not_orphaned() -> None:
    # Nothing records a sandbox whose mount crashed, so only this kill stops it
    # running (and billing) until its lifetime cap.
    sbx = _fake_sandbox("sbx-orphan")
    crash = AsyncMock(side_effect=SandboxAcquisitionError("Mount script crashed (exit 3): x"))
    with (
        patch.object(lifecycle, "AsyncSandbox", _sandbox_class(sbx)),
        patch.object(lifecycle, "_run_mount_script", crash),
        pytest.raises(SandboxAcquisitionError, match="Mount script crashed"),
    ):
        await lifecycle._create_fresh_sandbox("u1", 0, "gaia-coder")
    sbx.kill.assert_awaited_once_with()


async def test_an_ephemeral_fallback_mount_is_recorded_but_not_treated_as_a_crash() -> None:
    # mount.sh exits 0 with a `WARN:` when it falls back to a non-durable
    # /workspace. Losing that signal means silent data loss for the user.
    sbx = _fake_sandbox()
    sbx.commands.run = AsyncMock(
        return_value=_cmd_result(exit_code=0, stderr="WARN: falling back to ephemeral\n")
    )
    recorded: dict[str, object] = {}
    with (
        patch.object(lifecycle, "_record", recorded.update),
        patch.object(lifecycle, "log") as log,
    ):
        await lifecycle._run_mount_script(sbx, {})
    assert recorded["mount_status"] == "ephemeral_fallback"
    log.warning.assert_called_once_with(
        f"{LogTag.SANDBOX} ephemeral /workspace fallback",
        stderr="WARN: falling back to ephemeral",
    )


async def test_a_clean_mount_is_recorded_as_mounted() -> None:
    sbx = _fake_sandbox()
    recorded: dict[str, object] = {}
    with patch.object(lifecycle, "_record", recorded.update):
        await lifecycle._run_mount_script(sbx, {})
    assert recorded["mount_status"] == "mounted"


# --------------------------------------------------------------------------
# _run_silent — internal probes where non-zero is an answer, not an error
# --------------------------------------------------------------------------


async def test_silent_probe_reports_a_zero_exit_with_its_output() -> None:
    sbx = _fake_sandbox()
    sbx.commands.run = AsyncMock(return_value=_cmd_result(stdout="o", stderr="e"))
    assert await lifecycle._run_silent(sbx, "true") == (0, "o", "e")


async def test_silent_probe_reports_a_raised_non_zero_exit_with_its_real_code_and_output() -> None:
    # e2b raises CommandExitException on ANY non-zero exit. If that escaped,
    # `mountpoint -q` returning 32 (a legitimate "not mounted") would crash the
    # acquire path instead of triggering a remount.
    sbx = _fake_sandbox()
    sbx.commands.run = AsyncMock(
        side_effect=CommandExitException(
            stdout="partial", stderr="not a mountpoint", exit_code=32, error=None
        )
    )
    assert await lifecycle._run_silent(sbx, "mountpoint -q /workspace") == (
        32,
        "partial",
        "not a mountpoint",
    )


async def test_silent_probe_turns_any_other_failure_into_a_negative_answer() -> None:
    sbx = _fake_sandbox()
    sbx.commands.run = AsyncMock(side_effect=TimeoutError("probe hung"))
    assert await lifecycle._run_silent(sbx, "stat /workspace") == (1, "", "probe hung")


# --------------------------------------------------------------------------
# _ensure_mounted
# --------------------------------------------------------------------------


async def test_a_healthy_mount_is_not_remounted() -> None:
    # Re-running mount.sh on every acquire would add ~seconds to every tool
    # call and tear down a working FUSE mount for no reason.
    sbx = _fake_sandbox()
    mount = AsyncMock()
    with patch.object(lifecycle, "_run_mount_script", mount):
        await lifecycle._ensure_mounted(sbx, {"USER_ID": "u1"})
    mount.assert_not_awaited()


async def test_a_wedged_mount_that_still_passes_mountpoint_is_remounted_with_credentials() -> None:
    # A dead JuiceFS daemon leaves the mount-table entry in place, so
    # `mountpoint -q` says yes while every real I/O returns EIO. Probing only
    # the mount table would leave that sandbox wedged for its whole lifetime.
    sbx = _fake_sandbox()

    async def run(cmd: str, **kwargs: Any) -> SimpleNamespace:
        return _cmd_result(exit_code=1 if "stat" in cmd else 0)

    sbx.commands.run = AsyncMock(side_effect=run)
    mount = AsyncMock()
    env = {"USER_ID": "u1", "META_PASSWORD": "pw"}
    with patch.object(lifecycle, "_run_mount_script", mount):
        await lifecycle._ensure_mounted(sbx, env)
    mount.assert_awaited_once()
    assert last_await(mount).args[1] == env, "a remount without credentials mounts nothing"


# --------------------------------------------------------------------------
# canary protocol — the E2B GH#884 stale-filesystem mitigation
# --------------------------------------------------------------------------


async def test_first_use_after_acquire_writes_a_canary_and_accepts_the_sandbox() -> None:
    sbx = _fake_sandbox()
    entry = PooledSandbox(sandbox=sbx, last_canary_ts=None)
    assert await lifecycle._verify_canary_or_die("u1", entry) is True
    path, written = sbx.files.write.await_args.args
    assert path == lifecycle.CANARY_PATH
    assert entry.last_canary_ts == written, "the cached canary must match what is on disk"


async def test_a_canary_that_does_not_match_reports_a_stale_filesystem() -> None:
    # This is the whole point of the canary: a resumed sandbox whose FS rolled
    # back to an older snapshot must be recreated, not silently used.
    sbx = _fake_sandbox("sbx-1")
    sbx.files.read = AsyncMock(return_value="2020-01-01T00:00:00+00:00")
    entry = PooledSandbox(sandbox=sbx, last_canary_ts="2026-01-01T00:00:00+00:00")
    with _recorded_canary("sbx-1", "2026-02-01T00:00:00+00:00"):
        assert await lifecycle._verify_canary_or_die("u1", entry) is False


def _recorded_canary(sandbox_id: str, canary: str) -> Any:
    """Patch the repository to hold the canary the last replica to acquire recorded."""
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(
        return_value=E2bSandboxDocument(
            user_id="u1",
            shard_id=0,
            state=E2bSandboxState.ACTIVE,
            sandbox_id=sandbox_id,
            last_canary_ts=canary,
        )
    )
    return patch.object(lifecycle, "e2b_sandbox_repository", repo)


@pytest.mark.regression
async def test_a_canary_another_replica_wrote_on_this_sandbox_is_adopted_not_stale() -> None:
    # Regression: the API and the worker each cache the sandbox. One resuming it
    # rewrites the canary, and the other then killed a healthy sandbox (and the
    # coding agent running in it) as "stale" on its next call.
    sbx = _fake_sandbox("sbx-1")
    sbx.files.read = AsyncMock(return_value="ts-other-replica")
    entry = PooledSandbox(sandbox=sbx, last_canary_ts="ts-mine")
    with _recorded_canary("sbx-1", "ts-other-replica"):
        assert await lifecycle._verify_canary_or_die("u1", entry) is True
    assert entry.last_canary_ts == "ts-other-replica"


async def test_a_canary_recorded_for_another_sandbox_is_not_adopted() -> None:
    # /workspace is shared JuiceFS, so a replacement sandbox's canary is
    # readable from a superseded one; matching it must not keep the old one.
    sbx = _fake_sandbox("sbx-old")
    sbx.files.read = AsyncMock(return_value="ts-new-sandbox")
    entry = PooledSandbox(sandbox=sbx, last_canary_ts="ts-mine")
    with _recorded_canary("sbx-new", "ts-new-sandbox") as repo:
        assert await lifecycle._verify_canary_or_die("u1", entry) is False
    repo.get_for_user.assert_awaited_once_with("u1")


async def test_a_missing_canary_file_reports_a_stale_filesystem() -> None:
    # A rolled-back FS loses the file entirely; a read failure must be "stale",
    # never "assume fine".
    sbx = _fake_sandbox("sbx-1")
    sbx.files.read = AsyncMock(side_effect=FileNotFoundError("no canary"))
    entry = PooledSandbox(sandbox=sbx, last_canary_ts="ts-1")
    with _recorded_canary("sbx-1", "ts-1"):
        assert await lifecycle._verify_canary_or_die("u1", entry) is False


async def test_an_expected_missing_canary_logs_nothing() -> None:
    sbx = _fake_sandbox()
    sbx.files.read = AsyncMock(side_effect=NotFoundException("no canary"))
    with patch.object(lifecycle, "log") as mock_log:
        assert await lifecycle._read_canary(sbx) is None
    mock_log.warning.assert_not_called()


async def test_an_unreadable_canary_is_stale_and_says_why() -> None:
    sbx = _fake_sandbox("sbx-9")
    sbx.files.read = AsyncMock(side_effect=ConnectionError("reset"))
    async with captured_wide_event() as event:
        assert await lifecycle._read_canary(sbx) is None
    assert event["warnings"] == [
        {
            "msg": f"{LogTag.SANDBOX} canary read failed",
            "sandbox_id": "sbx-9",
            "error": "reset",
            "error_type": "ConnectionError",
        }
    ]


async def test_a_failed_health_probe_is_false_and_says_why() -> None:
    sbx = _fake_sandbox("sbx-3")
    sbx.is_running = AsyncMock(side_effect=ConnectionError("down"))
    async with captured_wide_event() as event:
        assert await lifecycle._health_probe(sbx) is False
    assert event["warnings"] == [
        {
            "msg": f"{LogTag.SANDBOX} health probe failed",
            "sandbox_id": "sbx-3",
            "error": "down",
            "error_type": "ConnectionError",
        }
    ]


async def test_an_empty_canary_file_reports_a_stale_filesystem() -> None:
    # A truncated write leaves a zero-byte file; comparing "" to the cached ts
    # must not accidentally match.
    sbx = _fake_sandbox()
    sbx.files.read = AsyncMock(return_value="   \n")
    assert await lifecycle._read_canary(sbx) is None


async def test_the_canary_is_read_from_its_fixed_path() -> None:
    sbx = _fake_sandbox()
    sbx.files.read = AsyncMock(return_value="ts-1\n")
    assert await lifecycle._read_canary(sbx) == "ts-1"
    sbx.files.read.assert_awaited_once_with(lifecycle.CANARY_PATH)


async def test_canary_comparison_survives_a_trailing_newline_from_the_sandbox() -> None:
    # Some FUSE/text paths append a newline. Comparing unstripped content would
    # declare every healthy sandbox stale and recreate it on every single call.
    sbx = _fake_sandbox()
    sbx.files.read = AsyncMock(return_value="ts-1\n")
    entry = PooledSandbox(sandbox=sbx, last_canary_ts="ts-1")
    assert await lifecycle._verify_canary_or_die("u1", entry) is True


async def test_writing_a_canary_returns_the_exact_value_it_stored() -> None:
    # A mismatch between the returned value and the written one makes the very
    # next verify fail and evicts a perfectly healthy sandbox.
    sbx = _fake_sandbox()
    returned = await lifecycle._write_canary(sbx)
    assert sbx.files.write.await_args.args == (lifecycle.CANARY_PATH, returned)


# --------------------------------------------------------------------------
# _connect_sandbox
# --------------------------------------------------------------------------


async def test_connect_refreshes_the_server_side_lifetime_of_a_resumed_sandbox() -> None:
    # connect() without an explicit timeout inherits the SDK's short default,
    # so a resumed sandbox gets killed minutes into the session.
    sbx = _fake_sandbox()
    cls = _sandbox_class(sbx)
    with patch.object(lifecycle, "AsyncSandbox", cls):
        assert await lifecycle._connect_sandbox("sbx-old", SANDBOX_LIFETIME_SECONDS) is sbx
    assert cls.connect.await_args.args == ("sbx-old",)
    assert cls.connect.await_args.kwargs["timeout"] == SANDBOX_LIFETIME_SECONDS
    # The credential rides on the connect call, resolved store-first.
    assert cls.connect.await_args.kwargs["api_key"] == "test-e2b-key"


async def test_a_resumed_agent_lab_sandbox_asks_for_the_lab_lifetime() -> None:
    # A coding agent runs for hours; the 1h regular lifetime would force a
    # pause-and-resume renewal every ~40 min instead of every ~11h40 on Pro.
    sbx = _fake_sandbox()
    cls = _sandbox_class(sbx)
    with (
        patch.object(lifecycle, "AsyncSandbox", cls),
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", "gaia-coder-8gb"),
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", "gaia-coder-8gb"),
        patch.object(settings, "E2B_AGENT_LAB_LIFETIME_SECONDS", LAB_LIFETIME),
        patch.object(lifecycle, "_ensure_mounted", AsyncMock()),
    ):
        await lifecycle._resume_existing_sandbox(_doc("sbx-old", template_id="gaia-coder-8gb"), {})
    assert cls.connect.await_args.kwargs["timeout"] == LAB_LIFETIME


async def test_connect_failure_returns_none_so_acquire_falls_through_to_a_fresh_create() -> None:
    cls = _sandbox_class(_fake_sandbox())
    cls.connect = AsyncMock(side_effect=RuntimeError("sandbox not found"))
    with patch.object(lifecycle, "AsyncSandbox", cls):
        assert await lifecycle._connect_sandbox("sbx-old", SANDBOX_LIFETIME_SECONDS) is None


@pytest.mark.slow
async def test_a_hung_control_plane_connect_is_bounded_instead_of_stalling_the_agent() -> None:
    # Without the wait_for, a wedged E2B control plane blocks the user's tool
    # call for the full SDK timeout with no output at all.
    cls = _sandbox_class(_fake_sandbox())

    cls.connect = AsyncMock(side_effect=never)
    with (
        patch.object(lifecycle, "AsyncSandbox", cls),
        patch.object(lifecycle, "SANDBOX_CONNECT_TIMEOUT_SECONDS", 0.05),
    ):
        assert await lifecycle._connect_sandbox("sbx-old", SANDBOX_LIFETIME_SECONDS) is None


async def test_the_health_probe_forwards_its_request_deadline_to_e2b() -> None:
    sbx = _fake_sandbox()
    assert await lifecycle._health_probe(sbx, request_timeout=7, wait_timeout=9) is True
    sbx.is_running.assert_awaited_once_with(request_timeout=7)


async def test_an_unreachable_control_plane_is_logged_and_a_longer_probe_decides() -> None:
    # The retry probe gets the longer deadlines; reusing the first probe's
    # would repeat the very miss it is there to second-guess.
    sbx = _fake_sandbox("sbx-7")
    probe = AsyncMock(side_effect=[False, True])
    get_info = AsyncMock(side_effect=RuntimeError("e2b 502"))
    async with captured_wide_event() as event:
        with (
            patch.object(lifecycle, "_health_probe", probe),
            patch.object(AsyncSandbox, "get_info", get_info),
        ):
            assert await lifecycle._liveness(sbx) == lifecycle.SandboxLiveness.ALIVE
    get_info.assert_awaited_once_with("sbx-7", api_key="test-e2b-key")
    assert probe.await_args_list == [
        call(sbx),
        call(
            sbx,
            request_timeout=HEALTH_PROBE_RETRY_REQUEST_TIMEOUT_SECONDS,
            wait_timeout=HEALTH_PROBE_RETRY_WAIT_TIMEOUT_SECONDS,
        ),
    ]
    assert event["warnings"] == [
        {
            "msg": f"{LogTag.SANDBOX} control plane unreachable; the second probe decides",
            "sandbox_id": "sbx-7",
            "error_type": "RuntimeError",
            "error": "e2b 502",
        }
    ]


# --------------------------------------------------------------------------
# _seed_user_subtrees
# --------------------------------------------------------------------------


async def test_both_the_workspace_and_the_skills_subtree_are_seeded_host_side() -> None:
    # The sandbox mounts each with --subdir; a missing skills subtree makes the
    # skills mount fail and silently drops the user's installed skills.
    workspace, skills = AsyncMock(), AsyncMock()
    with (
        patch.object(lifecycle, "ensure_user_workspace", workspace),
        patch.object(lifecycle, "ensure_user_skills_dir", skills),
    ):
        await lifecycle._seed_user_subtrees("u1")
    workspace.assert_awaited_once_with("u1")
    skills.assert_awaited_once_with("u1")


async def test_a_missing_host_juicefs_mount_does_not_block_sandbox_creation() -> None:
    # Native dev has no /mnt/jfs; mount.sh then takes its ephemeral branch.
    with patch.object(
        lifecycle,
        "ensure_user_workspace",
        AsyncMock(side_effect=JuiceFSUnavailable("no mount")),
    ):
        await lifecycle._seed_user_subtrees("u1")


async def test_a_real_seeding_failure_is_not_swallowed_as_dev_mode() -> None:
    # Only JuiceFSUnavailable means "dev mode". A permission or I/O error would
    # otherwise be masked, and the user would get a sandbox mounted on nothing.
    with patch.object(
        lifecycle, "ensure_user_workspace", AsyncMock(side_effect=PermissionError("EACCES"))
    ):
        with pytest.raises(PermissionError):
            await lifecycle._seed_user_subtrees("u1")


# --------------------------------------------------------------------------
# _resume_existing_sandbox
# --------------------------------------------------------------------------


def _doc(
    sandbox_id: str | None,
    workspace_version: int = 0,
    shard_id: int = 0,
    template_id: str | None = "gaia-coder",
) -> E2bSandboxDocument:
    return E2bSandboxDocument(
        user_id="u1",
        shard_id=shard_id,
        state=E2bSandboxState.PAUSED,
        sandbox_id=sandbox_id,
        template_id=template_id,
        workspace_version=workspace_version,
    )


async def test_a_record_without_a_sandbox_id_is_not_resumed() -> None:
    # A doc written before the sandbox id was known must not turn into
    # connect(None), which the SDK would resolve to some other sandbox or error.
    connect = AsyncMock()
    with patch.object(lifecycle, "_connect_sandbox", connect):
        assert await lifecycle._resume_existing_sandbox(_doc(None), {}) is None
    connect.assert_not_awaited()


async def test_an_unreachable_recorded_sandbox_falls_through_instead_of_raising() -> None:
    with patch.object(lifecycle, "_connect_sandbox", AsyncMock(return_value=None)):
        assert await lifecycle._resume_existing_sandbox(_doc("sbx-old"), {}) is None


async def test_a_resumed_but_unhealthy_sandbox_is_not_handed_back() -> None:
    # connect() can succeed against a sandbox that is wedged. Returning it
    # means every tool call in the turn times out instead of one fresh create.
    sbx = _fake_sandbox()
    sbx.is_running = AsyncMock(return_value=False)
    with (
        patch.object(lifecycle, "_connect_sandbox", AsyncMock(return_value=sbx)),
        _control_plane_says(SandboxState.RUNNING),
    ):
        assert await lifecycle._resume_existing_sandbox(_doc("sbx-old"), {}) is None


def _control_plane_says(state: SandboxState) -> Any:
    """Patch E2B's control plane to report the sandbox in the given state."""
    return patch.object(
        AsyncSandbox, "get_info", AsyncMock(return_value=SimpleNamespace(state=state))
    )


@pytest.mark.regression
async def test_a_resumed_sandbox_that_misses_one_probe_is_handed_back() -> None:
    # Falling through to a fresh create here abandoned a live sandbox (and its
    # running agent) for the sake of one /health blip.
    sbx = _fake_sandbox()
    sbx.is_running = AsyncMock(side_effect=[False, True])
    with (
        patch.object(lifecycle, "_connect_sandbox", AsyncMock(return_value=sbx)),
        patch.object(lifecycle, "_ensure_mounted", AsyncMock()),
        _control_plane_says(SandboxState.RUNNING),
    ):
        assert await lifecycle._resume_existing_sandbox(_doc("sbx-old"), {}) is sbx


async def test_a_resumed_sandbox_is_remounted_before_it_is_used() -> None:
    # FUSE mounts do not survive a pause/resume cycle; skipping the check hands
    # back a sandbox whose /workspace is stale or gone.
    sbx = _fake_sandbox()
    connect = AsyncMock(return_value=sbx)
    ensure = AsyncMock()
    env = {"USER_ID": "u1"}
    with (
        patch.object(lifecycle, "_connect_sandbox", connect),
        patch.object(lifecycle, "_ensure_mounted", ensure),
    ):
        assert await lifecycle._resume_existing_sandbox(_doc("sbx-old"), env) is sbx
    connect.assert_awaited_once_with("sbx-old", SANDBOX_LIFETIME_SECONDS)
    ensure.assert_awaited_once_with(sbx, env)


# --------------------------------------------------------------------------
# _acquire_or_create — the state machine
# --------------------------------------------------------------------------


def _acquire_patches(sbx: AsyncMock, repo: AsyncMock, *, lab: bool = False) -> list[Any]:
    """Patch only the true boundaries: e2b, the repository, PostHog, the limiter, host JuiceFS."""
    return [
        patch.object(settings, "E2B_TEMPLATE_ID", "gaia-coder"),
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", "gaia-coder-8gb"),
        patch.object(settings, "E2B_AGENT_LAB_LIFETIME_SECONDS", LAB_LIFETIME),
        patch.object(lifecycle, "is_agent_lab_enabled", AsyncMock(return_value=lab)),
        patch.object(lifecycle, "AsyncSandbox", _sandbox_class(sbx)),
        patch.object(lifecycle, "e2b_sandbox_repository", repo),
        patch.object(lifecycle, "enforce_rate_limit", AsyncMock(return_value={})),
        patch.object(lifecycle, "ensure_user_workspace", AsyncMock()),
        patch.object(lifecycle, "ensure_user_skills_dir", AsyncMock()),
        patch.object(lifecycle, "_run_mount_script", AsyncMock()),
        patch.object(lifecycle, "report_sandbox_event", AsyncMock()),
    ]


async def _acquire(
    user_id: str, sbx: AsyncMock, repo: AsyncMock, *, lab: bool = False
) -> PooledSandbox:
    stack = _acquire_patches(sbx, repo, lab=lab)
    for p in stack:
        p.start()
    try:
        return await lifecycle._acquire_or_create(user_id, await lifecycle._template_for(user_id))
    finally:
        for p in reversed(stack):
            p.stop()


async def test_a_fresh_acquisition_pools_the_entry_and_records_the_canary_it_wrote() -> None:
    # If the recorded/cached canary is not the value actually written into the
    # sandbox, the very next acquire declares the FS stale and recreates the
    # sandbox — an infinite recreate loop that costs a VM per tool call.
    uid = _uid()
    sbx = _fake_sandbox("sbx-fresh")
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=None)
    try:
        with patch.object(lifecycle, "_now", return_value=NOW):
            entry = await _acquire(uid, sbx, repo)
        assert entry.sandbox is sbx
        assert get_sandbox_pool().get(uid) is entry, "the entry must be pooled for reuse"
        written = sbx.files.write.await_args.args[1]
        assert entry.last_canary_ts == written
        repo.record_acquisition.assert_awaited_once_with(
            SandboxAcquisition(
                user_id=uid,
                sandbox_id="sbx-fresh",
                template_id="gaia-coder",
                shard_id=shard_for(uid),
                workspace_version=1,
                last_canary_ts=written,
                timestamp=NOW,
            )
        )
    finally:
        get_sandbox_pool().evict(uid)


async def test_a_resumed_sandbox_keeps_its_recorded_workspace_version() -> None:
    # Bumping the version on resume would make the workspace look re-created
    # and invalidate consumers that key off it.
    uid = _uid()
    sbx = _fake_sandbox("sbx-old")
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=_doc("sbx-old", workspace_version=7))
    try:
        await _acquire(uid, sbx, repo)
        assert repo.record_acquisition.await_args.args[0].workspace_version == 7
    finally:
        get_sandbox_pool().evict(uid)


async def test_a_resume_is_not_charged_against_the_creation_rate_limit() -> None:
    # Only provisioning a new VM costs money. Metering resumes would lock a
    # heavy user out of their own existing sandbox.
    uid = _uid()
    sbx = _fake_sandbox("sbx-old")
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=_doc("sbx-old", workspace_version=3))
    limiter = AsyncMock(return_value={})
    stack = [*_acquire_patches(sbx, repo), patch.object(lifecycle, "enforce_rate_limit", limiter)]
    for p in stack:
        p.start()
    try:
        await lifecycle._acquire_or_create(uid, await lifecycle._template_for(uid))
    finally:
        for p in reversed(stack):
            p.stop()
        get_sandbox_pool().evict(uid)
    limiter.assert_not_awaited()


async def test_a_failed_resume_creates_fresh_and_bumps_the_workspace_version() -> None:
    # The old sandbox is gone, so its /workspace snapshot is too — the version
    # has to move or stale artifacts stay addressable.
    uid = _uid()
    sbx = _fake_sandbox("sbx-new")
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=_doc("sbx-dead", workspace_version=4))
    stack = [
        *_acquire_patches(sbx, repo),
        patch.object(lifecycle, "_resume_existing_sandbox", AsyncMock(return_value=None)),
    ]
    for p in stack:
        p.start()
    try:
        entry = await lifecycle._acquire_or_create(uid, await lifecycle._template_for(uid))
        assert entry.sandbox is sbx
        assert repo.record_acquisition.await_args.args[0].workspace_version == 5
    finally:
        for p in reversed(stack):
            p.stop()
        get_sandbox_pool().evict(uid)


async def test_a_rate_limited_user_gets_no_pool_entry_and_no_database_record() -> None:
    # A pooled entry for a sandbox that was never created would be handed to
    # the next tool call and fail on every command.
    uid = _uid()
    sbx = _fake_sandbox()
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=None)
    stack = [
        *_acquire_patches(sbx, repo),
        patch.object(
            lifecycle,
            "enforce_rate_limit",
            AsyncMock(side_effect=RateLimitExceededException(feature="sandbox_creation")),
        ),
    ]
    for p in stack:
        p.start()
    try:
        with pytest.raises(SandboxRateLimitError):
            await lifecycle._acquire_or_create(uid, await lifecycle._template_for(uid))
    finally:
        for p in reversed(stack):
            p.stop()
    assert get_sandbox_pool().get(uid) is None
    repo.record_acquisition.assert_not_awaited()


async def test_an_e2b_failure_mid_acquire_leaves_nothing_behind() -> None:
    # A half-built acquire that still pools an entry or records a database row
    # makes the next acquire "resume" a sandbox that does not exist.
    uid = _uid()
    sbx = _fake_sandbox()
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=None)
    stack = [
        *_acquire_patches(sbx, repo),
        patch.object(
            lifecycle, "_create_fresh_sandbox", AsyncMock(side_effect=RuntimeError("e2b 503"))
        ),
    ]
    for p in stack:
        p.start()
    try:
        with pytest.raises(RuntimeError, match="e2b 503"):
            await lifecycle._acquire_or_create(uid, await lifecycle._template_for(uid))
    finally:
        for p in reversed(stack):
            p.stop()
    assert get_sandbox_pool().get(uid) is None
    repo.record_acquisition.assert_not_awaited()


async def test_a_healthy_cached_entry_short_circuits_before_any_database_or_e2b_call() -> None:
    # Reuse is the whole point of the pool; falling through to the database/E2B on
    # every tool call would add a control-plane round-trip per command.
    uid = _uid()
    sbx = _fake_sandbox()
    sbx.files.read = AsyncMock(return_value="ts-1")
    entry = PooledSandbox(sandbox=sbx, last_canary_ts="ts-1", timeout_refreshed_at=time.monotonic())
    get_sandbox_pool().put(uid, entry)
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=None)
    try:
        assert await _acquire(uid, sbx, repo) is entry
        repo.get_for_user.assert_not_awaited()
        repo.record_acquisition.assert_not_awaited()
    finally:
        get_sandbox_pool().evict(uid)


# --------------------------------------------------------------------------
# Template choice — the agent-lab flag puts a user on the 8GB template
# --------------------------------------------------------------------------


async def test_an_unflagged_user_keeps_the_default_template() -> None:
    uid = _uid()
    sbx = _fake_sandbox("sbx-fresh")
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=None)
    try:
        entry = await _acquire(uid, sbx, repo)
        assert entry.template_id == "gaia-coder"
        assert repo.record_acquisition.await_args.args[0].template_id == "gaia-coder"
    finally:
        get_sandbox_pool().evict(uid)


async def test_a_flagged_user_gets_a_fresh_sandbox_from_the_agent_lab_template() -> None:
    # The default template's 1GB OOM-kills OpenCode; the flag must reach create().
    uid = _uid()
    sbx = _fake_sandbox("sbx-fresh")
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=None)
    cls = _sandbox_class(sbx)
    stack = [*_acquire_patches(sbx, repo, lab=True), patch.object(lifecycle, "AsyncSandbox", cls)]
    for p in stack:
        p.start()
    try:
        entry = await lifecycle._acquire_or_create(uid, await lifecycle._template_for(uid))
        assert cls.create.await_args.kwargs["template"] == "gaia-coder-8gb"
        assert cls.create.await_args.kwargs["timeout"] == LAB_LIFETIME
        assert cls.create.await_args.kwargs["metadata"] == {
            "user_id": uid,
            "shard_id": str(shard_for(uid)),
        }
        assert entry.template_id == "gaia-coder-8gb"
        assert repo.record_acquisition.await_args.args[0].template_id == "gaia-coder-8gb"
    finally:
        for p in reversed(stack):
            p.stop()
        get_sandbox_pool().evict(uid)


async def test_a_flagged_users_recorded_default_sandbox_is_killed_and_replaced() -> None:
    # Resuming it would keep the user on 1GB for good: lab users never idle-pause.
    uid = _uid()
    sbx = _fake_sandbox("sbx-big")
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(
        return_value=_doc("sbx-small", workspace_version=2, template_id="gaia-coder")
    )
    cls = _sandbox_class(sbx)
    recorded: dict[str, object] = {}
    stack = [
        *_acquire_patches(sbx, repo, lab=True),
        patch.object(lifecycle, "AsyncSandbox", cls),
        patch.object(lifecycle, "_record", recorded.update),
    ]
    for p in stack:
        p.start()
    try:
        entry = await lifecycle._acquire_or_create(uid, await lifecycle._template_for(uid))
        assert recorded["resume_status"] == "template_upgrade"
        cls.kill.assert_awaited_once_with("sbx-small", api_key="test-e2b-key")
        cls.connect.assert_not_awaited()
        assert cls.create.await_args.kwargs["template"] == "gaia-coder-8gb"
        assert entry.sandbox is sbx
        assert repo.record_acquisition.await_args.args[0].workspace_version == 3
    finally:
        for p in reversed(stack):
            p.stop()
        get_sandbox_pool().evict(uid)


async def test_a_flagged_users_cached_default_sandbox_is_replaced() -> None:
    uid = _uid()
    small = _fake_sandbox("sbx-small")
    small.files.read = AsyncMock(return_value="ts-1")
    get_sandbox_pool().put(
        uid,
        PooledSandbox(
            sandbox=small,
            last_canary_ts="ts-1",
            timeout_refreshed_at=time.monotonic(),
            template_id="gaia-coder",
        ),
    )
    big = _fake_sandbox("sbx-big")
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=None)
    try:
        entry = await _acquire(uid, big, repo, lab=True)
        small.kill.assert_awaited_once()
        assert entry.sandbox is big
        assert entry.template_id == "gaia-coder-8gb"
    finally:
        get_sandbox_pool().evict(uid)


async def test_a_flagged_users_recorded_agent_lab_sandbox_is_resumed_without_a_new_home() -> None:
    # Re-running the agents' home setup on a resume would overwrite the live
    # home its running coding agents are writing to.
    uid = _uid()
    sbx = _fake_sandbox("sbx-big")
    doc = _doc("sbx-big", template_id="gaia-coder-8gb")
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=doc)
    cls = _sandbox_class(sbx)
    resume = AsyncMock(return_value=sbx)
    recorded: dict[str, object] = {}
    stack = [
        *_acquire_patches(sbx, repo, lab=True),
        patch.object(lifecycle, "AsyncSandbox", cls),
        patch.object(lifecycle, "_resume_existing_sandbox", resume),
        patch.object(lifecycle, "_record", recorded.update),
    ]
    for p in stack:
        p.start()
    try:
        await lifecycle._acquire_or_create(uid, await lifecycle._template_for(uid))
        resume.assert_awaited_once_with(doc, lifecycle._mount_env(uid, doc.shard_id))
    finally:
        for p in reversed(stack):
            p.stop()
        get_sandbox_pool().evict(uid)
    cls.kill.assert_not_awaited()
    cls.create.assert_not_awaited()
    assert recorded["source"] == "resume"
    assert not _ran(sbx, build_agents_setup_command())


async def test_the_cached_entry_is_checked_with_the_users_mount_credentials() -> None:
    # A remount of a stale FUSE on reuse needs the shard's credentials; without
    # them it mounts nothing and the user's workspace reads empty.
    uid = _uid()
    entry = PooledSandbox(sandbox=_fake_sandbox())
    reuse = AsyncMock(return_value=entry)
    with (
        patch.object(settings, "JUICEFS_META_URL_TEMPLATE", "postgres://db/jfs{shard}"),
        patch.object(lifecycle, "_reuse_cached_entry", reuse),
    ):
        assert await lifecycle._acquire_or_create(uid, "gaia-coder") is entry
        expected_env = lifecycle._mount_env(uid, shard_for(uid))
    reuse.assert_awaited_once_with(uid, expected_env, "gaia-coder")


async def test_a_flag_reading_off_never_kills_a_recorded_agent_lab_sandbox() -> None:
    # The flag reads off whenever PostHog is unreachable; a downgrade then
    # would kill a coding agent mid-run.
    uid = _uid()
    sbx = _fake_sandbox("sbx-big")
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=_doc("sbx-big", template_id="gaia-coder-8gb"))
    cls = _sandbox_class(sbx)
    stack = [*_acquire_patches(sbx, repo), patch.object(lifecycle, "AsyncSandbox", cls)]
    for p in stack:
        p.start()
    try:
        entry = await lifecycle._acquire_or_create(uid, await lifecycle._template_for(uid))
        cls.kill.assert_not_awaited()
        cls.create.assert_not_awaited()
        assert entry.sandbox is sbx
        assert entry.template_id == "gaia-coder-8gb"
    finally:
        for p in reversed(stack):
            p.stop()
        get_sandbox_pool().evict(uid)


async def test_a_flag_reading_off_never_kills_a_cached_agent_lab_sandbox() -> None:
    uid = _uid()
    sbx = _fake_sandbox("sbx-big")
    sbx.files.read = AsyncMock(return_value="ts-1")
    entry = PooledSandbox(
        sandbox=sbx,
        last_canary_ts="ts-1",
        timeout_refreshed_at=time.monotonic(),
        template_id="gaia-coder-8gb",
    )
    get_sandbox_pool().put(uid, entry)
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=None)
    try:
        assert await _acquire(uid, sbx, repo) is entry
        sbx.kill.assert_not_awaited()
    finally:
        get_sandbox_pool().evict(uid)


# --------------------------------------------------------------------------
# The agents' home on agent-lab sandboxes, and telling todos about a replacement
# --------------------------------------------------------------------------


async def _acquire_lab(
    uid: str, sbx: AsyncMock, doc: E2bSandboxDocument | None, *, lab: bool = True
) -> tuple[MagicMock, AsyncMock]:
    """Run a real acquire that has to create; return the e2b class and the event reporter."""
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=doc)
    cls = _sandbox_class(sbx)
    report = AsyncMock()
    stack = [
        *_acquire_patches(sbx, repo, lab=lab),
        patch.object(lifecycle, "AsyncSandbox", cls),
        patch.object(lifecycle, "report_sandbox_event", report),
        patch.object(lifecycle, "_resume_existing_sandbox", AsyncMock(return_value=None)),
    ]
    for p in stack:
        p.start()
    try:
        await lifecycle._acquire_or_create(uid, await lifecycle._template_for(uid))
    finally:
        for p in reversed(stack):
            p.stop()
        get_sandbox_pool().evict(uid)
    return cls, report


def _ran(sbx: AsyncMock, command: str) -> bool:
    return any(call.args and call.args[0] == command for call in sbx.commands.run.await_args_list)


# Agent-lab symbols go through `lifecycle` so this file still collects on base.
async def test_a_fresh_agent_lab_sandbox_gets_the_agents_home_set_up() -> None:
    # Without it the CLIs would start on an empty home: no logins, no sessions.
    sbx = _fake_sandbox("sbx-new")
    await _acquire_lab(_uid(), sbx, None)
    assert _ran(sbx, build_agents_setup_command())


async def test_a_default_template_sandbox_gets_no_agents_home() -> None:
    sbx = _fake_sandbox("sbx-new")
    await _acquire_lab(_uid(), sbx, None, lab=False)
    assert not _ran(sbx, build_agents_setup_command())


async def test_a_first_sandbox_is_not_reported_as_a_replacement() -> None:
    _, report = await _acquire_lab(_uid(), _fake_sandbox("sbx-new"), None)
    report.assert_not_awaited()


async def test_a_replacement_tells_the_watching_todos_which_save_came_back() -> None:
    # The old sandbox took the agents' processes with it; without this the todo
    # waits forever for an event no process is left to send.
    sbx = _fake_sandbox("sbx-new")
    sbx.commands.run = AsyncMock(
        return_value=_cmd_result(stdout="restored_from=2026-10-07T10:00:00Z\n")
    )
    uid = _uid()
    previous = _doc("sbx-old", template_id="gaia-coder-8gb")
    previous.state = E2bSandboxState.DEAD
    _, report = await _acquire_lab(uid, sbx, previous)
    user_id, kind, detail = last_await(report).args
    assert (user_id, kind) == (uid, SandboxEventKind.REPLACED)
    assert "2026-10-07T10:00:00Z" in detail


@pytest.mark.regression
async def test_a_failed_agents_home_setup_still_records_the_sandbox_and_tells_the_todo() -> None:
    # Regression: setup ran before the sandbox was recorded, so a failure left
    # it orphaned and every later acquire created (and orphaned) another.
    uid = _uid()
    sbx = _fake_sandbox("sbx-new")
    sbx.commands.run = AsyncMock(side_effect=TimeoutError("setup timed out after 300s"))
    repo = AsyncMock()
    previous = _doc("sbx-old", template_id="gaia-coder-8gb")
    previous.state = E2bSandboxState.DEAD
    repo.get_for_user = AsyncMock(return_value=previous)
    report = AsyncMock()
    stack = [
        *_acquire_patches(sbx, repo, lab=True),
        patch.object(lifecycle, "report_sandbox_event", report),
    ]
    for p in stack:
        p.start()
    try:
        entry = await lifecycle._acquire_or_create(uid, await lifecycle._template_for(uid))
        assert entry.sandbox is sbx
        assert get_sandbox_pool().get(uid) is entry
        assert repo.record_acquisition.await_args.args[0].sandbox_id == "sbx-new"
        _user, kind, detail = last_await(report).args
        assert kind == SandboxEventKind.REPLACED
        assert "setup timed out after 300s" in detail
    finally:
        for p in reversed(stack):
            p.stop()
        get_sandbox_pool().evict(uid)


async def test_the_agents_home_setup_runs_under_its_own_deadline() -> None:
    # The restore can take minutes; the SDK's default deadline would cut it off
    # and leave a half-restored home.
    sbx = _fake_sandbox("sbx-new")
    await lifecycle._set_up_agents_home("u1", sbx, replaced=False)
    sbx.commands.run.assert_awaited_once_with(
        build_agents_setup_command(),
        timeout=SANDBOX_AGENTS_SETUP_TIMEOUT_SECONDS,
    )


async def test_a_replacement_with_no_save_tells_the_todo_nothing_was_restored() -> None:
    report = AsyncMock()
    with patch.object(lifecycle, "report_sandbox_event", report):
        await lifecycle._set_up_agents_home("u1", _fake_sandbox("sbx-new"), replaced=True)
    report.assert_awaited_once_with(
        "u1",
        SandboxEventKind.REPLACED,
        "the sandbox was replaced, so the coding agents' processes stopped; "
        "no save existed to restore",
    )


async def test_a_failed_agents_home_setup_is_logged_and_its_error_capped_for_the_todo() -> None:
    error = "x" * 400
    sbx = _fake_sandbox("sbx-new")
    sbx.commands.run = AsyncMock(side_effect=TimeoutError(error))
    report = AsyncMock()
    async with captured_wide_event() as event:
        with patch.object(lifecycle, "report_sandbox_event", report):
            await lifecycle._set_up_agents_home("u1", sbx, replaced=True)
    assert event["errors"] == [
        {
            "msg": f"{LogTag.SANDBOX} agents home setup failed",
            "user_id": "u1",
            "error_type": "TimeoutError",
            "error": error,
        }
    ]
    report.assert_awaited_once_with(
        "u1",
        SandboxEventKind.REPLACED,
        "the sandbox was replaced, so the coding agents' processes stopped; "
        f"restoring their home failed ({'x' * 300}); the next launch retries it",
    )


async def test_renewing_pauses_then_resumes_with_a_full_lifetime_and_swaps_the_handle() -> None:
    # set_timeout cannot pass E2B's lifetime cap; only a resume starts a new one.
    uid = _uid()
    old = _fake_sandbox("sbx-1")
    old.files.read = AsyncMock(return_value="ts-1")
    entry = PooledSandbox(
        sandbox=old,
        last_canary_ts="ts-1",
        timeout_refreshed_at=time.monotonic(),
        template_id="gaia-coder-8gb",
    )
    get_sandbox_pool().put(uid, entry)
    resumed = _fake_sandbox("sbx-1")
    cls = _sandbox_class(resumed)
    repo = AsyncMock()
    stack = [
        *_acquire_patches(old, repo, lab=True),
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", "gaia-coder-8gb"),
        patch.object(lifecycle, "AsyncSandbox", cls),
    ]
    for p in stack:
        p.start()
    try:
        await lifecycle.renew_sandbox(uid)
    finally:
        for p in reversed(stack):
            p.stop()
    try:
        old.pause.assert_awaited_once()
        cls.connect.assert_awaited_once_with("sbx-1", timeout=LAB_LIFETIME, api_key="test-e2b-key")
        assert present(get_sandbox_pool().get(uid)).sandbox is resumed
    finally:
        get_sandbox_pool().evict(uid)


# --------------------------------------------------------------------------
# _cancel_pause_task / pause_idle_sandbox
# --------------------------------------------------------------------------


async def test_cancelling_the_idle_pause_waits_for_it_to_actually_unwind() -> None:
    # A bare cancel() only *requests* cancellation. Returning before the task
    # unwinds lets a pause that is already in flight server-side land on a
    # sandbox we just handed to a tool call.
    entry = PooledSandbox(sandbox=_fake_sandbox(), last_canary_ts="x")
    entry.pause_task = asyncio.create_task(never())
    task = entry.pause_task
    await lifecycle._cancel_pause_task(entry)
    assert task.done(), "cancel must be awaited to completion, not just requested"
    assert entry.pause_task is None


async def test_cancelling_an_already_finished_pause_is_a_no_op() -> None:
    entry = PooledSandbox(sandbox=_fake_sandbox(), last_canary_ts="x")
    entry.pause_task = asyncio.create_task(asyncio.sleep(0))
    await entry.pause_task
    await lifecycle._cancel_pause_task(entry)
    assert entry.pause_task is None


@asynccontextmanager
async def _unlocked(_user_id: str) -> AsyncGenerator[None]:
    yield


def _idle_repo(
    state: E2bSandboxState = E2bSandboxState.ACTIVE, *, used_ago_s: int = 3600
) -> AsyncMock:
    """Return a repo whose sbx-1 record was last used used_ago_s seconds ago."""
    doc = _doc("sbx-1", template_id="gaia-coder")
    doc.state = state
    doc.last_used_at = datetime.now(UTC) - timedelta(seconds=used_ago_s)
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=doc)
    return repo


async def test_an_idle_sandbox_is_paused_and_its_handle_dropped() -> None:
    # A surviving idle-pause task would fire again; a pooled handle would point at a frozen sandbox.
    uid = _uid()
    sbx = _fake_sandbox("sbx-1")
    entry = PooledSandbox(sandbox=sbx, last_canary_ts="x")
    entry.pause_task = asyncio.create_task(never())
    pending = entry.pause_task
    pool = get_sandbox_pool()
    pool.put(uid, entry)
    repo = _idle_repo()
    with (
        patch.object(lifecycle, "e2b_sandbox_repository", repo),
        patch.object(lifecycle, "_now", return_value=NOW),
        patch.object(pool, "distributed_lock", side_effect=_unlocked) as dlock,
    ):
        assert await lifecycle.pause_idle_sandbox(uid) is True
    dlock.assert_called_once_with(uid)
    assert repo.get_for_user.await_args_list == [call(uid), call(uid)]
    sbx.pause.assert_awaited_once()
    repo.mark_paused.assert_awaited_once_with(uid, timestamp=NOW)
    assert pending.done()
    assert get_sandbox_pool().get(uid) is None


async def test_a_sandbox_used_inside_the_idle_window_is_left_running() -> None:
    uid = _uid()
    sbx = _fake_sandbox("sbx-1")
    get_sandbox_pool().put(uid, PooledSandbox(sandbox=sbx, last_canary_ts="x"))
    try:
        with patch.object(lifecycle, "e2b_sandbox_repository", _idle_repo(used_ago_s=5)):
            assert await lifecycle.pause_idle_sandbox(uid) is False
    finally:
        get_sandbox_pool().evict(uid)
    sbx.pause.assert_not_awaited()


async def test_a_sandbox_in_use_on_this_replica_is_left_running() -> None:
    uid = _uid()
    sbx = _fake_sandbox("sbx-1")
    get_sandbox_pool().put(uid, PooledSandbox(sandbox=sbx, last_canary_ts="x", refcount=1))
    try:
        with patch.object(lifecycle, "e2b_sandbox_repository", _idle_repo()):
            assert await lifecycle.pause_idle_sandbox(uid) is False
    finally:
        get_sandbox_pool().evict(uid)
    sbx.pause.assert_not_awaited()


async def test_a_sandbox_that_is_not_running_is_left_alone() -> None:
    connect = AsyncMock()
    with (
        patch.object(lifecycle, "e2b_sandbox_repository", _idle_repo(E2bSandboxState.PAUSED)),
        patch.object(lifecycle, "_connect_sandbox", connect),
    ):
        assert await lifecycle.pause_idle_sandbox(_uid()) is False
    connect.assert_not_awaited()


async def test_a_sandbox_another_process_holds_is_connected_and_paused() -> None:
    # A coding agent makes no GAIA calls, so no process may have it cached.
    sbx = _fake_sandbox("sbx-1")
    with (
        patch.object(lifecycle, "e2b_sandbox_repository", _idle_repo()),
        patch.object(lifecycle, "_connect_sandbox", AsyncMock(return_value=sbx)),
    ):
        assert await lifecycle.pause_idle_sandbox(_uid()) is True
    sbx.pause.assert_awaited_once()


async def test_an_unpooled_agent_lab_sandbox_is_connected_for_its_lifetime_and_saved() -> None:
    # Connecting with the regular 1h lifetime would cut a lab sandbox's clock
    # short, and pausing it unsaved loses the agents' home if it never resumes.
    uid = _uid()
    sbx = _fake_sandbox("sbx-1")
    repo = _idle_repo()
    repo.get_for_user.return_value.template_id = "gaia-coder-8gb"
    connect = AsyncMock(return_value=sbx)
    save = AsyncMock(return_value=True)
    with (
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", "gaia-coder-8gb"),
        patch.object(settings, "E2B_AGENT_LAB_LIFETIME_SECONDS", LAB_LIFETIME),
        patch.object(lifecycle, "e2b_sandbox_repository", repo),
        patch.object(lifecycle, "_connect_sandbox", connect),
        patch.object(lifecycle, "save_agents_home", save),
    ):
        assert await lifecycle.pause_idle_sandbox(uid) is True
    connect.assert_awaited_once_with("sbx-1", LAB_LIFETIME)
    save.assert_awaited_once_with(uid, sbx)


async def test_an_unreachable_unpooled_sandbox_is_reported_not_paused() -> None:
    with (
        patch.object(lifecycle, "e2b_sandbox_repository", _idle_repo()),
        patch.object(lifecycle, "_connect_sandbox", AsyncMock(return_value=None)),
    ):
        assert await lifecycle.pause_idle_sandbox(_uid()) is False


@pytest.mark.regression
async def test_a_regular_sandbox_never_runs_gaia_save_when_no_lab_template_is_set() -> None:
    # Regression: with no agent-lab template configured, None == None made every
    # regular sandbox look agent-lab, so each idle pause ran a missing gaia-save
    # and reported a failed save.
    save = AsyncMock(return_value=True)
    entry = PooledSandbox(sandbox=_fake_sandbox("sbx-1"), template_id=None)
    with (
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", None),
        patch.object(lifecycle, "save_agents_home", save),
        patch.object(lifecycle, "e2b_sandbox_repository", AsyncMock()),
    ):
        assert await lifecycle._pause_sandbox("u1", entry) is True
    save.assert_not_awaited()


async def test_an_agent_lab_sandbox_saves_its_agents_home_before_pausing() -> None:
    # A paused sandbox may never resume; the save is what a replacement restores.
    order: list[str] = []
    sbx = _fake_sandbox("sbx-1")
    sbx.pause = AsyncMock(side_effect=lambda: order.append("pause"))
    entry = PooledSandbox(sandbox=sbx, template_id="gaia-coder-8gb")

    async def record_save(_user_id: str, _sbx: object) -> bool:
        order.append("save")
        return True

    save = AsyncMock(side_effect=record_save)
    with (
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", "gaia-coder-8gb"),
        patch.object(lifecycle, "save_agents_home", save),
        patch.object(lifecycle, "e2b_sandbox_repository", AsyncMock()),
    ):
        assert await lifecycle._pause_sandbox("u1", entry) is True
    assert order == ["save", "pause"]
    save.assert_awaited_once_with("u1", sbx)


async def test_marking_an_unpooled_sandbox_dead_marks_whatever_the_record_names() -> None:
    # Pinning a sandbox id this process never held would leave the record
    # running, and the next acquire would resume a sandbox already given up on.
    uid = _uid()
    repo = AsyncMock()
    with (
        patch.object(lifecycle, "e2b_sandbox_repository", repo),
        patch.object(lifecycle, "_now", return_value=NOW),
    ):
        await lifecycle.mark_sandbox_dead(uid)
    repo.mark_dead.assert_awaited_once_with(uid, sandbox_id=None, timestamp=NOW)


# --------------------------------------------------------------------------
# acquire_sandbox — lock discipline
# --------------------------------------------------------------------------


async def test_an_empty_user_id_is_rejected_before_anything_is_provisioned() -> None:
    # An empty user_id would key the pool, the database row and the JuiceFS subdir
    # on "" — a shared cross-user sandbox.
    acquire = AsyncMock()
    with patch.object(lifecycle, "_acquire_or_create", acquire):
        with pytest.raises(SandboxAcquisitionError, match="user_id is required"):
            async with lifecycle.acquire_sandbox(""):
                pass
    acquire.assert_not_awaited()


async def test_the_per_user_lock_is_released_when_acquisition_itself_fails() -> None:
    # A lock held after a failed acquire deadlocks that user's every future
    # tool call for the lifetime of the process.
    uid = _uid()
    with patch.object(
        lifecycle,
        "_acquire_or_create",
        AsyncMock(side_effect=SandboxAcquisitionError("e2b down")),
    ):
        with pytest.raises(SandboxAcquisitionError):
            async with lifecycle.acquire_sandbox(uid):
                pass
    assert not (await get_sandbox_pool().get_lock(uid)).locked()


async def test_the_refcount_returns_to_zero_after_a_failing_tool_call() -> None:
    # A leaked refcount means the idle-pause never fires and the sandbox burns
    # its full billed lifetime after the user has stopped working.
    uid = _uid()
    entry = PooledSandbox(sandbox=_fake_sandbox(), last_canary_ts="x")
    with (
        patch.object(lifecycle, "_acquire_or_create", AsyncMock(return_value=entry)),
        patch.object(lifecycle, "e2b_sandbox_repository", AsyncMock()),
        patch.object(lifecycle, "_schedule_pause"),
    ):
        with pytest.raises(RuntimeError):
            async with lifecycle.acquire_sandbox(uid):
                raise RuntimeError("tool failed")
    assert entry.refcount == 0


async def test_concurrent_acquisitions_for_one_user_do_not_overlap() -> None:
    # Two tool calls sharing one sandbox handle concurrently would interleave
    # mount checks and canary writes, and could pause a sandbox mid-command.
    uid = _uid()
    entry = PooledSandbox(sandbox=_fake_sandbox(), last_canary_ts="x")
    order: list[str] = []

    async def worker(tag: str) -> None:
        async with lifecycle.acquire_sandbox(uid):
            order.append(f"enter-{tag}")
            await quiet()
            order.append(f"exit-{tag}")

    with (
        patch.object(lifecycle, "_acquire_or_create", AsyncMock(return_value=entry)),
        patch.object(lifecycle, "e2b_sandbox_repository", AsyncMock()),
        patch.object(lifecycle, "_schedule_pause"),
        patch.object(settings, "E2B_TEMPLATE_ID", "gaia-coder"),
    ):
        await asyncio.gather(worker("a"), worker("b"))

    assert order[0].removeprefix("enter-") == order[1].removeprefix("exit-"), (
        f"same-user acquisitions must serialize, got {order}"
    )


async def test_a_users_recorded_shard_is_honoured_instead_of_being_recomputed() -> None:
    # shard_router's doc says never re-shard a user without a migration, but the
    # recorded shard had no read site — raising JUICEFS_NUM_SHARDS silently pointed
    # an existing user at a different meta DB, reading their whole workspace as empty.
    uid = _uid()
    sbx = _fake_sandbox("sbx-old")
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=_doc("sbx-old", shard_id=3))
    with patch.object(lifecycle, "shard_for", lambda _u: 7):
        try:
            await _acquire(uid, sbx, repo)
            assert repo.record_acquisition.await_args.args[0].shard_id == 3
        finally:
            get_sandbox_pool().evict(uid)


async def test_distributed_lock_keys_both_layers_by_user_id() -> None:
    # The wrapper composes two locks — a per-user asyncio.Lock (this pod) and the
    # cross-replica Redis lease — and BOTH must key on the SAME user_id, or one
    # user's acquisition would serialize against another's (or none at all).
    pool = SandboxPool()

    @asynccontextmanager
    async def _fake_redis_lock(user_id: str):
        yield

    with (
        patch.object(pool, "get_lock", new=AsyncMock(return_value=asyncio.Lock())) as get_lock,
        patch.object(pool_module, "_redis_user_lock", side_effect=_fake_redis_lock) as redis_lock,
    ):
        async with pool.distributed_lock("user-42"):
            pass

    get_lock.assert_awaited_once_with("user-42")
    redis_lock.assert_called_once_with("user-42")


async def test_a_finished_acquisition_schedules_the_pause_under_the_user_lock() -> None:
    # The whole acquisition runs under the user's cross-replica lease, and on
    # release it arms the idle pause for THIS user + entry — a mutant that keys
    # either on the wrong value would lock/pause the wrong sandbox.
    uid = _uid()
    entry = PooledSandbox(sandbox=_fake_sandbox(), last_canary_ts="x")
    pool = get_sandbox_pool()

    @asynccontextmanager
    async def _fake_lock(user_id: str):
        yield

    acquire = AsyncMock(return_value=entry)
    with (
        patch.object(lifecycle, "_acquire_or_create", acquire),
        patch.object(lifecycle, "e2b_sandbox_repository", AsyncMock()),
        patch.object(lifecycle, "_schedule_pause") as schedule_pause,
        patch.object(pool, "distributed_lock", side_effect=_fake_lock) as dlock,
        patch.object(settings, "E2B_TEMPLATE_ID", "gaia-coder"),
        patch.object(settings, "E2B_AGENT_LAB_TEMPLATE_ID", "gaia-coder-8gb"),
        patch.object(lifecycle, "is_agent_lab_enabled", AsyncMock(side_effect=lambda u: u == uid)),
    ):
        async with lifecycle.acquire_sandbox(uid):
            pass

    dlock.assert_called_once_with(uid)
    acquire.assert_awaited_once_with(uid, "gaia-coder-8gb")
    schedule_pause.assert_called_once_with(uid, entry)


_E2B_UNCONFIGURED_WARNING = (
    "E2B is not configured (no stored credential and no E2B_API_KEY): "
    "hosted sandboxes are unavailable. On self-host, coding tools "
    "fall back to the local Docker backend."
)


def _resolve_e2b_only(config: ProviderConfig | None) -> AsyncMock:
    async def _resolve(name: str) -> ProviderConfig | None:
        if name != "e2b":
            raise AssertionError(f"pool resolved the wrong provider: {name!r}")
        return config

    return AsyncMock(side_effect=_resolve)


async def test_the_pool_provider_warns_when_no_e2b_credential_resolves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pool_module, "_pool_singleton", None)
    monkeypatch.setattr(pool_module, "resolve_e2b_config", _resolve_e2b_only(None))

    load_pool = pool_module.init_sandbox_pool().loader_func
    async with captured_wide_event() as event:
        pool = await cast(Awaitable[SandboxPool], load_pool())

    assert isinstance(pool, SandboxPool)
    assert pool is get_sandbox_pool()
    assert [w["msg"] for w in event.get("warnings", [])] == [_E2B_UNCONFIGURED_WARNING]


async def test_the_pool_provider_is_silent_when_e2b_is_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = SandboxPool()
    monkeypatch.setattr(pool_module, "_pool_singleton", existing)
    monkeypatch.setattr(
        pool_module, "resolve_e2b_config", _resolve_e2b_only(ProviderConfig(api_key="k"))
    )

    load_pool = pool_module.init_sandbox_pool().loader_func
    async with captured_wide_event() as event:
        pool = await cast(Awaitable[SandboxPool], load_pool())

    assert pool is existing
    assert event.get("warnings", []) == []


def _renew_world(uid: str, *, connect: AsyncMock) -> tuple[AsyncMock, AsyncMock, list[Any]]:
    """Pool a lab sandbox sbx-1 and build the patches to renew it: (old handle, repo, patches)."""
    old = _fake_sandbox("sbx-1")
    old.files.read = AsyncMock(return_value="ts-1")
    get_sandbox_pool().put(
        uid,
        PooledSandbox(
            sandbox=old,
            last_canary_ts="ts-1",
            timeout_refreshed_at=time.monotonic(),
            template_id="gaia-coder-8gb",
        ),
    )
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=_doc("sbx-1", template_id="gaia-coder-8gb"))
    cls = _sandbox_class(old)
    cls.connect = connect
    patches = [
        *_acquire_patches(old, repo, lab=True),
        patch.object(lifecycle, "AsyncSandbox", cls),
    ]
    return old, repo, patches


@pytest.mark.regression
async def test_a_renew_whose_resume_fails_records_the_sandbox_paused_not_lost() -> None:
    # Regression: the sandbox stayed paused while the database said running, and the
    # next acquire read PAUSED as dead and killed a resumable sandbox.
    uid = _uid()
    old, repo, patches = _renew_world(uid, connect=AsyncMock(side_effect=RuntimeError("e2b 503")))
    patches = [*patches, patch.object(lifecycle, "_now", return_value=NOW)]
    for p in patches:
        p.start()
    try:
        with pytest.raises(
            SandboxAcquisitionError,
            match="^"
            + re.escape(
                "renewing sandbox sbx-1 paused it but the resume failed; "
                "the next acquire resumes it"
            )
            + "$",
        ):
            await lifecycle.renew_sandbox(uid)
        repo.mark_paused.assert_awaited_once_with(uid, timestamp=NOW)
        assert get_sandbox_pool().get(uid) is None
        old.kill.assert_not_awaited()
    finally:
        for p in reversed(patches):
            p.stop()
        get_sandbox_pool().evict(uid)


@pytest.mark.regression
async def test_a_renewed_sandbox_is_remounted_before_its_agents_save_again() -> None:
    # Regression: renew skipped the mount check, so a stale FUSE mount after
    # the resume made every gaia-save in the sandbox fail.
    uid = _uid()
    resumed = _fake_sandbox("sbx-1")
    _old, _repo, patches = _renew_world(uid, connect=AsyncMock(return_value=resumed))
    ensure = AsyncMock()
    patches = [*patches, patch.object(lifecycle, "_ensure_mounted", ensure)]
    for p in patches:
        p.start()
    try:
        await lifecycle.renew_sandbox(uid)
        assert last_await(ensure).args[0] is resumed
        assert last_await(ensure).args[1]["USER_ID"] == uid
    finally:
        # Only this test's patches: stopall would also stop the session-wide rate-limit fence.
        for p in reversed(patches):
            p.stop()
        get_sandbox_pool().evict(uid)


async def test_a_renew_resumes_on_the_recorded_shard_and_restamps_the_users_record() -> None:
    uid = _uid()
    resumed = _fake_sandbox("sbx-1")
    _old, repo, patches = _renew_world(uid, connect=AsyncMock(return_value=resumed))
    repo.get_for_user = AsyncMock(
        return_value=_doc("sbx-1", shard_id=3, template_id="gaia-coder-8gb")
    )
    ensure = AsyncMock()
    patches = [
        *patches,
        patch.object(settings, "JUICEFS_META_URL_TEMPLATE", "postgres://db/jfs{shard}"),
        patch.object(lifecycle, "_ensure_mounted", ensure),
        patch.object(lifecycle, "_now", return_value=NOW),
    ]
    for p in patches:
        p.start()
    renew_started = time.monotonic()
    try:
        await lifecycle.renew_sandbox(uid)
        assert present(get_sandbox_pool().get(uid)).timeout_refreshed_at >= renew_started
        repo.get_for_user.assert_awaited_once_with(uid)
        assert ensure.await_args == call(resumed, lifecycle._mount_env(uid, 3))
        repo.touch_last_used.assert_awaited_once_with(uid, timestamp=NOW)
    finally:
        for p in reversed(patches):
            p.stop()
        get_sandbox_pool().evict(uid)


async def test_a_renew_whose_record_vanished_fails_naming_the_user() -> None:
    uid = _uid()
    _old, repo, patches = _renew_world(uid, connect=AsyncMock(return_value=_fake_sandbox("sbx-1")))
    repo.get_for_user = AsyncMock(return_value=None)
    for p in patches:
        p.start()
    try:
        with pytest.raises(
            SandboxAcquisitionError,
            match=f"^sandbox record for {uid} vanished during renew$",
        ):
            await lifecycle.renew_sandbox(uid)
    finally:
        for p in reversed(patches):
            p.stop()
        get_sandbox_pool().evict(uid)


async def test_a_renew_acquires_the_users_own_template_under_their_lock() -> None:
    uid = _uid()
    _old, _repo, patches = _renew_world(uid, connect=AsyncMock(return_value=_fake_sandbox("sbx-1")))
    pool = get_sandbox_pool()
    acquire = AsyncMock(wraps=lifecycle._acquire_or_create)
    patches = [
        *patches,
        patch.object(lifecycle, "is_agent_lab_enabled", AsyncMock(side_effect=lambda u: u == uid)),
        patch.object(lifecycle, "_acquire_or_create", acquire),
        patch.object(pool, "distributed_lock", side_effect=_unlocked),
    ]
    for p in patches:
        p.start()
    try:
        await lifecycle.renew_sandbox(uid)
        cast(MagicMock, pool.distributed_lock).assert_called_once_with(uid)
    finally:
        for p in reversed(patches):
            p.stop()
        get_sandbox_pool().evict(uid)
    acquire.assert_awaited_once_with(uid, "gaia-coder-8gb")


@pytest.mark.regression
async def test_the_flag_is_evaluated_before_the_users_lock_is_taken() -> None:
    # Regression: _template_for called PostHog on every acquisition while the
    # user's lock was held, so a slow flag call stalled every queued caller.
    uid = _uid()
    lock_held_during_flag_call: list[bool] = []

    async def flag(user_id: str | None) -> bool:
        lock_held_during_flag_call.append((await get_sandbox_pool().get_lock(uid)).locked())
        return False

    sbx = _fake_sandbox("sbx-fresh")
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=None)
    stack = [*_acquire_patches(sbx, repo), patch.object(lifecycle, "is_agent_lab_enabled", flag)]
    for p in stack:
        p.start()
    try:
        async with lifecycle.acquire_sandbox(uid):
            pass
    finally:
        for p in reversed(stack):
            p.stop()
        get_sandbox_pool().evict(uid)
    assert lock_held_during_flag_call == [False]


@pytest.mark.regression
def test_the_sandbox_lock_outlasts_the_slowest_cold_create() -> None:
    # Regression: the lease capped at 300s while a cold create can run the
    # 120s mount plus a 300s agents-home restore, so it expired mid-acquire and
    # let another replica create a second sandbox; waiters gave up at 180s.
    slowest_create = (
        sandbox_limits.SANDBOX_MOUNT_TIMEOUT_SECONDS
        + sandbox_limits.SANDBOX_AGENTS_SETUP_TIMEOUT_SECONDS
    )
    assert slowest_create < sandbox_limits.SANDBOX_LOCK_MAX_HOLD_SECONDS
    assert (
        sandbox_limits.SANDBOX_LOCK_ACQUIRE_TIMEOUT_SECONDS
        > sandbox_limits.SANDBOX_LOCK_MAX_HOLD_SECONDS
    )


# --------------------------------------------------------------------------
# Local dev fallback, ephemeral_workspace tracking, and canary write safety
# --------------------------------------------------------------------------


def test_mount_env_omits_remote_credentials_when_host_uses_local_dev_fallback(
    tmp_path: Path,
) -> None:
    # On macOS dev with JUICEFS_LOCAL_FALLBACK_DIR and no FUSE mount, shipping
    # remote JuiceFS/R2 creds into cloud E2B triggered a 90s mount hang.
    unmounted = tmp_path / "jfs"
    with (
        patch.object(settings, "ENV", "development"),
        patch.object(settings, "JUICEFS_HOST_MOUNT_PATH", str(unmounted)),
        patch.object(settings, "JUICEFS_LOCAL_FALLBACK_DIR", str(tmp_path / "fallback")),
        patch.object(settings, "JUICEFS_META_URL_TEMPLATE", "postgres://u:pw@db:5432/jfs{shard}"),
        patch.object(settings, "R2_ACCESS_KEY", "ak"),
        patch.object(settings, "R2_SECRET_KEY", "sk"),
        patch.object(settings, "R2_BUCKET", "bkt"),
        patch.object(settings, "R2_ACCOUNT_ID", "acct"),
    ):
        env = lifecycle._mount_env("user-1", 0)
    assert env == {
        "USER_ID": "user-1",
        "JFS_META_URL": "",
        "META_PASSWORD": "",
        "JFS_R2_KEY": "",
        "JFS_R2_SECRET": "",
        "JFS_R2_BUCKET": "",
        "JFS_R2_ACCOUNT": "",
    }


def test_mount_env_keeps_credentials_when_host_has_real_fuse_mount(tmp_path: Path) -> None:
    mounted_root = MagicMock(spec=Path)
    mounted_root.is_mount.return_value = True
    with (
        patch.object(settings, "ENV", "development"),
        patch.object(settings, "JUICEFS_LOCAL_FALLBACK_DIR", str(tmp_path / "fallback")),
        patch.object(settings, "JUICEFS_META_URL_TEMPLATE", "postgres://u:pw@db:5432/jfs{shard}"),
        patch.object(settings, "R2_ACCESS_KEY", "ak"),
        patch.object(settings, "R2_SECRET_KEY", "sk"),
        patch.object(lifecycle, "_configured_mount_root", return_value=mounted_root),
    ):
        env = lifecycle._mount_env("user-1", 0)
    assert env["JFS_META_URL"] == "postgres://u@db:5432/jfs0"
    assert env["META_PASSWORD"] == "pw"
    assert env["JFS_R2_KEY"] == "ak"


async def test_local_fallback_host_marks_pooled_sandbox_ephemeral_and_skips_remote_creds(
    tmp_path: Path,
) -> None:
    uid = _uid()
    sbx = _fake_sandbox("sbx-dev")
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=None)
    unmounted = tmp_path / "jfs"
    with (
        patch.object(settings, "ENV", "development"),
        patch.object(settings, "JUICEFS_HOST_MOUNT_PATH", str(unmounted)),
        patch.object(settings, "JUICEFS_LOCAL_FALLBACK_DIR", str(tmp_path / "fallback")),
        patch.object(settings, "JUICEFS_META_URL_TEMPLATE", "postgres://u:pw@db:5432/jfs{shard}"),
    ):
        try:
            entry = await _acquire(uid, sbx, repo)
            assert entry.ephemeral_workspace is True
        finally:
            get_sandbox_pool().evict(uid)


async def test_ephemeral_fallback_from_mount_script_short_circuits_future_ensure_mounted() -> None:
    # Once mount_juicefs.sh falls back to ephemeral /workspace, _ensure_mounted
    # must return False immediately instead of running mountpoint -q and
    # re-running the mount script on every acquire.
    sbx = _fake_sandbox("sbx-eph")
    sbx.commands.run = AsyncMock(
        return_value=_cmd_result(exit_code=0, stderr="WARN: falling back to ephemeral\n")
    )
    assert await lifecycle._run_mount_script(sbx, {"USER_ID": "u1"}) is False
    sbx.commands.run.reset_mock()

    assert await lifecycle._ensure_mounted(sbx, {"USER_ID": "u1"}) is False
    sbx.commands.run.assert_not_awaited()


async def test_write_canary_passes_request_timeout_and_bounds_hung_writes() -> None:
    sbx = _fake_sandbox("sbx-canary")
    await lifecycle._write_canary(sbx)
    assert sbx.files.write.await_args.kwargs["request_timeout"] == (
        lifecycle.CANARY_IO_TIMEOUT_SECONDS
    )

    hung = _fake_sandbox("sbx-hung")
    hung.files.write = AsyncMock(side_effect=never)
    with (
        patch.object(lifecycle, "CANARY_IO_TIMEOUT_SECONDS", 0.01),
        pytest.raises(TimeoutError),
    ):
        await asyncio.wait_for(lifecycle._write_canary(hung), timeout=3)


async def test_a_write_canary_failure_kills_the_fresh_sandbox_instead_of_leaking_it() -> None:
    uid = _uid()
    sbx = _fake_sandbox("sbx-leaked")
    sbx.files.write = AsyncMock(side_effect=TimeoutError("write timed out"))
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=None)
    try:
        with pytest.raises(TimeoutError, match="write timed out"):
            await _acquire(uid, sbx, repo)
        sbx.kill.assert_awaited_once_with()
        assert get_sandbox_pool().get(uid) is None
        repo.record_acquisition.assert_not_awaited()
    finally:
        get_sandbox_pool().evict(uid)


async def test_a_write_canary_failure_on_resume_does_not_kill_the_recorded_sandbox() -> None:
    uid = _uid()
    sbx = _fake_sandbox("sbx-resumed")
    sbx.files.write = AsyncMock(side_effect=TimeoutError("transient write timeout"))
    repo = AsyncMock()
    repo.get_for_user = AsyncMock(return_value=_doc("sbx-resumed", workspace_version=2))
    try:
        with pytest.raises(TimeoutError, match="transient write timeout"):
            await _acquire(uid, sbx, repo)
        sbx.kill.assert_not_awaited()
    finally:
        get_sandbox_pool().evict(uid)
