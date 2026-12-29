"""Persistent `bash` tool — run shell commands in the user's E2B sandbox."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import contextlib
from dataclasses import dataclass, replace
from pathlib import Path
import posixpath
import time
from typing import Annotated
import uuid

from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import BaseTool, tool

from app.agents.tools.coding._artifacts import artifact_links_note, publish_artifact
from app.agents.tools.coding._context import (
    get_session_id,
    get_user_id,
    safe_emit,
    sh_quote,
)
from app.agents.workspace.paths import (
    WORKSPACE_ROOT,
    detect_content_type,
    is_under_workspace,
    runs_log_dir,
    session_artifacts,
    session_dir,
)
from app.constants.log_tags import LogTag
from app.constants.sandbox import (
    ARTIFACT_ENUMERATE_TIMEOUT_SECONDS,
    ARTIFACT_MTIME_SKEW_SECONDS,
    BASH_DEFAULT_TIMEOUT_SECONDS,
    BASH_MAX_TIMEOUT_SECONDS,
    WORKSPACE_TMP_SUFFIX,
)
from app.constants.todos import FAILED_LABEL, GAIA_TRACKED_LABEL
from app.db.repositories.todos import todo_repository
from app.decorators import with_doc, with_rate_limiting
from app.models.stream_events import ToolRunOutcome
from app.models.todo_models import TodoDocument
from app.services.agent_lab.lab_runs import (
    LAB_SEED_TIMEOUT_SECONDS,
    LabAccess,
    lab_access,
    subscribe_todo_to_run,
)
from app.services.agent_lab.sandbox_setup import (
    build_seed_command,
    lab_env,
    lab_env_path,
    lab_events_url,
    mint_lab_hooks_token,
)
from app.services.sandbox import (
    CodingSandbox,
    SandboxAcquisitionError,
    acquire_sandbox,
)
from app.services.sandbox.execute_client import WORKSPACE_LAYOUT, agent_run_grant
from app.services.sandbox.lifecycle import host_uses_local_fallback
from app.services.sandbox.script_run import (
    ScriptCommand,
    ScriptTimeoutError,
    arm_code_mode,
    code_mode_refusal,
    run_foreground,
    script_refusal,
)
from app.services.storage import ArtifactInfo, FsOps, fs_timer, session_root
from app.services.triggers.subscription_service import unregister_subscription
from app.templates.docstrings.coding_tools_docs import BASH_TOOL
from shared.py.wide_events import log


@dataclass(frozen=True)
class _BashResult:
    """What one bash call returns to the model, and how it ended for the client."""

    text: str
    exit_code: int | None = None
    failed: bool = False


def _emit_bash_error(
    run_id: str, chunk: str, return_message: str, session_id: str | None
) -> _BashResult:
    """Emit a terminal error event for a bash run and return the failed result."""
    safe_emit(
        {
            "bash_data": {
                "id": run_id,
                "status": "error",
                "exit_code": None,
                "stream": "stderr",
                "chunk": chunk,
            }
        },
        session_id=session_id,
    )
    return _BashResult(return_message, failed=True)


def _resolve_cwd(cwd: str, session_id: str | None) -> tuple[str, str | None]:
    """Resolve the working directory for a bash run.

    Returns ``(cwd, error)``. ``error`` is non-None when the LLM-supplied cwd
    escapes the workspace, in which case the caller returns it. Any non-empty
    resolved cwd is guaranteed to be inside the workspace.
    """
    if session_id and (not cwd or cwd == WORKSPACE_ROOT):
        return session_dir(session_id), None
    if cwd:
        # A relative cwd joins to the session dir (or /workspace), mirroring
        # canonical_path, so `cwd="scratch"` means the session's scratch.
        if not cwd.startswith("/"):
            base = session_dir(session_id) if session_id else WORKSPACE_ROOT
            cwd = posixpath.join(base, cwd)
        # Normalize BEFORE the containment check — otherwise `/workspace/../etc`
        # starts with `/workspace/`, slips past, and the shell resolves the
        # `..` to escape — a gate against reaching host config (`/etc/gaia`).
        normalized = posixpath.normpath(cwd)
        if not is_under_workspace(normalized):
            return cwd, f"Error: cwd must be under {WORKSPACE_ROOT}"
        return normalized, None
    return cwd, None


def build_bash_tool(scoped_tools: Mapping[str, BaseTool] | None = None) -> BaseTool:
    """The bash tool, optionally carrying one agent's tool space into code mode.

    Bash is the other door to the execute proxy: every command runs with a token
    its scripts use to call GAIA tools, so that token has to carry the same
    confinement the agent's own ``execute`` has — otherwise a subagent refused a
    tool by the proxy runs it from a one-line script instead. ``scoped_tools`` is
    the subagent's live tool dict, read at call time exactly as
    ``build_execute_tool`` reads it; the executor passes nothing, because its
    space is the whole registry.
    """

    @tool(response_format="content_and_artifact")
    @with_rate_limiting("bash_execution")
    @with_doc(BASH_TOOL)
    async def bash(
        config: RunnableConfig,
        command: Annotated[str, "Shell command to run inside /workspace"],
        cwd: Annotated[
            str,
            "Working dir (defaults to session root)",
        ] = "",
        # Agent-facing tool parameter: the e2b server-side command deadline (see
        # _run_foreground). A local asyncio.timeout context manager can't replace it
        # — it would cancel our coroutine without killing the remote command.
        timeout: Annotated[
            int, f"Seconds before kill, at most {BASH_MAX_TIMEOUT_SECONDS}"
        ] = BASH_DEFAULT_TIMEOUT_SECONDS,  # NOSONAR python:S7483
        background: Annotated[bool, "Run detached; returns pid + log path"] = False,
        run_todo_id: Annotated[
            str | None,
            "Tracked todo id for detached coding-agent sandbox run",
        ] = None,
    ) -> tuple[str, ToolRunOutcome]:
        """Run a shell command in the user's persistent coding sandbox."""
        request = _BashRequest(
            command=command,
            cwd=cwd,
            timeout=timeout,
            background=background,
            run_todo_id=run_todo_id,
        )
        result = await _run_bash(config=config, request=request, scoped_tools=scoped_tools)
        return result.text, ToolRunOutcome(exit_code=result.exit_code, failed=result.failed)

    return bash


# The unscoped tool the global registry publishes — the executor's space is the
# whole registry, so it needs no confinement.
bash = build_bash_tool()


@dataclass(frozen=True)
class _BashRequest:
    """One bash tool call as the model made it: what to run, before identity resolution."""

    command: str
    cwd: str
    timeout: int
    background: bool
    run_todo_id: str | None


@dataclass(frozen=True)
class _BashInvocation:
    """One bash call: what to run, where, and under whose identity."""

    user_id: str
    run_id: str
    command: str
    cwd: str
    timeout: int
    background: bool
    session_id: str | None
    config: RunnableConfig
    scoped_tools: Mapping[str, BaseTool] | None


async def _build_execute_env(run: _BashInvocation, sbx: CodingSandbox) -> dict[str, str] | None:
    """Arm code mode for this run, or None when it is off: bash runs without the client then."""
    if await code_mode_refusal(run.user_id) is not None:
        return None
    grant = agent_run_grant(
        run.config,
        user_id=run.user_id,
        run_id=run.run_id,
        scoped_tool_names=None if run.scoped_tools is None else sorted(run.scoped_tools),
    )
    return await arm_code_mode(
        sbx,
        grant,
        command_timeout_seconds=BASH_MAX_TIMEOUT_SECONDS if run.background else run.timeout,
        layout=WORKSPACE_LAYOUT,
    )


@dataclass(frozen=True)
class _LabRun:
    """A seeded agent-lab run: its id, the todo's subscription to it, and the GAIA_LAB_* env."""

    run_id: str
    subscription_id: str
    env: dict[str, str]


class BackgroundStartError(RuntimeError):
    """The detached command printed no pid, so nothing is running."""


async def _resolve_lab_todo(*, user_id: str, run_todo_id: str) -> TodoDocument | str:
    """Fetch the tracked todo the run attaches to, or the loud error for the tool."""
    try:
        todo = await todo_repository.get(run_todo_id, user_id=user_id)
    except Exception as e:
        return f"Error: cannot resolve tracked todo {run_todo_id} ({e}), ran nothing"
    if todo is None:
        return f"Error: tracked todo {run_todo_id} not found, ran nothing"
    # Events for any of these 404 or get skipped, so the run would work on unheard.
    if GAIA_TRACKED_LABEL not in todo.labels:
        return f"Error: todo {run_todo_id} is not a tracked todo, ran nothing"
    if todo.completed:
        return f"Error: tracked todo {run_todo_id} is completed; create a new one, ran nothing"
    if FAILED_LABEL in todo.labels:
        return f"Error: tracked todo {run_todo_id} is marked failed; reset it first, ran nothing"
    return todo


async def _seed_lab_run(
    *, user_id: str, sandbox_run_id: str, sbx: CodingSandbox
) -> tuple[str, str] | str:
    """Mint the hooks token, stage the seed, run it; or the loud error. Returns (url, token)."""
    try:
        url = lab_events_url(sbx)
        token = mint_lab_hooks_token(user_id, sandbox_run_id)
        seed = build_seed_command(url, token, sandbox_run_id)
    except Exception as e:
        return f"Error: lab seed setup failed ({e}), ran nothing"
    try:
        # Absolute paths inside, so no cwd; minimal kwargs keep the seed
        # runnable on the same surface the fake-sandbox harness implements.
        await sbx.commands.run(seed, timeout=LAB_SEED_TIMEOUT_SECONDS)
    except Exception as e:
        return f"Error: lab seed failed ({e}), ran nothing"
    return url, token


async def _setup_lab_run(*, user_id: str, run_todo_id: str, sbx: CodingSandbox) -> _LabRun | str:
    """Mint the run token, stage the seed, and subscribe the todo; or return the loud error.

    On any failure the caller runs nothing. The error is a plain string (the
    tool's contract), not a raise — the command must never execute unseeded.
    """
    access = await lab_access(user_id)
    if access == LabAccess.NOT_PAID:
        return "Error: sandbox agent runs need a paid plan (run_todo_id), ran nothing"
    if access == LabAccess.FLAG_OFF:
        return "Error: agent lab is disabled for this user (run_todo_id needs the AGENT_LAB flag)"
    todo = await _resolve_lab_todo(user_id=user_id, run_todo_id=run_todo_id)
    if isinstance(todo, str):
        return todo
    sandbox_run_id = uuid.uuid4().hex
    seed = await _seed_lab_run(user_id=user_id, sandbox_run_id=sandbox_run_id, sbx=sbx)
    if isinstance(seed, str):
        return seed
    url, token = seed
    try:
        subscription = await subscribe_todo_to_run(todo, sandbox_run_id)
    except Exception as e:
        return f"Error: subscribing todo {run_todo_id} to the run failed ({e}), ran nothing"
    return _LabRun(
        run_id=sandbox_run_id,
        subscription_id=subscription.id,
        env=lab_env(url, token, sandbox_run_id),
    )


def _lab_footer(lab: _LabRun, run_todo_id: str) -> str:
    """Tell the model what the run parameter did and the one record it still owes."""
    return (
        f"sandbox_run_id: {lab.run_id} (GAIA_LAB_* and OPENCODE_CONFIG_DIR injected; a later "
        f"resume sources {lab_env_path(lab.run_id)}). "
        f"Todo {run_todo_id} is now subscribed to this run: every event the agent "
        "reports (finished, needs input, error) runs the todo with that event.\n"
        "Record the pid and log path on the todo's canvas so later runs can find the log."
    )


async def _lab_run_and_env(
    *, user_id: str, run_todo_id: str | None, sbx: CodingSandbox, base_env: dict[str, str] | None
) -> tuple[_LabRun | None, dict[str, str] | None] | str:
    """Set up the lab run for run_todo_id and merge its env over base_env; error as string."""
    if run_todo_id is None:
        return None, base_env
    setup = await _setup_lab_run(user_id=user_id, run_todo_id=run_todo_id, sbx=sbx)
    if isinstance(setup, str):
        return setup
    return setup, {**(base_env or {}), **setup.env}


async def _run_sandbox_command(
    *,
    sbx: CodingSandbox,
    run: _BashInvocation,
    command_env: dict[str, str] | None,
    background: bool,
    lab: _LabRun | None,
    run_todo_id: str | None,
) -> _BashResult:
    """Run the command detached or in the foreground; a run that never started unsubscribes."""
    try:
        if background:
            return await _run_background(sbx, run, command_env)
        return await _run_foreground(sbx, run, command_env)
    except Exception:
        # A run that never started must not stay subscribed and count as live.
        # Equivalent under mutation: lab is set exactly when run_todo_id is
        # (_lab_run_and_env); the second test only narrows run_todo_id's type.
        if lab is not None and run_todo_id is not None:  # pragma: no mutate
            await unregister_subscription(run_todo_id, run.user_id, lab.subscription_id)
        raise


def _prepare_invocation(
    *, config: RunnableConfig, request: _BashRequest, scoped_tools: Mapping[str, BaseTool] | None
) -> _BashInvocation | str:
    """Validate the request and resolve identity; or the plain error string for the tool."""
    refusal = script_refusal(request.command)
    if refusal is not None:
        return f"Error: {refusal}"

    timeout = max(1, min(request.timeout, BASH_MAX_TIMEOUT_SECONDS))
    run_id = uuid.uuid4().hex[:12]

    try:
        user_id = get_user_id(config)
    except ValueError as e:
        return f"Error: {e}"

    session_id = get_session_id(config)
    cwd, cwd_error = _resolve_cwd(request.cwd, session_id)
    if cwd_error:
        return cwd_error

    return _BashInvocation(
        user_id=user_id,
        run_id=run_id,
        command=request.command,
        cwd=cwd,
        timeout=timeout,
        background=request.background,
        session_id=session_id,
        config=config,
        scoped_tools=scoped_tools,
    )


_LOCAL_SYNC_SUBDIRS = ("user-uploaded", "tool_outputs", "scratch")
_LOCAL_SYNC_MAX_FILE_BYTES = 25 * 1024 * 1024
_LOCAL_SYNC_CACHE_MAX = 2_000
_SYNCED_LOCAL_FILES: dict[tuple[str, str, str], int] = {}


def _pending_local_session_files(
    *, sandbox_id: str, user_id: str, session_id: str
) -> list[tuple[str, Path, int]]:
    """Collect local fallback session files that are new or changed since the last sync."""
    root = session_root(user_id, session_id)
    pending: list[tuple[str, Path, int]] = []
    for subdir in _LOCAL_SYNC_SUBDIRS:
        base = root / subdir
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_size > _LOCAL_SYNC_MAX_FILE_BYTES:
                continue
            rel = path.relative_to(root).as_posix()
            if _SYNCED_LOCAL_FILES.get((sandbox_id, session_id, rel)) == stat.st_mtime_ns:
                continue
            pending.append((rel, path, stat.st_mtime_ns))
    return pending


async def _sync_local_session_to_sandbox(
    sbx: CodingSandbox, *, user_id: str, session_id: str | None
) -> None:
    """Mirror local dev fallback session files into an ephemeral E2B sandbox for prod parity."""
    if not session_id or not host_uses_local_fallback():
        return
    sandbox_id = str(getattr(sbx, "sandbox_id", "") or "")
    pending = _pending_local_session_files(
        sandbox_id=sandbox_id, user_id=user_id, session_id=session_id
    )
    if not pending:
        return
    if len(_SYNCED_LOCAL_FILES) > _LOCAL_SYNC_CACHE_MAX:
        _SYNCED_LOCAL_FILES.clear()
    base_remote = session_dir(session_id)

    async def _push(rel: str, path: Path, mtime_ns: int) -> None:
        data = await asyncio.to_thread(path.read_bytes)
        remote_path = posixpath.join(base_remote, rel)
        await sbx.files.make_dir(posixpath.dirname(remote_path))
        await sbx.files.write(remote_path, data)
        _SYNCED_LOCAL_FILES[(sandbox_id, session_id, rel)] = mtime_ns

    results = await asyncio.gather(
        *(_push(rel, path, mtime_ns) for rel, path, mtime_ns in pending),
        return_exceptions=True,
    )
    synced = sum(1 for r in results if not isinstance(r, Exception))
    if synced:
        log.info(
            f"{LogTag.SANDBOX} synced local fallback session files to sandbox",
            session_id=session_id,
            synced_count=synced,
        )


_ENSURED_CWDS: set[tuple[str, str]] = set()
_ENSURED_CWDS_MAX = 2048


async def _ensure_cwd(sbx: CodingSandbox, cwd: str) -> None:
    """Ensure cwd exists once per (sandbox_id, cwd) to avoid redundant RPCs."""
    if not cwd:
        return
    sandbox_id = str(getattr(sbx, "sandbox_id", "") or "")
    key = (sandbox_id, cwd)
    if sandbox_id and key in _ENSURED_CWDS:
        return
    with contextlib.suppress(Exception):
        await sbx.files.make_dir(cwd)
        if sandbox_id:
            if len(_ENSURED_CWDS) >= _ENSURED_CWDS_MAX:
                _ENSURED_CWDS.clear()
            _ENSURED_CWDS.add(key)


async def _execute_invocation(*, run: _BashInvocation, run_todo_id: str | None) -> _BashResult:
    """Run one prepared invocation in the sandbox: env, lab setup, dispatch, artifacts."""
    try:
        async with fs_timer(FsOps.TOOL_BASH), acquire_sandbox(run.user_id) as sbx:
            # Overlap independent sandbox pre-flight RPCs instead of serializing 3 round-trips.
            _, _, execute_env = await asyncio.gather(
                _ensure_cwd(sbx, run.cwd),
                _sync_local_session_to_sandbox(sbx, user_id=run.user_id, session_id=run.session_id),
                _build_execute_env(run, sbx),
            )
            lab_result = await _lab_run_and_env(
                user_id=run.user_id, run_todo_id=run_todo_id, sbx=sbx, base_env=execute_env
            )
            if isinstance(lab_result, str):
                return _emit_bash_error(run.run_id, lab_result, lab_result, run.session_id)
            lab, command_env = lab_result
            started_at = time.time()
            try:
                result = await _run_sandbox_command(
                    sbx=sbx,
                    run=run,
                    command_env=command_env,
                    background=run.background,
                    lab=lab,
                    run_todo_id=run_todo_id,
                )
            except BackgroundStartError as e:
                return _emit_bash_error(run.run_id, str(e), f"Error: {e}", run.session_id)
            if not run.background and run.session_id:
                # A bash command can create artifacts many ways (cat, python, mv,
                # curl -o, …), not just the write tool. Enumerate the session's
                # artifacts/ from the sandbox itself (no cross-mount race) in real time.
                async with fs_timer(FsOps.TOOL_BASH_PUBLISH):
                    links = await _publish_artifacts(
                        sbx, run.user_id, run.session_id, changed_since=started_at
                    )
                result = replace(result, text=result.text + artifact_links_note(links))
            # Equivalent under mutation: lab is set exactly when run_todo_id is
            # (_lab_run_and_env); the second test only narrows run_todo_id's type.
            if lab is not None and run_todo_id is not None:  # pragma: no mutate
                result = replace(result, text=f"{result.text}\n{_lab_footer(lab, run_todo_id)}")
            return result
    except SandboxAcquisitionError as e:
        return _emit_bash_error(
            run.run_id, str(e), f"Error: sandbox unavailable ({e})", run.session_id
        )
    except ScriptTimeoutError as e:
        # Counted in the "timeout" exit-code bucket; caught outside acquire_sandbox
        # so its liveness probe still evicts a sandbox that died mid-command.
        reason = (
            f"{e}; rerun with a larger timeout (max {BASH_MAX_TIMEOUT_SECONDS}) "
            "or with background=True"
        )
        return _emit_bash_error(run.run_id, reason, f"Error: {reason}", run.session_id)
    except Exception as e:
        # acquire_sandbox already evicted the sandbox if it died; surface it.
        log.error(f"{LogTag.SANDBOX} bash tool failed", error_type=type(e).__name__, exc_info=True)
        detail = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
        return _emit_bash_error(
            run.run_id, detail, f"Error executing command: {detail}", run.session_id
        )


async def _run_bash(
    *, config: RunnableConfig, request: _BashRequest, scoped_tools: Mapping[str, BaseTool] | None
) -> _BashResult:
    """Run one bash tool call: validate, resolve identity, execute in the sandbox."""
    log.set(tool={"name": "bash", "action": "execute"})

    run = _prepare_invocation(config=config, request=request, scoped_tools=scoped_tools)
    if isinstance(run, str):
        return _BashResult(run, failed=True)

    safe_emit(
        {
            "bash_data": {
                "id": run.run_id,
                "command": run.command,
                "cwd": run.cwd or WORKSPACE_ROOT,
                "status": "starting",
            }
        },
        session_id=run.session_id,
    )

    return await _execute_invocation(run=run, run_todo_id=request.run_todo_id)


async def _publish_artifacts(
    sbx: CodingSandbox, user_id: str, session_id: str, *, changed_since: float
) -> dict[str, str]:
    """Card each file in artifacts/ on the run; return the links of the ones this command wrote.

    Covers what the write tool cannot see (cat, python, mv, curl), in one sandbox round-trip.
    Only a file with mtime at or after changed_since (less ARTIFACT_MTIME_SKEW_SECONDS for
    host/sandbox clock drift) is linked, so a command never shares every file in the session.
    Fields and records are NUL-delimited, which no filename can contain: <path>\0<size>\0<mtime>\0.
    """
    quoted_artifacts = sh_quote(session_artifacts(session_id))
    enumerate_cmd = (
        f"test -d {quoted_artifacts} && "
        f"find {quoted_artifacts} -type f "
        f"! -name '*{WORKSPACE_TMP_SUFFIX}' "
        f"-printf '%P\\0%s\\0%T@\\0' 2>/dev/null || true"
    )
    links: dict[str, str] = {}
    try:
        res = await sbx.commands.run(enumerate_cmd, timeout=ARTIFACT_ENUMERATE_TIMEOUT_SECONDS)
    except Exception as e:
        log.warning(
            f"{LogTag.SANDBOX} could not list the files a command wrote; none are shown",
            user_id=user_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        return links

    # What follows the last NUL is never a field; a partial trailing record means find was cut short.
    stdout = getattr(res, "stdout", "") or ""  # pragma: no mutate — NUL-free text holds no field
    fields = stdout.split("\0")[:-1]
    for i in range(0, len(fields) - (len(fields) % 3), 3):
        rel, size_str, mtime_str = fields[i : i + 3]
        if not rel:
            continue
        try:
            size_bytes = int(size_str) if size_str else 0
        except ValueError:
            size_bytes = 0
        try:
            mtime = float(mtime_str) if mtime_str else time.time()
        except ValueError:
            mtime = time.time()
        placeholder = await publish_artifact(
            user_id,
            session_id,
            ArtifactInfo(
                path=rel, size_bytes=size_bytes, mtime=mtime, content_type=detect_content_type(rel)
            ),
            written_this_turn=mtime >= changed_since - ARTIFACT_MTIME_SKEW_SECONDS,
        )
        if placeholder:
            links[rel] = placeholder
    return links


async def _run_foreground(
    sbx: CodingSandbox, run: _BashInvocation, envs: dict[str, str] | None = None
) -> _BashResult:
    """Run a command synchronously and stream stdout/stderr chunks."""

    def _on_stdout(chunk: str) -> None:
        safe_emit(
            {
                "bash_data": {
                    "id": run.run_id,
                    "status": "running",
                    "stream": "stdout",
                    "chunk": chunk,
                }
            },
            session_id=run.session_id,
        )

    def _on_stderr(chunk: str) -> None:
        safe_emit(
            {
                "bash_data": {
                    "id": run.run_id,
                    "status": "running",
                    "stream": "stderr",
                    "chunk": chunk,
                }
            },
            session_id=run.session_id,
        )

    result = await run_foreground(
        sbx,
        ScriptCommand(
            run_id=run.run_id,
            script=run.command,
            cwd=run.cwd or WORKSPACE_ROOT,
            timeout_seconds=run.timeout,
        ),
        envs,
        layout=WORKSPACE_LAYOUT,
        on_stdout=_on_stdout,
        on_stderr=_on_stderr,
    )

    safe_emit(
        {
            "bash_data": {
                "id": run.run_id,
                "status": "exited",
                "exit_code": result.exit_code,
            }
        },
        session_id=run.session_id,
    )

    parts: list[str] = [f"exit_code: {result.exit_code}"]
    if result.stdout:
        parts.append("stdout:\n" + result.stdout)
    if result.stderr:
        parts.append("stderr:\n" + result.stderr)
    if result.truncated and result.log_path:
        parts.append(f"[output truncated; full log at {result.log_path}]")
    return _BashResult(
        "\n\n".join(parts), exit_code=result.exit_code, failed=bool(result.exit_code)
    )


async def _run_background(
    sbx: CodingSandbox, run: _BashInvocation, envs: dict[str, str] | None = None
) -> _BashResult:
    """Detach a long-running command and return its pid + log path.

    The nohup child inherits ``envs``, so background scripts can call GAIA
    tools too, until the token's TTL (bounded by BASH_MAX_TIMEOUT_SECONDS)
    runs out; after that calls fail with 401 rather than living forever.
    """
    log_path = f"{runs_log_dir()}/{run.run_id}.log"
    # Braces keep `&` on nohup alone: `a && b & echo` backgrounds the whole list
    # in a subshell that holds stdout, so the launch blocks until the command ends.
    wrapped = (
        f"mkdir -p {sh_quote(runs_log_dir())} && "
        f"{{ nohup bash -c {sh_quote(run.command)} > {sh_quote(log_path)} 2>&1 & }} "
        "&& echo $!"
    )
    result = await sbx.commands.run(
        wrapped, cwd=run.cwd or WORKSPACE_ROOT, envs=envs or {}, timeout=10
    )
    pid = (getattr(result, "stdout", "") or "").strip()
    if not pid:
        raise BackgroundStartError(
            f"failed to start background command (stderr: {getattr(result, 'stderr', '')})"
        )
    safe_emit(
        {
            "bash_data": {
                "id": run.run_id,
                "status": "background_started",
                "pid": pid,
                "log_path": log_path,
            }
        },
        session_id=run.session_id,
    )
    return _BashResult(
        f"Started in background. pid={pid}, log_path={log_path}\n"
        f'Tail the log via bash("tail -f {log_path}")'
    )
