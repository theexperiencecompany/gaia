"""ComposioLangChain class definition."""

import asyncio
from dataclasses import dataclass
from functools import lru_cache
from inspect import Parameter, Signature
import json
import keyword
import re
import types
import typing as t
from typing import override

from composio import Composio
from composio.core.models.tools import ToolExecutionResponse
from composio.core.provider import AgenticProvider, AgenticProviderExecuteFn
from composio.core.provider.base import BaseProviderConfig
from composio.types import Tool
from composio.utils.pydantic import parse_pydantic_error
from composio.utils.shared import (
    get_signature_format_from_schema_params,
    json_schema_to_model,
)
import composio_client
from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import StructuredTool as BaseStructuredTool
import pydantic

from app.config.oauth_config import get_integration_by_toolkit
from app.constants.execute import OUTPUT_SCHEMA_JSON_METADATA_KEY
from app.constants.hil import (
    COMPOSIO_CUSTOM_READ_TOOLS,
    COMPOSIO_TAGS_METADATA_KEY,
    MCP_READ_ONLY_HINT,
)
from app.constants.integrations import BUILT_COMPOSIO_TOOLS_MAX, ConnectMode, IntegrationStatus
from app.constants.log_tags import LogTag
from app.models.agent_config import RunMetadata
from app.services.composio.account_scope import account_scope
from app.services.composio.dead_account import (
    is_dead_account_error,
    message_mentions_dead_account,
)
from app.services.integrations.integration_accounts import (
    get_account_record,
    primary_account,
)
from app.services.integrations.integration_checker import request_integration_connection
from app.services.integrations.integration_expiry import expire_account
from app.utils.errors import IntegrationNotConnectedError
from shared.py.wide_events import log, log_context

# A run of characters a Python name cannot hold ("Dropbox-API-Select-User").
_NON_IDENTIFIER_RUN = re.compile(r"\W+")

# How long the tool wrapper waits on the main loop for the expiry write plus the
# connect prompt. A timeout only abandons the wait — the coroutine keeps running
# on the loop, so the expiry still lands; the agent just gets the raw error.
_RECONNECT_PROMPT_TIMEOUT_S = 10.0


class _JsonSchema(t.TypedDict, total=False):
    """The JSON-schema keys this module reads; every other key rides along untouched."""

    type: object
    properties: dict[str, "_JsonSchema"]
    required: list[str]


class UnwrappableToolError(ValueError):
    """A Composio tool whose arguments cannot all become Python parameters."""


@dataclass(frozen=True)
class _RenamedArgument:
    """A schema property renamed to a legal Python name, with the renames inside it."""

    original: str
    nested: dict[str, "_RenamedArgument"]


class _ToolCallTransport(t.TypedDict, total=False):
    """The one key the wrapper reads off a tool call's kwargs; the rest are tool arguments."""

    __runnable_config__: object


def _running_loop_or_none() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


async def _expire_and_request_reconnect(
    user_id: str,
    integration_id: str,
    integration_name: str,
    connected_account_id: str | None,
    reason: str,
) -> str:
    """Mark the account expired, then show the card that signs that account back in.

    Ordered, not concurrent: the card reads the stored status. Own wide-event
    boundary: executor threads carry none.
    """
    async with log_context("composio_tool_integration_expiry", user_id=user_id):
        await expire_account(
            user_id, integration_id, connected_account_id, trigger="tool_execution", reason=reason
        )
    # Read back rather than trusting the expiry's outcome: a repeat call on an account
    # already expired changes nothing, yet still needs that account named.
    record = await get_account_record(user_id, integration_id)
    dead = None
    if record is not None:
        dead = (
            record.find_provider_account(connected_account_id)
            if connected_account_id
            else primary_account(record)
        )
    return await request_integration_connection(
        integration_id,
        integration_name,
        user_id,
        mode=ConnectMode.RECONNECT,
        account=dead if dead is not None and dead.status == IntegrationStatus.EXPIRED else None,
    )


def _log_invocation_outcome(
    tool: str, toolkit: str | None, user_id: str | None, result: object
) -> None:
    """Record a Composio call's outcome on the wide event; never fails the call."""
    try:
        succeeded: bool | None = None
        err_preview: str | None = None
        if isinstance(result, dict):
            response: ToolExecutionResponse = t.cast(ToolExecutionResponse, result)
            succeeded = response.get("successful")
            if succeeded is False:
                err_preview = str(response.get("error"))[:200]
        log.set(
            composio_tool_invocation={
                "tool": tool,
                "toolkit": toolkit,
                "user_id": user_id,
                "successful": succeeded,
            }
        )
        # Composio also reports a dead account without raising. That
        # string match is too loose to drive a state mutation, so this
        # stays a log line — but it shares the raising path's markers.
        if err_preview is not None:
            if message_mentions_dead_account(err_preview):
                log.warning(
                    f"{LogTag.COMPOSIO} composio tool failed — likely a dead connected account",
                    tool=tool,
                    toolkit=toolkit,
                    user_id=user_id,
                    err_preview=err_preview,
                )
            else:
                log.info(
                    f"{LogTag.COMPOSIO} composio tool returned successful=False",
                    tool=tool,
                    toolkit=toolkit,
                    user_id=user_id,
                    err_preview=err_preview,
                )
    except Exception as obs_err:  # observability must not break tool
        log.debug(
            f"{LogTag.COMPOSIO} composio invocation log skipped for",
            tool=tool,
            error=str(obs_err),
            error_type=type(obs_err).__name__,
        )


def _python_name(name: str) -> str:
    """Return name as a legal Python parameter: from -> from_rs, Dropbox-API-Select-User -> Dropbox_API_Select_User."""
    if keyword.iskeyword(name):
        return f"{name}_rs"
    return _NON_IDENTIFIER_RUN.sub("_", name).strip("_")


def _substitute_python_argument_names(
    schema: _JsonSchema,
) -> tuple[_JsonSchema, dict[str, _RenamedArgument]]:
    """Rename every property that is not a legal Python name; the map reinstates the originals."""
    if "properties" not in schema:
        return schema, {}

    renames: dict[str, _RenamedArgument] = {}
    for p_name in tuple(schema["properties"]):
        p_name_clean = _python_name(p_name)
        if p_name_clean == p_name and p_name.isidentifier():
            continue
        if not p_name_clean.isidentifier() or p_name_clean in schema["properties"]:
            raise UnwrappableToolError(
                f"Composio argument {p_name!r} has no free Python name ({p_name_clean!r})"
            )

        # Unmutated: nested is only ever read as a truth value, where None and {} agree.
        nested: dict[str, _RenamedArgument] = {}  # pragma: no mutate
        p_val: _JsonSchema = schema["properties"].pop(p_name)
        if p_val.get("type") == "object":
            p_val, nested = _substitute_python_argument_names(schema=p_val)

        schema["properties"][p_name_clean] = p_val
        if p_name in schema.get("required", []):
            schema["required"] = [p_name_clean if r == p_name else r for r in schema["required"]]
        renames[p_name_clean] = _RenamedArgument(original=p_name, nested=nested)

    return schema, renames


def _reinstate_original_argument_names(
    request: dict[str, object], renames: dict[str, _RenamedArgument]
) -> dict[str, object]:
    for clean_key, renamed in renames.items():
        if clean_key not in request:
            continue

        original_value = request.pop(clean_key)
        # LangChain hands an object argument over as its args-schema model, and as None when omitted.
        if renamed.nested and original_value is not None:
            nested_request = (
                original_value.model_dump(exclude_unset=True)
                if isinstance(original_value, pydantic.BaseModel)
                else t.cast(dict[str, object], original_value)
            )
            original_value = _reinstate_original_argument_names(
                request=nested_request, renames=renamed.nested
            )
        request[renamed.original] = original_value
    return request


class ValidationFailure(t.TypedDict):
    """The failure result a tool call with invalid arguments returns instead of raising."""

    successful: bool
    error: str
    data: None


def _argument_failure(tool: object, tool_input: object) -> ValidationFailure | None:
    """Parse a run's arguments before its body; the failure result when they are invalid.

    Only the parse is checked here: a ValidationError the body raises after its
    provider call propagates as the execution error it is.
    """
    if not (isinstance(tool, BaseStructuredTool) and isinstance(tool_input, dict)):
        return None
    try:
        # The parse run performs before the body; langchain exposes no public twin.
        tool._to_args_and_kwargs(dict(tool_input), None)
    except pydantic.ValidationError as e:
        return {"successful": False, "error": parse_pydantic_error(e), "data": None}
    return None


@dataclass(frozen=True, eq=False)
class _ToolParts:
    """What a tool needs only once it is called or shown to the model."""

    args_schema: type[pydantic.BaseModel]
    func: t.Callable[..., dict[str, object]]


@dataclass(frozen=True, eq=False)
class _ToolDefinition:
    """A tool as Composio describes it, as text: Notion's 50 are 0.3 MB so, and 56 MB once built."""

    input_schema: str
    build: t.Callable[[_JsonSchema], _ToolParts]


@lru_cache(maxsize=BUILT_COMPOSIO_TOOLS_MAX)
def _built(definition: _ToolDefinition) -> _ToolParts:
    """Return the definition's parts; the least recently used are dropped, and built again when next needed."""
    return definition.build(t.cast(_JsonSchema, json.loads(definition.input_schema)))


class _SuppliesAttributes(t.Protocol):
    """Pydantic's own __getattr__, which it hides from type checkers."""

    def __getattr__(self, item: str) -> object: ...


#: The fields LangChain reads off a tool that are built on first use.
_BUILT_ON_USE = frozenset({"args_schema", "func"})


class StructuredTool(BaseStructuredTool):
    """StructuredTool that returns a structured failure instead of raising on invalid args.

    One made by described holds its definition and builds its argument model and callable when
    something first reads them: activating an app registers all its tools, and a run calls a few.
    """

    _definition: _ToolDefinition | None = pydantic.PrivateAttr(default=None)

    @classmethod
    def described(
        cls,
        definition: _ToolDefinition,
        *,
        name: str,
        description: str,
        metadata: dict[str, object],
    ) -> t.Self:
        """Return the tool without its built parts, which __getattr__ finds missing and supplies."""
        # model_construct: validation would demand the argument model now.
        tool = cls.model_construct(
            name=name, description=description, metadata=metadata, handle_tool_error=True
        )
        # Its default of None would be found before __getattr__ is asked.
        del tool.func
        tool._definition = definition
        return tool

    def __getattr__(self, item: str) -> object:
        """Supply a part that was left out until now; anything else is missing as usual."""
        if item in _BUILT_ON_USE:
            definition = self._definition
            if definition is not None:
                return getattr(_built(definition), item)
        return t.cast(_SuppliesAttributes, super()).__getattr__(item)

    @override
    def run(self, tool_input: str | dict[str, object], *args: object, **kwargs: object) -> object:
        """Run the tool, handing invalid arguments back as a failure result."""
        failure = _argument_failure(self, tool_input)
        if failure is not None:
            return failure
        run = t.cast("t.Callable[..., object]", super().run)
        return run(tool_input, *args, **kwargs)


class LangchainProvider(
    AgenticProvider[StructuredTool, list[StructuredTool]],
    name="langchain",
):
    """Composio toolset for Langchain framework."""

    runtime = "langchain"

    def __init__(self, **kwargs: t.Unpack[BaseProviderConfig]) -> None:
        super().__init__(**kwargs)
        # Wrapped tool callables are sync (executor thread) and can't await the
        # async expiry transition, so the loop they were built on is captured
        # here and dispatched via run_coroutine_threadsafe; wrap_tools tops it up if this capture missed the loop.
        self._loop: asyncio.AbstractEventLoop | None = _running_loop_or_none()

    def _handle_dead_connected_account(
        self,
        tool: str,
        toolkit: str | None,
        run_metadata: RunMetadata,
        reason: str,
    ) -> dict[str, object]:
        """Reconcile a confirmed dead connected account and ask the user to reconnect.

        Marks the integration expired (so the integrations page, the tool registry
        and the pre-flight guard all stop treating it as usable) and hands the
        agent the connect instruction plus, on UI surfaces, the connect card.
        """
        user_id = run_metadata.user_id
        integration = get_integration_by_toolkit(toolkit) if toolkit else None
        log.set(
            composio_tool_invocation={
                "tool": tool,
                "toolkit": toolkit,
                "user_id": user_id,
                "successful": False,
                "outcome": "dead_connected_account",
            }
        )
        log.warning(
            f"{LogTag.COMPOSIO} Composio tool failed on a dead connected account",
            tool=tool,
            toolkit=toolkit,
            user_id=user_id,
            integration_id=integration.id if integration else None,
            reason=reason[:200],
        )

        if integration is None:
            # A Composio toolkit with no GAIA integration behind it has no
            # connect affordance to offer — surface the failure as-is.
            return {"successful": False, "error": reason, "data": None}

        if user_id is None:
            # Trigger-option calls bind the user at get_tool(user_id=...) time, so
            # there is no user to expire and no chat stream to write to. The
            # webhook path covers this case with no dependency on chat context.
            return {"successful": False, "error": reason, "data": None}

        # This does not pause the workflows depending on the integration: that needs
        # the workflow layer, which cannot be imported from inside this wrapper. The
        # connection webhook is what pauses them, off the same dead account.
        selection = run_metadata.composio_account
        message = self._run_on_loop(
            _expire_and_request_reconnect(
                user_id,
                integration.id,
                integration.name,
                selection.connected_account_id if selection else None,
                reason,
            ),
            timeout=_RECONNECT_PROMPT_TIMEOUT_S,
        )

        return {"successful": False, "error": message or reason, "data": None}

    def _run_on_loop(
        self, coro: t.Coroutine[object, object, str | None], *, timeout: float
    ) -> str | None:
        """Await a coroutine on the captured loop from this executor thread, bounded."""
        if self._loop is None:
            coro.close()
            log.warning(f"{LogTag.COMPOSIO} No event loop captured — skipping the reconnect prompt")
            return None
        try:
            return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=timeout)
        except TimeoutError:
            log.warning(
                f"{LogTag.COMPOSIO} Timed out building the reconnect prompt", timeout_s=timeout
            )
            return None

    def _wrap_action(
        self,
        tool: str,
        description: str,
        schema_params: _JsonSchema,
        execute_tool: AgenticProviderExecuteFn,
        renames: dict[str, _RenamedArgument],
        toolkit: str | None = None,
    ) -> types.FunctionType:
        def function(**kwargs: object) -> dict[str, object]:
            """Execute the composio action for this tool call."""

            call: _ToolCallTransport = t.cast(_ToolCallTransport, kwargs)
            # 'or {}' handles being called directly without LangChain (no config).
            runnable_config = call.get("__runnable_config__") or {}
            metadata: object = {}
            if isinstance(runnable_config, dict):
                config: RunnableConfig = t.cast(RunnableConfig, runnable_config)
                metadata = config.get("metadata", {})
            # user_id is None for trigger-option calls, which bind the user at
            # get_tool(user_id=...) time; the before-execute hook resolves it then.
            run_metadata = RunMetadata.model_validate(
                metadata if isinstance(metadata, dict) else {}
            )
            user_id = run_metadata.user_id

            kwargs = _reinstate_original_argument_names(request=kwargs, renames=renames)

            kwargs["__runnable_config__"] = {"metadata": metadata}

            try:
                with account_scope(run_metadata.composio_account):
                    result = execute_tool(tool, kwargs)
            except composio_client.NotFoundError as e:
                # Only the dead-connected-account 404 is recoverable here. Any
                # other 404 — and every timeout, 5xx and genuine bug — must stay
                # loud so it still reaches Sentry.
                if not is_dead_account_error(e):
                    raise
                return self._handle_dead_connected_account(tool, toolkit, run_metadata, str(e))
            except IntegrationNotConnectedError as e:
                # Nothing usable was connected: invoke_tool shows the connect card and
                # blocks the integration for the run. A grant that died here is expired first.
                if not e.grant_died:
                    raise
                return self._handle_dead_connected_account(tool, toolkit, run_metadata, str(e))

            _log_invocation_outcome(tool, toolkit, user_id, result)
            return t.cast(dict[str, object], result)

        parameters = get_signature_format_from_schema_params(
            schema_params=t.cast(dict[str, object], schema_params)
        )

        parameters.append(
            Parameter(
                "__runnable_config__",
                kind=Parameter.KEYWORD_ONLY,
                default={},
                annotation=RunnableConfig,
            )
        )

        action_func = types.FunctionType(
            function.__code__,
            globals=globals(),
            name=tool,
            closure=function.__closure__,
        )
        # typeshed does not declare __signature__ on FunctionType, but inspect.signature()
        # honours it at runtime — that is how the tool's schema is advertised to LangChain.
        action_func.__dict__["__signature__"] = Signature(parameters=parameters)
        action_func.__doc__ = description

        # Create __annotations__ only for __runnable_config__
        action_func.__annotations__ = {"__runnable_config__": RunnableConfig}

        return action_func

    @override
    def wrap_tool(self, tool: Tool, execute_tool: AgenticProviderExecuteFn) -> StructuredTool:
        """Describe a single Composio tool as a LangChain StructuredTool, built when first used."""
        # Second chance at the loop capture: the provider singleton may have been
        # built off-loop by whichever caller hit the lazy provider first, but tools
        # are fetched per request from the running loop.
        if self._loop is None:
            self._loop = _running_loop_or_none()

        schema_params, renames = _substitute_python_argument_names(
            schema=t.cast(_JsonSchema, tool.input_parameters)
        )

        tags = [MCP_READ_ONLY_HINT] if tool.slug in COMPOSIO_CUSTOM_READ_TOOLS else list(tool.tags)
        metadata: dict[str, object] = {COMPOSIO_TAGS_METADATA_KEY: tags}
        # The provider's output schema feeds the Returns section of the execute
        # schema docs (schema_docs.py). A shapeless schema (no properties)
        # documents nothing, so it must not render a Returns section at all.
        output_parameters: _JsonSchema = t.cast(_JsonSchema, tool.output_parameters)
        if output_parameters.get("properties"):
            metadata[OUTPUT_SCHEMA_JSON_METADATA_KEY] = json.dumps(output_parameters)

        slug, description, toolkit = tool.slug, tool.description, tool.toolkit.slug

        def build(schema: _JsonSchema) -> _ToolParts:
            return _ToolParts(
                args_schema=json_schema_to_model(
                    json_schema=t.cast(dict[str, object], schema), skip_default=self.skip_default
                ),
                func=self._wrap_action(
                    tool=slug,
                    description=description,
                    schema_params=schema,
                    execute_tool=execute_tool,
                    renames=renames,
                    toolkit=toolkit,
                ),
            )

        return StructuredTool.described(
            _ToolDefinition(json.dumps(schema_params), build),
            name=slug,
            description=description.strip(),
            metadata=metadata,
        )

    @override
    def wrap_tools(
        self,
        tools: t.Sequence[Tool],
        execute_tool: AgenticProviderExecuteFn,
    ) -> list[StructuredTool]:
        """Get composio tools wrapped as Langchain StructuredTool objects; one that cannot be is left out, loudly."""
        wrapped: list[StructuredTool] = []
        for tool in tools:
            try:
                wrapped.append(self.wrap_tool(tool=tool, execute_tool=execute_tool))
            except UnwrappableToolError as exc:
                log.error(
                    f"{LogTag.COMPOSIO} Composio tool left out of its toolkit: it cannot be wrapped",
                    tool_slug=tool.slug,
                    toolkit=tool.toolkit.slug,
                    reason=str(exc),
                    error_type=type(exc).__name__,
                )
        return wrapped


#: The Composio SDK client as GAIA builds it, on the provider above.
ComposioClient = Composio[StructuredTool, list[StructuredTool]]
