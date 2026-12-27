"""The LLM-facing execute proxy tool."""

from collections.abc import Mapping
import json
from typing import Annotated

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, InjectedToolCallId, tool
from pydantic import BeforeValidator

from app.agents.tools.execute.dispatch import ToolSpace, dispatch_tool
from app.agents.tools.execute.effect import run_effect
from app.agents.tools.execute.exposure import ASK_GRANT_ENDED
from app.constants.execute import RAN_AS_ACCOUNT_KEY
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.execute_models import AllowedEffect, DispatchError, Exposure
from app.services.connected_apps.access import live_ask_grant
from app.services.connected_apps.clients import connected_app
from app.utils.json_args import decode_json_container
from shared.py.analytics.catalog.properties import Identifier


def output_for_model(output: object, account: str | None) -> str:
    """Serialise a tool result for the model, naming the account it ran as when there are several.

    A dict keeps its top-level keys, so the account joins them.
    """
    if account is None:
        return output if isinstance(output, str) else json.dumps(output, default=str)
    if isinstance(output, dict):
        return json.dumps({RAN_AS_ACCOUNT_KEY: account, **output}, default=str)
    if isinstance(output, str):
        return f"{RAN_AS_ACCOUNT_KEY}: {account}\n{output}"
    return json.dumps({RAN_AS_ACCOUNT_KEY: account, "result": output}, default=str)


def build_execute_tool(scoped_tools: Mapping[str, BaseTool] | None = None) -> BaseTool:
    """The execute proxy, optionally confined to one agent's tool space.

    ``scoped_tools`` is a subagent's live tool dict — read at call time, so it
    reflects the whole dict however late a tool was added to it. Pass it and a
    registered tool outside that dict is refused, exactly as ``retrieve_tools``
    refuses to bind one; the executor passes nothing, because its space is the
    registry. Without this the proxy resolved every name globally and a Gmail
    subagent could run Slack's tools, leaving the retrieve_tools guard
    decorative for every integration tool.
    """

    @tool
    async def execute(
        config: RunnableConfig,
        tool_call_id: Annotated[str, InjectedToolCallId],
        task_description: Annotated[
            str,
            "Short user-facing action line for UI card (e.g. 'Archiving 3 emails').",
        ],
        # Identifier-typed: a name analytics cannot carry fails the args schema before dispatch.
        tool_name: Annotated[
            Identifier,
            "Exact integration tool name (e.g. 'GMAIL_SEND_EMAIL').",
        ],
        # Models often JSON-encode this object; the decode keeps the schema an object.
        data: Annotated[
            dict[str, object],
            BeforeValidator(decode_json_container),
            "Tool args matching schema ({} if none).",
        ],
        account: Annotated[
            str | None,
            "Only when activation listed multiple connected accounts (e.g. 'work@acme.com'); else omit.",
        ] = None,
        amends: Annotated[
            str | None,
            "Only when amending a prior approval: its id (e.g. 'ap_1a2b3c4d5e'); else omit.",
        ] = None,
    ) -> str:
        """Run an integration tool (Gmail, GitHub, Notion, MCP, ...) by name.

        Call directly whenever you have seen its args in an opened app's docs or tool list (skip loading).
        Otherwise find it via retrieve_tools. On unknown_tool/invalid_args, fix per error and retry once; never retry identically.
        """
        # task_description labels the card and amends links the approval; the gate reads both.
        del task_description, amends
        configurable: AgentConfigurable = agent_configurable(config)
        space = await build_tool_space(configurable, scoped_tools)
        if space is None:
            return _error_for_model(ASK_GRANT_ENDED)
        result = await dispatch_tool(
            user_id=configurable.get("user_id"),
            tool_name=tool_name,
            data=data,
            config={
                **config,
                "configurable": {**config["configurable"], "execute_call_id": tool_call_id},
            },
            account=account,
            space=space,
        )
        if result.error is not None:
            return _error_for_model(result.error)
        return output_for_model(result.output, result.account)

    return execute


async def build_tool_space(
    configurable: AgentConfigurable,
    scoped_tools: Mapping[str, BaseTool] | None,
    *,
    force_read_only: bool = False,
    enforce_hil_policy: bool = False,
) -> ToolSpace | None:
    """Return the run's space: GAIA's own, or in an app's ask the app's; None once that app's grant ended."""
    effect = AllowedEffect.READ_ONLY if force_read_only else run_effect(configurable)
    tool_names = None if scoped_tools is None else set(scoped_tools)
    grant_id = configurable.get("connected_app_grant_id")
    if not grant_id:
        return ToolSpace(
            effect=effect,
            exposure=Exposure.INTERNAL,
            tool_names=tool_names,
            enforce_hil_policy=enforce_hil_policy,
        )
    grant = await live_ask_grant(grant_id, configurable.get("user_id"))
    if grant is None:
        return None
    return ToolSpace(
        effect=effect,
        exposure=Exposure.EXTERNAL,
        tool_names=tool_names,
        app=await connected_app(grant.id, grant.client_id),
        enforce_hil_policy=enforce_hil_policy,
    )


_tool_space = build_tool_space


def _error_for_model(error: DispatchError) -> str:
    return json.dumps(
        {"ok": False, "error": error.kind, "detail": error.detail, "next": error.hint}
    )


# The unscoped proxy the global registry publishes — the executor's space is the
# whole registry, so it needs no confinement.
execute = build_execute_tool()
