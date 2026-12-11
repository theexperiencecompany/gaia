"""
MCP Utility Functions.

Contains helper functions for MCP client operations including
PKCE generation, tool wrapping, and schema handling.
"""

from collections.abc import Awaitable, Callable, Collection, Iterable, Sequence
from functools import wraps
import inspect
import re
from typing import NamedTuple

from langchain_core.tools import BaseTool

from app.constants.log_tags import LogTag
from app.constants.mcp import (
    MCP_TOOL_FAILURE_LOG_MAX_CHARS,
    MCP_TOOL_NAME_MAX_CHARS,
    MCP_TOOL_NAME_SEPARATOR,
    MCP_UNNAMED_SOURCE_PREFIX,
)
from app.models.mcp_config import McpToolProvenance
from app.services.mcp.mcp_errors import (
    MCPAuthorizationRequiredError,
    McpToolResultError,
    OAuthGrantLockUnavailableError,
    response_status,
)
from app.utils.errors import IntegrationNotConnectedError
from shared.py.wide_events import log


def canonical_tool_name_map(names: Iterable[str]) -> dict[str, str]:
    """Map underscore-canonical → original tool name.

    MCP tools keep their original (often hyphenated) names because the
    upstream server expects them, but LLMs commonly echo them with
    underscores. Use the returned map to recover the canonical name when an
    LLM call misses the strict bound-set membership check.
    """
    return {n.replace("-", "_"): n for n in names}


def source_prefixed_tool_name(source_name: str, tool_name: str, taken: Collection[str]) -> str:
    """Name a tool after its source, not in taken: ("Dodo Payments", "execute") -> "dodo_payments_execute".

    A name already taken gets a numeric suffix (dodo_payments_execute_2).
    """
    sep = MCP_TOOL_NAME_SEPARATOR
    slug = re.sub(r"[^a-z0-9]+", sep, source_name.lower()).strip(sep)
    attempt = 1
    while True:
        suffix = f"{sep}{attempt}" if attempt > 1 else ""
        budget = MCP_TOOL_NAME_MAX_CHARS - len(tool_name) - len(sep) - len(suffix)
        prefix = slug[:budget].rstrip(sep)
        name = f"{prefix or MCP_UNNAMED_SOURCE_PREFIX}{sep}{tool_name}{suffix}"
        if name not in taken:
            return name
        attempt += 1


def gaia_tool_names(
    source_name: str,
    server_names: Sequence[str],
    reserved: Collection[str],
    shared: Collection[str],
    taken: Collection[str] = (),
) -> dict[str, str]:
    """Map each server tool name to its GAIA-facing name.

    A name is source-prefixed iff GAIA reserves it or another of the user's MCP
    servers exposes it (shared), so the result never depends on connect order.
    A prefixed name never lands on one in taken (another server's GAIA names).
    """
    clashing = {name for name in server_names if name in reserved or name in shared}
    taken = {*reserved, *(set(server_names) - clashing), *taken}
    names: dict[str, str] = {}
    for name in server_names:
        if name in clashing:
            names[name] = source_prefixed_tool_name(source_name, name, taken)
            taken.add(names[name])
        else:
            names[name] = name
    return names


_CONNECTION_ERROR_PATTERNS = (
    "timeout",
    "connection reset",
    "connection reset by peer",
    "broken pipe",
    "unexpected eof",
    "eof error",
    "eoferror",
    "connection refused",
    "connection closed",
    "server disconnected",
    "connect call failed",
    "network unreachable",
    "no route to host",
    "not connected",
    "session closed",
    "session expired",
    "session terminated",
    "ssl",
    "certificate",
)


def _log_tool_failure(tool: BaseTool, error: Exception, *, after_reconnect: bool) -> None:
    """Log one failed MCP tool call: which integration and tool, how it failed, never its arguments."""
    log.warning(
        f"{LogTag.MCP} MCP tool failed",
        integration_id=McpToolProvenance.model_validate(tool.metadata or {}).integration_id,
        tool_name=tool.name,
        error_type=type(error).__name__,
        http_status=response_status(error),
        error=str(error)[:MCP_TOOL_FAILURE_LOG_MAX_CHARS],
        after_reconnect=after_reconnect,
    )


def _sign_in_required(tool: BaseTool, cause: Exception) -> Exception:
    """Return the not-connected error for the MCP server a tool belongs to, or the cause when unstamped."""
    provenance = McpToolProvenance.model_validate(tool.metadata or {})
    if not provenance.integration_id:
        return cause
    return IntegrationNotConnectedError(
        integration_id=provenance.integration_id,
        integration_name=None,
        why=f"The MCP server rejected the stored credentials: {cause}",
        grant_died=True,
    )


def _carries_auth_error(error: McpToolResultError, codes: Collection[str]) -> bool:
    """Whether a result's body names one of the error codes its integration declares for a rejected token."""
    return any(code in str(error) for code in codes)


class _Recovery(NamedTuple):
    """The ways a wrapped tool heals a session its server rejected."""

    evict: Callable[[], None] | None
    reconnect: Callable[[str, dict[str, object]], Awaitable[object]] | None
    renew_grant: Callable[[], Awaitable[bool]] | None


async def _renew_and_retry_rejected_result(
    tool: BaseTool,
    rejection: McpToolResultError,
    filtered_kwargs: dict[str, object],
    codes: Collection[str],
    recovery: _Recovery,
) -> object:
    """Renew the grant a result rejected and retry once; a dead grant asks for sign-in, a failed renewal keeps the grant and the result."""
    if recovery.evict:
        recovery.evict()
    if not (recovery.reconnect and recovery.renew_grant):
        raise _sign_in_required(tool, rejection) from rejection
    try:
        renewed = await recovery.renew_grant()
    except MCPAuthorizationRequiredError as dead_grant:
        raise _sign_in_required(tool, rejection) from dead_grant
    except OAuthGrantLockUnavailableError:
        return rejection.content
    if not renewed:
        return rejection.content
    return await _retry_after_reconnect(tool, recovery.reconnect, filtered_kwargs, codes)


async def _retry_after_reconnect(
    tool: BaseTool,
    reconnect_and_retry: Callable[[str, dict[str, object]], Awaitable[object]],
    filtered_kwargs: dict[str, object],
    result_auth_error_codes: Collection[str] = (),
    renew_first: _Recovery | None = None,
) -> object:
    """Call the tool once more on a fresh connection; raise only when the user must sign in again.

    renew_first is given when no renewal has been tried yet: a declared rejection then renews the grant before it counts as dead.
    """
    try:
        return await reconnect_and_retry(tool.name, filtered_kwargs)
    except McpToolResultError as retry_err:
        _log_tool_failure(tool, retry_err, after_reconnect=True)
        if _carries_auth_error(retry_err, result_auth_error_codes):
            if renew_first is not None:
                return await _renew_and_retry_rejected_result(
                    tool, retry_err, filtered_kwargs, result_auth_error_codes, renew_first
                )
            raise _sign_in_required(tool, retry_err) from retry_err
        return retry_err.content
    except Exception as retry_err:
        _log_tool_failure(tool, retry_err, after_reconnect=True)
        # A 401 that survives a fresh token, or no token at all: only
        # the user can fix it, by signing in again.
        if isinstance(retry_err, MCPAuthorizationRequiredError) or (
            "401" in str(retry_err) or "unauthorized" in str(retry_err).lower()
        ):
            raise _sign_in_required(tool, retry_err) from retry_err
        return f"MCP tool error after reconnect: {retry_err}"


def wrap_tool_with_null_filter(
    tool: BaseTool,
    on_connection_error: Callable[[], None] | None = None,
    reconnect_and_retry: Callable[[str, dict[str, object]], Awaitable[object]] | None = None,
    result_auth_error_codes: Collection[str] = (),
    renew_rejected_grant: Callable[[], Awaitable[bool]] | None = None,
) -> BaseTool:
    """Wrap a LangChain MCP tool with null-arg filtering and transparent reconnect.

    A 401, or a result body carrying one of result_auth_error_codes, evicts the session,
    renews the grant and retries once; a rejection that survives asks the user to sign in.
    """
    # mcp_use's adapter sets handle_tool_error=True by default, swallowing
    # exceptions as a formatted string; flip it off so _arun re-raises and
    # the reconnect path can run.
    if hasattr(tool, "handle_tool_error"):
        tool.handle_tool_error = False

    original_arun = tool._arun
    recovery = _Recovery(on_connection_error, reconnect_and_retry, renew_rejected_grant)

    @wraps(original_arun)
    async def filtered_arun(**kwargs: object) -> object:
        filtered_kwargs = {k: v for k, v in kwargs.items() if v is not None}
        log.set(operation="mcp_tool_call", tool_name=tool.name)
        log.debug(
            f"{LogTag.MCP} MCP tool call args filtered",
            name=tool.name,
            kwargs=kwargs,
            filtered_kwargs=filtered_kwargs,
        )
        try:
            return await original_arun(**filtered_kwargs)
        except McpToolResultError as e:
            _log_tool_failure(tool, e, after_reconnect=False)
            if not _carries_auth_error(e, result_auth_error_codes):
                return e.content
            return await _renew_and_retry_rejected_result(
                tool, e, filtered_kwargs, result_auth_error_codes, recovery
            )
        except Exception as e:
            error_msg = str(e)
            error_lower = error_msg.lower()
            _log_tool_failure(tool, e, after_reconnect=False)

            is_auth_error = "401" in error_msg or "unauthorized" in error_lower
            is_connection_error = any(pat in error_lower for pat in _CONNECTION_ERROR_PATTERNS)

            # A dropped session surfaces as a connection error OR a 401 (the vendored
            # client reconnects in place with a now-expired token). Both heal the same
            # way: evict + reconnect, which refreshes the token. Try once.
            if is_auth_error or is_connection_error:
                if on_connection_error:
                    if inspect.iscoroutinefunction(on_connection_error):
                        raise TypeError(
                            "on_connection_error must be a synchronous callable, not a coroutine function"
                        ) from None
                    log.warning(
                        f"{LogTag.MCP} MCP tool session error, evicting session",
                        name=tool.name,
                        error=str(e),
                        error_type=type(e).__name__,
                    )
                    on_connection_error()

                if reconnect_and_retry:
                    log.warning(
                        f"{LogTag.MCP} MCP tool attempting transparent reconnect-and-retry",
                        name=tool.name,
                        error=str(e),
                        error_type=type(e).__name__,
                    )
                    return await _retry_after_reconnect(
                        tool,
                        reconnect_and_retry,
                        filtered_kwargs,
                        result_auth_error_codes,
                        renew_first=recovery,
                    )

                if is_auth_error:
                    raise _sign_in_required(tool, e) from e

            if "Cannot read properties of undefined" in error_msg:
                return (
                    f"The MCP server encountered an internal error while processing your "
                    f"request. This is typically a bug in the MCP server implementation. "
                    f"Error: {error_msg}"
                )
            # Matched by type, not substring — "timeout" inside a tool error
            # message would otherwise get rebranded as an MCP server timeout.
            if isinstance(e, TimeoutError) or "timeouterror" in type(e).__name__.lower():
                return f"The MCP server timed out. Please try again. Error: {error_msg}"
            return f"MCP tool error: {error_msg}"

    tool._arun = filtered_arun  # type: ignore[method-assign]  # swapping BaseTool._arun with a filtered wrapper is the deliberate dispatch mechanism
    # Stash original for the reconnect path to bypass this wrapper on retry.
    tool._original_arun = original_arun
    return tool


def wrap_tools_with_null_filter(
    tools: list[BaseTool],
    on_connection_error: Callable[[], None] | None = None,
    reconnect_and_retry: Callable[[str, dict[str, object]], Awaitable[object]] | None = None,
    result_auth_error_codes: Collection[str] = (),
    renew_rejected_grant: Callable[[], Awaitable[bool]] | None = None,
) -> list[BaseTool]:
    """Wrap all tools with null filtering + optional transparent reconnect."""
    return [
        wrap_tool_with_null_filter(
            t,
            on_connection_error=on_connection_error,
            reconnect_and_retry=reconnect_and_retry,
            result_auth_error_codes=result_auth_error_codes,
            renew_rejected_grant=renew_rejected_grant,
        )
        for t in tools
    ]
