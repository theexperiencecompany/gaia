"""Run one script in the foreground of a sandbox, with code mode's gaia client armed.

The bash tool (in the user's own sandbox) and run_code (an outside app's script, in a
throwaway sandbox) share this: the code-mode gates, the per-run execute token, the
foreground run with its exit-code metric, the full-output log, and the head/tail
truncation of what comes back.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
from dataclasses import dataclass
from typing import TypeAlias

from e2b import CommandExitException, TimeoutException
from prometheus_client import Counter

from app.constants.connected_apps import CONNECTED_APP_RUN_CODE_FEATURE_KEY
from app.constants.sandbox import (
    BASH_DEFAULT_TIMEOUT_SECONDS,
    BASH_MAX_COMMAND_LENGTH,
    EPHEMERAL_SANDBOX_GRACE_SECONDS,
)
from app.decorators.rate_limiting import enforce_tiered_limit
from app.services.feature_flags import is_code_mode_enabled
from app.services.sandbox.execute_client import (
    APP_RUN_LAYOUT,
    SandboxLayout,
    mint_execute_env,
    sandbox_execute_enabled,
    seed_execute_client,
)
from app.services.sandbox.execute_token import AppRun, ExecuteGrant
from app.services.sandbox.lifecycle import acquire_ephemeral_sandbox
from app.services.sandbox.local_sandbox import CodingSandbox
from app.utils.errors import AppError
from app.utils.output_limiter import truncate_head_tail
from app.utils.prometheus_registry import register_once
from shared.py.wide_events import log

# Bucketed exit code counter (fs-metrics-coverage contract). Mirrors shell
# semantics: 0=success, 1-126=generic failure, 127=not found,
# 128-254=killed by signal, 255=catch-all, "timeout"=our deadline.
_BASH_EXIT_CODE_TOTAL = register_once(
    "tool_bash_exit_code_total",
    lambda: Counter(
        name="tool_bash_exit_code_total",
        documentation="Bucketed bash tool exit codes",
        labelnames=("exit_code",),
    ),
)

OutputChunkHandler = Callable[[str], None]


@dataclass(frozen=True)
class ScriptCommand:
    """One foreground script: what runs, where, for how long, and the run id its log is kept under."""

    run_id: str
    script: str
    cwd: str
    timeout_seconds: int
    #: The sandbox user it runs as; None is the sandbox's own.
    user: str | None = None


@dataclass(frozen=True)
class ScriptExited:
    """A script that ran to an exit code; stdout and stderr are head/tail capped, log_path has all."""

    exit_code: int | None
    stdout: str
    stderr: str
    truncated: bool
    log_path: str


@dataclass(frozen=True)
class ScriptTimedOut:
    """A script still running at its deadline; the sandbox killed it."""

    timeout_seconds: int


ScriptResult: TypeAlias = ScriptExited | ScriptTimedOut


class ScriptTimeoutError(RuntimeError):
    """The foreground script ran past its deadline: an expected outcome, not a tool fault."""

    def __init__(self, timeout_seconds: int) -> None:
        super().__init__(f"command did not finish within {timeout_seconds}s")
        self.timeout_seconds = timeout_seconds


class CodeModeDisabledError(AppError):
    """Code mode is off for this user, so a script would run without the gaia client."""

    def __init__(self, *, why: str, fix: str, status_code: int) -> None:
        super().__init__(
            message="Code mode is off, so the script cannot call GAIA tools. Nothing ran.",
            why=why,
            fix=fix,
            status_code=status_code,
        )


class InvalidScriptError(AppError):
    """The script breaks a limit every sandbox command holds to; nothing ran."""

    def __init__(self, reason: str) -> None:
        super().__init__(
            message=f"{reason}. Nothing ran.",
            why=reason,
            fix=f"Send a non-empty script of at most {BASH_MAX_COMMAND_LENGTH} characters",
            status_code=422,
        )


def script_refusal(script: str) -> str | None:
    """Return why the sandbox refuses to run the script, or None when it may run."""
    if not script or not script.strip():
        return "command cannot be empty"
    if len(script) > BASH_MAX_COMMAND_LENGTH:
        return f"command exceeds {BASH_MAX_COMMAND_LENGTH} characters"
    return None


async def code_mode_refusal(user_id: str) -> CodeModeDisabledError | None:
    """Return why the user's scripts get no gaia client, or None when code mode is on.

    Two gates: the env secret and callback URL arm the mechanism globally, and the
    per-user CODE_MODE flag rolls it out (default off).
    """
    if not sandbox_execute_enabled():
        return CodeModeDisabledError(
            why="SANDBOX_EXECUTE_TOKEN_SECRET or SANDBOX_EXECUTE_CALLBACK_URL is unset",
            fix="Set SANDBOX_EXECUTE_TOKEN_SECRET and SANDBOX_EXECUTE_CALLBACK_URL on the API",
            status_code=503,
        )
    if not await is_code_mode_enabled(user_id):
        return CodeModeDisabledError(
            why="the CODE_MODE feature flag is off for this user",
            fix="Turn on the CODE_MODE feature flag for this user",
            status_code=403,
        )
    return None


async def arm_code_mode(
    sbx: CodingSandbox,
    grant: ExecuteGrant,
    *,
    command_timeout_seconds: int,
    layout: SandboxLayout,
) -> dict[str, str]:
    """Seed the gaia client into the sandbox's layout and mint the env one command runs with.

    The token carries the grant stamped with this sandbox's id, and lives only as long
    as the command's timeout (see execute_client.py's threat model).
    """
    await seed_execute_client(sbx, layout)
    stamped = grant.model_copy(update={"sandbox_id": getattr(sbx, "sandbox_id", None)})
    return mint_execute_env(stamped, command_timeout_seconds=command_timeout_seconds, layout=layout)


def _bucket_exit_code(code: int | None, timed_out: bool) -> str:
    """Map a raw exit code (or timeout flag) to the bucket label string."""
    if timed_out:
        return "timeout"
    if code is None:
        # Treat unknown as catch-all rather than skipping — the agent saw
        # *some* outcome, we just couldn't read the exit code attribute.
        return "255"
    if code == 0:
        return "0"
    if 1 <= code <= 126:
        return "1-126"
    if code == 127:
        return "127"
    if 128 <= code <= 254:
        return "128-254"
    return "255"


def _record_exit_code(code: int | None, *, timed_out: bool) -> None:
    """Increment the exit-code counter once per command completion. Non-fatal."""
    try:
        _BASH_EXIT_CODE_TOTAL.labels(exit_code=_bucket_exit_code(code, timed_out=timed_out)).inc()
    except Exception as e:
        log.warning(
            "[metrics] bash exit_code inc failed",
            error_type=type(e).__name__,
        )


async def _persist_run_log(sbx: CodingSandbox, log_path: str, stdout: str, stderr: str) -> None:
    """Write the full foreground output to the run's log, so truncated output can be re-read."""
    body = stdout + "\n---STDERR---\n" + stderr
    # Native write auto-creates the runs/ parent and takes the body as data —
    # no base64 round-trip, no shell.
    with contextlib.suppress(Exception):
        await sbx.files.write(log_path, body)


async def run_foreground(
    sbx: CodingSandbox,
    command: ScriptCommand,
    envs: dict[str, str] | None = None,
    *,
    layout: SandboxLayout,
    on_stdout: OutputChunkHandler | None = None,
    on_stderr: OutputChunkHandler | None = None,
) -> ScriptExited:
    """Run the script to its exit, streaming chunks to the handlers; raise ScriptTimeoutError past its deadline.

    The timeout propagates rather than returning, so acquire_sandbox sees the failure and
    its liveness probe can evict a sandbox that died mid-command.
    """
    try:
        # The e2b server-side deadline; a local asyncio.timeout would only cancel our
        # coroutine, not the remote command.
        result = await sbx.commands.run(  # NOSONAR python:S7483
            command.script,
            cwd=command.cwd,
            envs=envs or {},
            user=command.user,
            on_stdout=on_stdout,
            on_stderr=on_stderr,
            timeout=command.timeout_seconds,
        )
        exit_code, stdout, stderr = result.exit_code, result.stdout, result.stderr
    except CommandExitException as e:
        # A non-zero exit (grep no-match, failing test, linter) is a normal
        # command outcome, not a tool failure — the SDK raises instead of
        # returning, so translate it back into a result we report normally.
        exit_code, stdout, stderr = e.exit_code, e.stdout, e.stderr
    except (TimeoutException, TimeoutError) as e:
        _record_exit_code(None, timed_out=True)
        raise ScriptTimeoutError(command.timeout_seconds) from e
    except asyncio.CancelledError:
        _record_exit_code(None, timed_out=True)
        raise
    except Exception:
        _record_exit_code(None, timed_out=False)
        raise

    _record_exit_code(exit_code, timed_out=False)
    log_path = f"{layout.runs_dir}/{command.run_id}.log"
    await _persist_run_log(sbx, log_path, stdout, stderr)
    capped_stdout = truncate_head_tail(stdout)
    capped_stderr = truncate_head_tail(stderr)
    return ScriptExited(
        exit_code=exit_code,
        stdout=capped_stdout,
        stderr=capped_stderr,
        truncated=capped_stdout != stdout or capped_stderr != stderr,
        log_path=log_path,
    )


async def run_script(
    *,
    user_id: str,
    script: str,
    run_id: str,
    grant_id: str,
) -> ScriptResult:
    """Run an outside app's script in its own sandbox, held to the app's grant as it then stands.

    The sandbox holds none of the user's files and is deleted afterwards. Raises InvalidScriptError,
    CodeModeDisabledError, RateLimitExceededException (run_code quota, cost budget) or
    SandboxRateLimitError (sandbox creation limit) before any sandbox exists.
    """
    reason = script_refusal(script)
    if reason is not None:
        raise InvalidScriptError(reason)
    refusal = await code_mode_refusal(user_id)
    if refusal is not None:
        raise refusal
    await enforce_tiered_limit(user_id, CONNECTED_APP_RUN_CODE_FEATURE_KEY)
    command = ScriptCommand(
        run_id=run_id,
        script=script,
        cwd=APP_RUN_LAYOUT.workdir,
        timeout_seconds=BASH_DEFAULT_TIMEOUT_SECONDS,
    )
    grant = ExecuteGrant(
        user_id=user_id,
        run_id=run_id,
        scoped_tool_names=None,
        effect=None,
        apps_read_only=False,
        app=AppRun(grant_id=grant_id),
    )
    try:
        async with acquire_ephemeral_sandbox(
            user_id, lifetime_seconds=command.timeout_seconds + EPHEMERAL_SANDBOX_GRACE_SECONDS
        ) as sbx:
            envs = await arm_code_mode(
                sbx,
                grant,
                command_timeout_seconds=command.timeout_seconds,
                layout=APP_RUN_LAYOUT,
            )
            return await run_foreground(sbx, command, envs, layout=APP_RUN_LAYOUT)
    except ScriptTimeoutError as e:
        return ScriptTimedOut(timeout_seconds=e.timeout_seconds)
