"""Persistent `bash` tool — run shell commands in the user's E2B sandbox."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import contextlib
from dataclasses import dataclass, field
import posixpath
import re
import time
from typing import Annotated
import uuid

from e2b import CommandExitException, TimeoutException
from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import BaseTool, tool
from prometheus_client import Counter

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
    BASH_MAX_COMMAND_LENGTH,
    BASH_MAX_TIMEOUT_SECONDS,
    WORKSPACE_TMP_SUFFIX,
)
from app.constants.todos import FAILED_LABEL, GAIA_TRACKED_LABEL
from app.constants.vault import VaultUseKind
from app.db.repositories.todos import todo_repository
from app.decorators import with_doc, with_rate_limiting
from app.models.agent_config import read_agent_configurable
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
from app.services.connectors.scrub import SecretMask, StreamScrubber
from app.services.feature_flags import is_code_mode_enabled
from app.services.sandbox import (
    CodingSandbox,
    SandboxAcquisitionError,
    acquire_sandbox,
)
from app.services.sandbox.execute_client import (
    mint_execute_env,
    sandbox_execute_enabled,
    seed_execute_client,
)
from app.services.storage import ArtifactInfo, FsOps, fs_timer
from app.services.triggers.subscription_service import unregister_subscription
from app.services.vault.consent import VaultUse, VaultUseRefusedError
from app.services.vault.resolve import resolve_use
from app.templates.docstrings.coding_tools_docs import BASH_TOOL
from app.utils.output_limiter import truncate_head_tail
from app.utils.prometheus_registry import register_once
from shared.py.wide_events import log

_ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
MAX_TIMEOUT_SECONDS = 600
DEFAULT_TIMEOUT_SECONDS = 120
MAX_COMMAND_LENGTH = 16_000

# Bucketed bash exit code counter (fs-metrics-coverage contract). Mirrors
# shell semantics: 0=success, 1-126=generic failure, 127=not found,
# 128-254=killed by signal, 255=catch-all, "timeout"=our deadline.
_BASH_EXIT_CODE_TOTAL = register_once(
    "tool_bash_exit_code_total",
    lambda: Counter(
        name="tool_bash_exit_code_total",
        documentation="Bucketed bash tool exit codes",
        labelnames=("exit_code",),
    ),
)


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
    if code == 127:
        return "127"
    if code == 255:
        return "255"
    if 1 <= code <= 126:
        return "1-126"
    if 128 <= code <= 254:
        return "128-254"
    return "255"


def _record_bash_exit_code(code: int | None, *, timed_out: bool) -> None:
    """Increment the exit-code counter once per command completion. Non-fatal."""
    try:
        _BASH_EXIT_CODE_TOTAL.labels(exit_code=_bucket_exit_code(code, timed_out=timed_out)).inc()
    except Exception as e:
        log.warning(
            "[metrics] bash exit_code inc failed",
            error_type=type(e).__name__,
        )


def _emit_bash_error(run_id: str, chunk: str, return_message: str, session_id: str | None) -> str:
    """Emit a terminal error event for a bash run and return the error string."""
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
    return return_message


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

    @tool
    @with_rate_limiting("bash_execution")
    @with_doc(BASH_TOOL)
    async def bash(
        config: RunnableConfig,
        command: Annotated[str, "Shell command to run inside /workspace"],
        cwd: Annotated[
            str,
            "Working directory; defaults to your session root (holds artifacts/, scratch/, user-uploaded/)",
        ] = "",
        # Agent-facing tool parameter: the e2b server-side command deadline (see
        # _run_foreground). A local asyncio.timeout context manager can't replace it
        # — it would cancel our coroutine without killing the remote command.
        timeout: Annotated[
            int, "Seconds before kill"
        ] = BASH_DEFAULT_TIMEOUT_SECONDS,  # NOSONAR python:S7483
        background: Annotated[bool, "Run detached; returns pid + log path"] = False,
        run_todo_id: Annotated[
            str | None,
            "Tracked todo id: seed a sandbox run and subscribe the todo to its "
            "events before running. See SANDBOX RUNS in the description.",
        ] = None,
        secrets: Annotated[
            dict[str, str] | None,
            "Vault API keys or notes to set as env vars for this command, by var name, e.g. "
            '{"OPENAI_API_KEY": "OpenAI"}. The user approves every such command exactly as '
            "written, and the approval runs it once. Known encodings of a value are masked in "
            "the output; nothing else is, so use the value only where the command needs it. "
            "Foreground only.",
        ] = None,
    ) -> str:
        """Run a shell command in the user's persistent coding sandbox."""
        request = _BashRequest(
            command=command,
            cwd=cwd,
            timeout=timeout,
            background=background,
            run_todo_id=run_todo_id,
            secrets=secrets or {},
        )
        return await _run_bash(config=config, request=request, scoped_tools=scoped_tools)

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
    #: Env var name to the vault item it is set from.
    secrets: Mapping[str, str] = field(default_factory=dict)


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
    #: The vault values set as env vars for this command; scrubbed out of everything it prints.
    vault_env: Mapping[str, str] = field(default_factory=dict, repr=False)


async def _build_execute_env(run: _BashInvocation, sbx: CodingSandbox) -> dict[str, str] | None:
    """Seed code mode and mint the per-run execute env, or None when code mode is off."""
    # Two gates: the env secret arms the mechanism globally, the
    # per-user flag rolls it out (default off).
    if not sandbox_execute_enabled() or not await is_code_mode_enabled(run.user_id):
        return None
    # Code mode token is per-invocation, process-scoped, TTL-bound to this
    # command's timeout (see execute_client.py threat model): bash scripts
    # may call GAIA tools via from gaia import execute.
    await seed_execute_client(sbx)
    return mint_execute_env(
        user_id=run.user_id,
        run_id=run.run_id,
        config=run.config,
        sandbox_id=getattr(sbx, "sandbox_id", None),
        command_timeout_seconds=BASH_MAX_TIMEOUT_SECONDS if run.background else run.timeout,
        scoped_tool_names=None if run.scoped_tools is None else sorted(run.scoped_tools),
    )


@dataclass(frozen=True)
class _LabRun:
    """A seeded agent-lab run: its id, the todo's subscription to it, and the GAIA_LAB_* env."""

    run_id: str
    subscription_id: str
    env: dict[str, str]


class BackgroundStartError(RuntimeError):
    """The detached command printed no pid, so nothing is running."""


class CommandTimeoutError(RuntimeError):
    """The foreground command ran past its deadline: an expected outcome, not a tool fault."""

    def __init__(self, timeout_seconds: int) -> None:
        super().__init__(
            f"command did not finish within {timeout_seconds}s; rerun with a larger timeout "
            f"(max {BASH_MAX_TIMEOUT_SECONDS}) or with background=True"
        )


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
) -> str:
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


async def _prepare_invocation(
    *, config: RunnableConfig, request: _BashRequest, scoped_tools: Mapping[str, BaseTool] | None
) -> _BashInvocation | str:
    """Validate the request and resolve identity; or the plain error string for the tool."""
    if not request.command or not request.command.strip():
        return "Error: command cannot be empty"
    if len(request.command) > BASH_MAX_COMMAND_LENGTH:
        return f"Error: command exceeds {BASH_MAX_COMMAND_LENGTH} characters"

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
    vault_env = await _vault_env(
        user_id, run_id, read_agent_configurable(config).approval_id, request
    )
    if isinstance(vault_env, str):
        return vault_env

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
        vault_env=vault_env,
    )


async def _vault_env(
    user_id: str, run_id: str, approval_id: str | None, request: _BashRequest
) -> dict[str, str] | str:
    """Open the vault items the command sets as env vars, under the approval of this exact call; or the tool's error."""
    if not request.secrets:
        return {}
    if request.background:
        return "Error: vault secrets are set only for a foreground command"
    if bad := [name for name in request.secrets if not _ENV_NAME.fullmatch(name)]:
        return f"Error: {bad[0]!r} is not an env var name (A-Z, 0-9 and _)"
    try:
        # One consent per item: two vars set from one item spend it once.
        opened = {
            ref: (
                await resolve_use(user_id, VaultUse(ref, VaultUseKind.SANDBOX), run_id, approval_id)
            ).secret
            for ref in dict.fromkeys(request.secrets.values())
        }
    except VaultUseRefusedError as e:
        return f"Error: {e}"
    return {name: opened[ref] for name, ref in request.secrets.items()}


async def _execute_invocation(*, run: _BashInvocation, run_todo_id: str | None) -> str:
    """Run one prepared invocation in the sandbox: env, lab setup, dispatch, artifacts."""
    try:
        async with fs_timer(FsOps.TOOL_BASH), acquire_sandbox(run.user_id) as sbx:
            if run.cwd:
                # Session dirs are created on demand, so a resolved cwd may
                # not exist yet. `make_dir` creates parents and no-ops if it
                # already exists.
                with contextlib.suppress(Exception):
                    await sbx.files.make_dir(run.cwd)
            execute_env = await _build_execute_env(run, sbx)
            lab_result = await _lab_run_and_env(
                user_id=run.user_id, run_todo_id=run_todo_id, sbx=sbx, base_env=execute_env
            )
            if isinstance(lab_result, str):
                return _emit_bash_error(run.run_id, lab_result, lab_result, run.session_id)
            lab, command_env = lab_result
            if run.vault_env:
                command_env = {**(command_env or {}), **run.vault_env}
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
                result += artifact_links_note(links)
            # Equivalent under mutation: lab is set exactly when run_todo_id is
            # (_lab_run_and_env); the second test only narrows run_todo_id's type.
            if lab is not None and run_todo_id is not None:  # pragma: no mutate
                result = f"{result}\n{_lab_footer(lab, run_todo_id)}"
            return result
    except SandboxAcquisitionError as e:
        return _emit_bash_error(
            run.run_id, str(e), f"Error: sandbox unavailable ({e})", run.session_id
        )
    except CommandTimeoutError as e:
        # Counted in the "timeout" exit-code bucket; caught outside acquire_sandbox
        # so its liveness probe still evicts a sandbox that died mid-command.
        return _emit_bash_error(run.run_id, str(e), f"Error: {e}", run.session_id)
    except Exception as e:
        # acquire_sandbox already evicted the sandbox if it died; surface it.
        log.error(f"{LogTag.SANDBOX} bash tool failed", error_type=type(e).__name__, exc_info=True)
        return _emit_bash_error(run.run_id, str(e), f"Error executing command: {e}", run.session_id)


async def _run_bash(
    *, config: RunnableConfig, request: _BashRequest, scoped_tools: Mapping[str, BaseTool] | None
) -> str:
    """Run one bash tool call: validate, resolve identity, execute in the sandbox."""
    log.set(tool={"name": "bash", "action": "execute"})

    run = await _prepare_invocation(config=config, request=request, scoped_tools=scoped_tools)
    if isinstance(run, str):
        return run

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
    enumerate_cmd = (
        f"find {sh_quote(session_artifacts(session_id))} -type f "
        f"! -name '*{WORKSPACE_TMP_SUFFIX}' "
        f"-printf '%P\\0%s\\0%T@\\0' 2>/dev/null"
    )
    links: dict[str, str] = {}
    try:
        res = await sbx.commands.run(enumerate_cmd, timeout=ARTIFACT_ENUMERATE_TIMEOUT_SECONDS)
    except Exception:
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


async def _persist_run_log(sbx: CodingSandbox, run_id: str, stdout: str, stderr: str) -> None:
    """Write the full foreground output to /workspace/.gaia/runs/{run_id}.log.

    The bash docstring promises this; it lets the agent re-read output that
    was truncated in the tool return value.
    """
    log_path = f"{runs_log_dir()}/{run_id}.log"
    body = stdout + "\n---STDERR---\n" + stderr
    # Native write auto-creates the runs/ parent and takes the body as data —
    # no base64 round-trip, no shell.
    with contextlib.suppress(Exception):
        await sbx.files.write(log_path, body)


async def _run_foreground(
    sbx: CodingSandbox, run: _BashInvocation, envs: dict[str, str] | None = None
) -> str:
    """Run a command synchronously and stream stdout/stderr chunks, vault values scrubbed."""
    mask = SecretMask.marking(run.vault_env.values())
    streams = {name: StreamScrubber(mask) for name in ("stdout", "stderr")}

    def _emit(stream: str, chunk: str) -> None:
        if not chunk:
            return
        safe_emit(
            {
                "bash_data": {
                    "id": run.run_id,
                    "status": "running",
                    "stream": stream,
                    "chunk": chunk,
                }
            },
            session_id=run.session_id,
        )

    def _on_stdout(chunk: str) -> None:
        _emit("stdout", streams["stdout"].feed(chunk))

    def _on_stderr(chunk: str) -> None:
        _emit("stderr", streams["stderr"].feed(chunk))

    try:
        # `run.timeout` is the e2b server-side deadline; a local asyncio.timeout
        # would only cancel our coroutine, not the remote command.
        result = await sbx.commands.run(  # NOSONAR python:S7483
            run.command,
            cwd=run.cwd or WORKSPACE_ROOT,
            envs=envs or {},
            on_stdout=_on_stdout,
            on_stderr=_on_stderr,
            timeout=run.timeout,
        )
        exit_code = getattr(result, "exit_code", None)
        stdout = getattr(result, "stdout", "") or ""
        stderr = getattr(result, "stderr", "") or ""
    except CommandExitException as e:
        # A non-zero exit (grep no-match, failing test, linter) is a normal
        # command outcome, not a tool failure — the SDK raises instead of
        # returning, so translate it back into a result we report normally.
        exit_code, stdout, stderr = e.exit_code, e.stdout or "", e.stderr or ""
    except (TimeoutException, TimeoutError) as e:
        _record_bash_exit_code(None, timed_out=True)
        raise CommandTimeoutError(run.timeout) from e
    except asyncio.CancelledError:
        _record_bash_exit_code(None, timed_out=True)
        raise
    except Exception:
        _record_bash_exit_code(None, timed_out=False)
        raise

    _record_bash_exit_code(exit_code, timed_out=False)
    for name, scrubber in streams.items():
        _emit(name, scrubber.flush())
    stdout, stderr = mask(stdout), mask(stderr)

    await _persist_run_log(sbx, run.run_id, stdout, stderr)

    safe_emit(
        {
            "bash_data": {
                "id": run.run_id,
                "status": "exited",
                "exit_code": exit_code,
            }
        },
        session_id=run.session_id,
    )

    parts: list[str] = [f"exit_code: {exit_code}"]
    if stdout:
        parts.append("stdout:\n" + truncate_head_tail(stdout))
    if stderr:
        parts.append("stderr:\n" + truncate_head_tail(stderr))
    return "\n\n".join(parts)


async def _run_background(
    sbx: CodingSandbox, run: _BashInvocation, envs: dict[str, str] | None = None
) -> str:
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
    return (
        f"Started in background. pid={pid}, log_path={log_path}\n"
        f'Tail the log via bash("tail -f {log_path}")'
    )
