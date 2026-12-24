"""The /mcp resource: code mode over the execute proxy for an outside app, with no tools of its own.

Each tool reads the connected app the auth middleware signed in on the request, then calls the
discovery, schema and dispatch functions every other caller uses. A refusal is an MCP tool error
the app's model can act on; only the auth 401 is the middleware's HTTP answer.
"""

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from enum import StrEnum
import functools
from typing import Annotated, ParamSpec
from urllib.parse import urlsplit
import uuid

from fastapi import FastAPI
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.session import ServerSession
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field, RootModel
from starlette.requests import Request

from app.agents.tools.core.retrieval import search_exposed_tools
from app.agents.tools.execute.dispatch import (
    ToolExecutionResult,
    ToolSpace,
    dispatch_config_for,
    dispatch_tool,
)
from app.agents.tools.execute.effect_claims import (
    EffectInterrupted,
    EffectKeyReused,
    interrupted,
    key_reused,
)
from app.agents.tools.execute.execute_tool import output_for_model
from app.agents.tools.execute.exposure import exposed_tool_contract
from app.api.v1.middleware.auth import get_connected_app, get_current_user
from app.api.v1.middleware.tiered_rate_limiter import (
    CostBudgetExceededException,
    RateLimitExceededException,
)
from app.config.connected_apps import AuthorizationServerAddresses
from app.constants.chat import CHAT_MESSAGE_MAX_CHARS
from app.constants.connected_apps import (
    ASK_GAIA_STATUS_WAIT_SECONDS,
    ASK_GAIA_TOOL_NAME,
    ASK_GAIA_WAIT_SECONDS,
    MCP_RESOURCE_PATH,
)
from app.constants.log_tags import LogTag
from app.models.connected_app_models import ConnectedAppAccess
from app.models.conversation_send_models import AskAnswer, AskPending, AskRefusal, AskReplied
from app.models.execute_models import (
    ApprovalLink,
    DispatchError,
    DispatchErrorKind,
    ExposedTool,
    Exposure,
)
from app.models.user_models import AuthenticatedUser
from app.services.connected_apps.access import ConnectedAppPrincipal
from app.services.connected_apps.clients import connected_app
from app.services.conversation.ask import ask, read_answer
from app.services.sandbox.errors import SandboxRateLimitError
from app.services.sandbox.script_run import (
    CodeModeDisabledError,
    InvalidScriptError,
    ScriptExited,
    ScriptTimedOut,
    run_script,
)
from app.utils.callables import callable_name
from app.utils.output_limiter import DEFAULT_HEAD_BYTES, DEFAULT_TAIL_BYTES, truncate_head_tail
from shared.py.analytics.catalog.attribution import Actor
from shared.py.analytics.catalog.properties import Identifier
from shared.py.analytics.context import analytics_context, current_analytics_context
from shared.py.wide_events import log

_P = ParamSpec("_P")
_SERVER_NAME = "GAIA"
_INSTRUCTIONS = (
    "GAIA is the user's personal assistant: their todos, memory, calendar, email and every "
    "integration they connected. Find a tool with search_tools, read its arguments with "
    "get_tool_schema, then run it with execute. For work that takes many calls, run a script "
    "in a fresh GAIA sandbox with run_code. For open-ended work that needs GAIA's own "
    "judgement, ask GAIA in plain words with ask_gaia, and when it answers pending, read the "
    "reply with ask_gaia_status. A tool error says what to do next."
)
#: All an outside app learns of an unexpected failure; its detail can name hosts and credentials.
_UNEXPECTED_FAILURE = "GAIA hit an internal error running this tool. Try again in a moment."
_TRUNCATED_NOTE = (
    f"This result was truncated to its first {DEFAULT_HEAD_BYTES // 1024} KB and last "
    f"{DEFAULT_TAIL_BYTES // 1024} KB. To see the part that was cut, run the tool again with "
    "data that narrows what it returns, such as a filter, a smaller limit or one page."
)

_ASK_NEEDS_WRITE = DispatchError(
    kind=DispatchErrorKind.READ_ONLY,
    detail="Asking GAIA can change the user's data, and this app has read-only access.",
    hint="Use search_tools and execute with read tools, or ask the user to give this app "
    "read and write access in GAIA.",
)
_ASK_REFUSALS: dict[AskRefusal, tuple[str, str]] = {
    AskRefusal.UNKNOWN_CONVERSATION: (
        "No conversation with that id was started by this app.",
        "Leave conversation_id out to start a new conversation.",
    ),
    AskRefusal.UNKNOWN_MESSAGE: (
        "The conversation holds no message this app asked at that seq.",
        "Pass the conversation_id and seq that ask_gaia returned.",
    ),
}


class _FoundTools(BaseModel):
    tools: list[ExposedTool]


class _RunCodeRefusal(StrEnum):
    """Why run_code started no script, where no dispatch error says it."""

    CODE_MODE_OFF = "code_mode_off"
    LIMIT_REACHED = "limit_reached"


class _ToolError(BaseModel):
    error: DispatchErrorKind | _RunCodeRefusal | AskRefusal
    detail: str
    hint: str
    approval: ApprovalLink | None = None


#: The app.state attribute holding the mounted server's session manager, for the lifespan to run.
_SESSIONS_STATE = "mcp_session_manager"

#: What FastMCP hands each tool; the mounted server keeps no lifespan state.
ToolContext = Context[ServerSession, object]


def mount_mcp_server(app: FastAPI, addresses: AuthorizationServerAddresses) -> None:
    """Serve the stateless MCP server at MCP_RESOURCE_PATH; any replica answers any request."""
    server = _mcp_server(addresses)
    app.router.routes.extend(server.streamable_http_app().routes)
    setattr(app.state, _SESSIONS_STATE, server.session_manager)


@asynccontextmanager
async def running_mcp_sessions(app: FastAPI) -> AsyncGenerator[None]:
    """Run the mounted server's session manager for the block; Starlette never runs a mounted app's lifespan."""
    manager = getattr(app.state, _SESSIONS_STATE, None)
    if not isinstance(manager, StreamableHTTPSessionManager):
        yield
        return
    async with manager.run():
        yield


def _mcp_server(addresses: AuthorizationServerAddresses) -> FastMCP:
    """Build the server, answering only on the resource's own host, with the code-mode tools."""
    resource = urlsplit(str(addresses.resource))
    server = FastMCP(
        _SERVER_NAME,
        instructions=_INSTRUCTIONS,
        stateless_http=True,
        streamable_http_path=MCP_RESOURCE_PATH,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[resource.netloc],
            allowed_origins=[f"{resource.scheme}://{resource.netloc}"],
        ),
    )
    read_only = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
    server.tool(annotations=read_only)(_failures_logged(search_tools))
    server.tool(annotations=read_only)(_failures_logged(get_tool_schema))
    server.tool()(_failures_logged(execute))
    server.tool()(_failures_logged(run_code))
    server.tool()(_failures_logged(ask_gaia))
    server.tool(annotations=read_only)(_failures_logged(ask_gaia_status))
    return server


def _failures_logged(
    tool: Callable[_P, Awaitable[CallToolResult]],
) -> Callable[_P, Awaitable[CallToolResult]]:
    """Log a tool's unexpected failure on the request's event and answer the app with a fixed tool error."""

    @functools.wraps(tool)
    async def run(*args: _P.args, **kwargs: _P.kwargs) -> CallToolResult:
        try:
            return await tool(*args, **kwargs)  # pragma: no mutate — FastMCP passes keywords only
        except Exception as e:
            log.error(
                f"{LogTag.API} connected app MCP tool failed",
                tool=callable_name(tool),
                error_type=type(e).__name__,
                exc_info=True,
            )
            return CallToolResult(
                isError=True, content=[TextContent(type="text", text=_UNEXPECTED_FAILURE)]
            )

    return run


async def search_tools(query: str, ctx: ToolContext) -> CallToolResult:
    """Find the user's GAIA tools for a task, best match first, each with whether it reads or writes."""
    principal = _principal(ctx)
    found = await search_exposed_tools(principal.user_id, query)
    return _ok(_FoundTools(tools=found))


async def get_tool_schema(tool_name: Identifier, ctx: ToolContext) -> CallToolResult:
    """Read one tool's description, the arguments execute's data must match, and what it returns."""
    principal = _principal(ctx)
    contract = await exposed_tool_contract(principal.user_id, tool_name)
    if isinstance(contract, DispatchError):
        return _error(contract, None)
    return _ok(contract)


async def execute(
    tool_name: Identifier,
    data: dict[str, object],
    ctx: ToolContext,
    idempotency_key: Identifier | None = None,
) -> CallToolResult:
    """Run one tool by its exact name with data matching its schema.

    Send the same idempotency_key when retrying a call that changes data: a repeat returns the
    first run's result instead of acting twice.
    """
    principal = _principal(ctx)
    result = await dispatch_tool(
        user_id=principal.user_id,
        tool_name=tool_name,
        data=data,
        config=await dispatch_config_for(principal.user_id, idempotency_key=idempotency_key),
        space=ToolSpace(
            effect=ConnectedAppAccess.of(principal.scopes).effect,
            exposure=Exposure.EXTERNAL,
            app=await connected_app(principal.grant_id, principal.client_id),
        ),
    )
    if result.error is not None:
        return _error(result.error, result.approval)
    return CallToolResult(content=[TextContent(type="text", text=_capped(result))])


def _capped(result: ToolExecutionResult) -> str:
    """Return the result's text at most the output limiter's head and tail, saying when it cut any."""
    text = output_for_model(result.output, result.account)
    capped = truncate_head_tail(text)
    return capped if capped == text else f"{_TRUNCATED_NOTE}\n{capped}"


async def run_code(script: str, ctx: ToolContext) -> CallToolResult:
    """Run a bash script in a fresh GAIA sandbox, for work that takes many tool calls.

    Python in it calls the tools search_tools finds with from gaia import execute, schema; a call
    that needs the user's approval raises with the GAIA link. Pass execute an idempotency_key
    when retrying a call that changes data. Each call gets a new sandbox, deleted afterwards:
    no files persist between calls. Needs write access.
    """
    principal = _principal(ctx)
    access = ConnectedAppAccess.of(principal.scopes)
    if not access.can_write:
        return _error(_READ_ONLY_RUN_CODE, None)
    run_id = uuid.uuid4().hex
    log.set(mcp_run_code={"run_id": run_id, "grant_id": principal.grant_id})
    try:
        result = await run_script(
            user_id=principal.user_id,
            script=script,
            run_id=run_id,
            grant_id=principal.grant_id,
        )
    except InvalidScriptError as e:
        return _error(
            DispatchError(kind=DispatchErrorKind.INVALID_ARGS, detail=e.message, hint=f"{e.fix}."),
            None,
        )
    except CodeModeDisabledError as e:
        return _refusal(
            _ToolError(
                error=_RunCodeRefusal.CODE_MODE_OFF,
                detail=e.message,
                hint=f"{e.fix}. Until then, run each tool with execute.",
            )
        )
    except (RateLimitExceededException, SandboxRateLimitError) as e:
        return _refusal(_run_code_limit(e))
    if isinstance(result, ScriptTimedOut):
        return _error(
            DispatchError(
                kind=DispatchErrorKind.TIMEOUT,
                detail=f"The script was still running after {result.timeout_seconds}s and was stopped.",
                hint=(
                    "Tool calls it made before then may have run, so check before you retry. "
                    "Split long work into shorter scripts."
                ),
            ),
            None,
        )
    return _ok(RootModel[ScriptExited](result))


def _run_code_limit(e: RateLimitExceededException | SandboxRateLimitError) -> _ToolError:
    """Say which of the user's allowances stopped run_code: its own quota, sandboxes, or the cost budget."""
    if isinstance(e, SandboxRateLimitError):
        detail = f"The user has used up the sandboxes their GAIA plan allows for now ({e})."
        return _limit_reached(_RunCodeRefusal.LIMIT_REACHED, detail, None, _RUN_CODE_LIMIT_HINT)
    detail = (
        e.message
        if isinstance(e, CostBudgetExceededException)
        else "The user has used up the run_code scripts their GAIA plan allows for now."
    )
    return _limit_reached(_RunCodeRefusal.LIMIT_REACHED, detail, e.reset_time, _RUN_CODE_LIMIT_HINT)


def _limit_reached(
    error: _RunCodeRefusal | AskRefusal, detail: str, reset_time: datetime | None, hint: str
) -> _ToolError:
    """Refuse a call a spent allowance stopped; hint names its reset time as {until}."""
    until = "the allowance resets" if reset_time is None else reset_time.isoformat()
    return _ToolError(error=error, detail=detail, hint=hint.format(until=until))


_RUN_CODE_LIMIT_HINT = "Nothing ran. Until {until}, run each tool with execute."
_ASK_LIMIT_HINT = (
    "Nothing was sent to GAIA. Do not ask again until {until}; tell the user their GAIA "
    "usage limit is reached."
)


_READ_ONLY_RUN_CODE = DispatchError(
    kind=DispatchErrorKind.READ_ONLY,
    detail="run_code needs write access, and this connection may only read.",
    hint=(
        "Nothing ran. Use search_tools and execute with tools that only read, or ask the "
        "user to reconnect this app with write access."
    ),
)


async def ask_gaia(
    message: Annotated[str, Field(max_length=CHAT_MESSAGE_MAX_CHARS)],
    ctx: ToolContext,
    conversation_id: str | None = None,
    idempotency_key: Identifier | None = None,
) -> CallToolResult:
    """Ask GAIA in plain words for open-ended work: it answers as it would in its own chat.

    Returns GAIA's reply, or status pending when GAIA needs longer: then call ask_gaia_status
    with the conversation_id and seq it returned. Pass conversation_id to continue a conversation.
    Send the same idempotency_key when retrying an ask: a repeat answers the first instead of
    asking twice.
    """
    principal = _principal(ctx)
    if not ConnectedAppAccess.of(principal.scopes).can_write:
        return _error(_ASK_NEEDS_WRITE, None)
    try:
        # The message is the user's, typed into their app; the turn it starts acts as the agent.
        with analytics_context(current_analytics_context().acting_as(Actor.USER)):
            answer = await ask(
                _user(ctx),
                principal.grant_id,
                message,
                conversation_id,
                ASK_GAIA_WAIT_SECONDS,
                idempotency_key,
            )
    except RateLimitExceededException as e:
        return _refusal(
            _limit_reached(AskRefusal.USAGE_LIMIT, e.message, e.reset_time, _ASK_LIMIT_HINT)
        )
    except EffectKeyReused:
        return _error(key_reused(ASK_GAIA_TOOL_NAME), None)
    except EffectInterrupted:
        return _error(interrupted(ASK_GAIA_TOOL_NAME, Exposure.EXTERNAL), None)
    return _answered(answer)


async def ask_gaia_status(conversation_id: str, seq: int, ctx: ToolContext) -> CallToolResult:
    """Read GAIA's answer to an ask_gaia call that returned pending: its reply, pending, or why it failed."""
    principal = _principal(ctx)
    if not ConnectedAppAccess.of(principal.scopes).can_write:
        return _error(_ASK_NEEDS_WRITE, None)
    answer = await read_answer(
        principal.user_id, principal.grant_id, conversation_id, seq, ASK_GAIA_STATUS_WAIT_SECONDS
    )
    return _answered(answer)


def _principal(ctx: ToolContext) -> ConnectedAppPrincipal:
    """Return the app the auth middleware signed this request in as; it admits no /mcp call without one."""
    request = ctx.request_context.request
    principal = get_connected_app(request) if isinstance(request, Request) else None
    if principal is None:
        raise RuntimeError(  # pragma: no mutate
            "an /mcp tool ran on a request the auth middleware did not sign in"  # pragma: no mutate
        )
    return principal


def _user(ctx: ToolContext) -> AuthenticatedUser:
    """Return the user the auth middleware signed this request in as, beside its app."""
    request = ctx.request_context.request
    user = get_current_user(request) if isinstance(request, Request) else None
    if user is None:
        raise RuntimeError(  # pragma: no mutate
            "an /mcp tool ran on a request the auth middleware did not sign in"  # pragma: no mutate
        )
    return user


def _ok(payload: BaseModel) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=payload.model_dump_json())],
        structuredContent=payload.model_dump(),
    )


def _error(error: DispatchError, approval: ApprovalLink | None) -> CallToolResult:
    """Answer a refusal as a tool error naming the fix, and the approval page when one waits."""
    return _refusal(
        _ToolError(error=error.kind, detail=error.detail, hint=error.hint, approval=approval)
    )


def _refusal(payload: _ToolError) -> CallToolResult:
    return CallToolResult(
        isError=True,
        content=[TextContent(type="text", text=f"{payload.detail} {payload.hint}")],
        structuredContent=payload.model_dump(exclude_none=True),
    )


def _answered(answer: AskAnswer | AskRefusal) -> CallToolResult:
    """Answer an ask with GAIA's words as the text, and the whole answer as structured content."""
    if isinstance(answer, AskRefusal):
        detail, hint = _ASK_REFUSALS[answer]
        return _refusal(_ToolError(error=answer, detail=detail, hint=hint))
    return CallToolResult(
        content=[TextContent(type="text", text=_answer_text(answer))],
        structuredContent=answer.model_dump(),
    )


def _answer_text(answer: AskAnswer) -> str:
    if isinstance(answer, AskReplied):
        return answer.reply
    if isinstance(answer, AskPending):
        waiting = (
            "GAIA is waiting for the user to approve an action in GAIA at "
            f"{answer.approvals[0].url}."
            if answer.approvals
            else "GAIA is still working on this."
        )
        text = (
            f"{waiting} Call ask_gaia_status with conversation_id {answer.conversation_id} "
            f"and seq {answer.seq} for its answer."
        )
        return f"{text} GAIA said so far: {answer.reply}" if answer.reply else text
    return f"GAIA could not carry this out ({answer.failure}). {answer.reply}".strip()
