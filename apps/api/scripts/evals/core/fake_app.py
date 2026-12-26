"""What every pretend connected app shares.

An app is two kinds of tools. GAIA's own run as shipped, over a stand-in for the provider's REST
API. The ones Composio hosts are answered by handlers, under the names, descriptions and arguments
the model sees in production (a committed schemas file), with GAIA's hooks around them. So a case
fails or passes for the reason a user's would.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property
import inspect
import json
from pathlib import Path
from typing import TYPE_CHECKING, cast
from unittest.mock import patch

from composio.types import ToolExecutionResponse
from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ValidationError

from app.constants.hil import (
    COMPOSIO_CUSTOM_READ_TOOLS,
    COMPOSIO_TAGS_METADATA_KEY,
    MCP_READ_ONLY_HINT,
)
from app.models.integrations.composio_hooks import ComposioToolCall
from app.services.composio.hooks import hook_registry
from app.utils.callables import callable_name
from app.utils.errors import AppError

if TYPE_CHECKING:
    from app.services.composio.langchain_composio_service import ComposioClient

Arguments = dict[str, object]
Reply = dict[str, object]
#: One Composio-hosted tool: the user and the arguments in, the provider's data out.
Handler = Callable[[str, Arguments], Reply]


class RefusalError(RuntimeError):
    """The provider turned the call down; the tool reports it instead of raising."""


@dataclass(frozen=True)
class _OwnTool:
    """One of GAIA's own tools, as its author wrote it."""

    run: Callable[..., object]
    arguments: type[BaseModel]


class _Registrar:
    """Stands where the Composio client would while GAIA registers its own tools, and keeps them."""

    def __init__(self) -> None:
        self.tools = self
        self.kept: dict[str, _OwnTool] = {}

    def custom_tool(self, *, toolkit: str) -> Callable[[Callable[..., object]], object]:
        def keep(run: Callable[..., object]) -> object:
            arguments = inspect.get_annotations(run, eval_str=True)["request"]
            self.kept[f"{toolkit.upper()}_{callable_name(run)}"] = _OwnTool(run, arguments)
            return run

        return keep


class FakeApp:
    """One pretend app: the tools the model can reach, and how each is answered."""

    def __init__(
        self,
        toolkit: str,
        *,
        hosted: Mapping[str, Handler],
        schemas: Path,
        register_own: Callable[[ComposioClient], object],
    ) -> None:
        self.toolkit = toolkit
        self._hosted = hosted
        self._schemas = schemas
        self._register_own = register_own

    @cached_property
    def _own(self) -> dict[str, _OwnTool]:
        registrar = _Registrar()
        # cast: registration only ever calls the client's custom_tool decorator.
        self._register_own(cast("ComposioClient", registrar))
        return registrar.kept

    @cached_property
    def _hosted_schemas(self) -> dict[str, dict[str, object]]:
        schemas = json.loads(self._schemas.read_text())
        if schemas.keys() != self._hosted.keys():
            differ = schemas.keys() ^ self._hosted.keys()
            raise RuntimeError(f"{self._schemas.name} and the handlers differ: {differ}")
        return cast("dict[str, dict[str, object]]", schemas)

    def tool_names(self) -> list[str]:
        """Return every tool of the app the model can reach."""
        return [*self._own, *self._hosted]

    def call_hosted(self, user_id: str, name: str, arguments: Arguments) -> ToolExecutionResponse:
        """Run one Composio-hosted tool and return Composio's envelope."""
        try:
            data = self._hosted[name](user_id, arguments)
        except RefusalError as refusal:
            return {"data": {}, "successful": False, "error": str(refusal)}
        return {"data": data, "successful": True, "error": None}

    def call(self, user_id: str, name: str, arguments: Arguments) -> ToolExecutionResponse:
        """Run one tool, GAIA's own or a hosted one, without the hooks."""
        own = self._own.get(name)
        if own is None:
            return self.call_hosted(user_id, name, arguments)
        try:
            data = own.run(
                request=own.arguments.model_validate(arguments),
                execute_request=None,
                auth_credentials={"user_id": user_id},
            )
        # What a tool raises reaches the model as the call's error, never as a crashed run.
        except (ValidationError, ValueError, RuntimeError, AppError) as refusal:
            return {"data": {}, "successful": False, "error": str(refusal)}
        return {"data": cast("dict[str, object]", data), "successful": True, "error": None}

    def _run(self, user_id: str, name: str, given: Arguments) -> dict[str, object]:
        """Run a tool between GAIA's own hooks and hand back what the Composio wrapper does."""
        params = hook_registry.execute_before_hooks(name, self.toolkit, {"arguments": given})
        arguments = ComposioToolCall.model_validate(params).arguments
        response = self.call(user_id, name, arguments)
        answered = hook_registry.execute_after_hooks(name, self.toolkit, response)
        # cast: a provider's answer is a JSON object, its dates written as text.
        return cast("dict[str, object]", json.loads(json.dumps(answered, default=str)))

    def _described(self, name: str) -> tuple[str, dict[str, object]]:
        """Return the description and argument schema the model reads for name."""
        own = self._own.get(name)
        if own is not None:
            # cast: a JSON schema's keys are strings.
            arguments = cast("dict[str, object]", own.arguments.model_json_schema())
            return inspect.getdoc(own.run) or "", arguments
        schema = self._hosted_schemas[name]
        return str(schema["description"]), cast("dict[str, object]", schema["args"])

    def tool(self, name: str) -> StructuredTool:
        """Build the LangChain tool the agent is handed for name."""

        async def run(config: RunnableConfig, **given: object) -> dict[str, object]:
            metadata, configurable = config.get("metadata") or {}, config.get("configurable") or {}
            user_id = metadata.get("user_id") or configurable.get("user_id")
            if not user_id:
                raise RuntimeError(f"fake {self.toolkit}: no user_id in the run config")
            return await asyncio.to_thread(self._run, str(user_id), name, given)

        description, arguments = self._described(name)
        # As the Composio wrapper labels them: without it a read-only helper was refused the search.
        only_reads = {COMPOSIO_TAGS_METADATA_KEY: [MCP_READ_ONLY_HINT]}
        return StructuredTool.from_function(
            coroutine=run,
            name=name,
            description=description,
            args_schema=arguments,
            metadata=only_reads if name in COMPOSIO_CUSTOM_READ_TOOLS else {},
        )


# --- Which user has which app --------------------------------------------------------------------

_CONNECTED: dict[str, set[str]] = {}


def connect(user_id: str, toolkits: Iterable[str]) -> None:
    """Record the apps a case's user has connected."""
    _CONNECTED.setdefault(user_id, set()).update(toolkits)


# --- Installing them -----------------------------------------------------------------------------


def install(apps: Iterable[FakeApp]) -> None:
    """Put the pretend apps behind Composio, for the life of the process; no other app is there."""
    from app.services.composio.composio_service import ComposioService

    by_toolkit = {app.toolkit: app for app in apps}

    def owner(name: str) -> FakeApp | None:
        return next((app for app in by_toolkit.values() if name in app.tool_names()), None)

    async def toolkit(
        service: object, tool_kit: str, exclude_tools: list[str] | None = None
    ) -> list[StructuredTool]:
        del service
        app = by_toolkit.get(tool_kit.lower())
        if app is None:
            raise RuntimeError(f"the bench has no {tool_kit!r}, only {sorted(by_toolkit)}")
        return [app.tool(name) for name in app.tool_names() if name not in (exclude_tools or [])]

    def named_tool(service: object, name: str, **options: object) -> StructuredTool | None:
        del service, options
        app = owner(name)
        return app.tool(name) if app is not None else None

    async def named_tools(
        service: object, names: list[str], **options: object
    ) -> list[StructuredTool]:
        found = [named_tool(service, name, **options) for name in names]
        return [tool for tool in found if tool is not None]

    async def connections(service: object, providers: list[str], user_id: str) -> dict[str, bool]:
        del service
        return {provider: provider in _CONNECTED.get(user_id, set()) for provider in providers}

    patch.object(ComposioService, "get_tools", toolkit).start()
    patch.object(ComposioService, "get_tools_by_name", named_tools).start()
    patch.object(ComposioService, "get_tool", named_tool).start()
    patch.object(ComposioService, "check_connection_status", connections).start()
