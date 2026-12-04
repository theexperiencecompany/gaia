"""Drive one blocking spawn_subagent call through the executor's real spawner and spawn graph.

Real: the executor middleware stack's SubagentMiddleware and the spawn middleware it builds
for the child, the compiled spawn graph, the subagent runner, summarization, compaction and
the loop guard. Replaced: the model (a ScriptedWorker), the tools, and the context, store,
checkpointer, workspace and HIL-preference seams.
"""

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import (
    BaseChatModel,
    LanguageModelInput,
    LanguageModelLike,
    ModelProfile,
)
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.messages.ai import UsageMetadata
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable, RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.state import CompiledStateGraph
from pydantic import Field, PrivateAttr

from app.agents.context.assemble import AssembledContext
from app.agents.core.subagents.spawn_agent import get_spawn_graph
from app.agents.middleware.factory import SubagentStackOptions, create_executor_middleware
from app.agents.middleware.subagent import SubagentMiddleware
from app.agents.tools.core.tool_runtime_config import ToolRuntimeConfig
from app.constants.general import FINISH_TASK_NAME
from app.models.agent_models import AnyAgentMiddleware

#: What the step-cap wrap-up notice says; a model shown it answers at once, as on Dec 3.
WRAP_UP_MARKER = "almost out of steps"
#: The compaction digest's prompt, which the worker answers with a canned digest.
_DIGEST_MARKER = "Output to digest:"

Turn = list[dict[str, Any]] | str


@dataclass
class WorkerLog:
    """What a ScriptedWorker was asked: its worker requests' sizes, its folds, digests and reports."""

    request_tokens: list[int] = field(default_factory=list)
    toolless_calls: int = 0
    #: How many worker requests had been made when each fold ran.
    fold_points: list[int] = field(default_factory=list)
    digests: int = 0
    saw_wrap_up: bool = False
    turns: int = 0


class ScriptedWorker(BaseChatModel):
    """A spawn's model: next_turn() scripts each tool-bound call; folds and digests get canned text.

    Streams its reply, as the real model does under LangGraph's messages mode, so the
    runner reads a text reply as it reads a real one. A call made with no tools bound
    is a report call: it answers with report().
    """

    profile: ModelProfile | None = Field(default=ModelProfile(max_input_tokens=272_000))
    _log: WorkerLog = PrivateAttr(default_factory=WorkerLog)

    @property
    def log(self) -> WorkerLog:
        return self._log

    @property
    def _llm_type(self) -> str:
        return "scripted-worker"

    def next_turn(self) -> Turn:
        raise NotImplementedError

    def report(self) -> str:
        raise NotImplementedError

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        del tool_choice, kwargs
        return self.bind(tools_bound=bool(tools))

    def _reply(self, messages: list[BaseMessage], *, tools_bound: bool) -> AIMessage:
        log = self._log
        if not isinstance(messages[0], SystemMessage):
            log.fold_points.append(len(log.request_tokens))
            return AIMessage(content="Summary: the earlier turns did their part of the task.")
        if _DIGEST_MARKER in str(messages[-1].content):
            log.digests += 1
            return AIMessage(content="Digest: the saved output holds the fetched records.")
        request_tokens = count_tokens_approximately(messages)
        log.request_tokens.append(request_tokens)
        reply = self._worker_reply(messages, tools_bound=tools_bound)
        # The whole request, as a provider reports it: prompt slots and brief included.
        usage: UsageMetadata = {
            "input_tokens": request_tokens,
            "output_tokens": 0,
            "total_tokens": request_tokens,
        }
        reply.usage_metadata = usage
        reply.response_metadata = {"model_provider": self._get_ls_params().get("ls_provider")}
        return reply

    def _worker_reply(self, messages: list[BaseMessage], *, tools_bound: bool) -> AIMessage:
        """Return the worker's answer to one request: a report, or the scripted turn."""
        log = self._log
        if not tools_bound:
            log.toolless_calls += 1
            return AIMessage(content=self.report())
        if any(WRAP_UP_MARKER in str(m.content) for m in messages[-2:]):
            log.saw_wrap_up = True
            return AIMessage(content=self.report())
        turn = self.next_turn()
        log.turns += 1
        if isinstance(turn, str):
            return AIMessage(content=turn)
        return AIMessage(
            content="",
            tool_calls=[{**call, "id": f"t{log.turns}-{index}"} for index, call in enumerate(turn)],
        )

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        del stop, run_manager
        reply = self._reply(messages, tools_bound=bool(kwargs.get("tools_bound")))
        return ChatResult(generations=[ChatGeneration(message=reply)])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        del stop
        reply = self._reply(messages, tools_bound=bool(kwargs.get("tools_bound")))
        chunk = ChatGenerationChunk(
            message=AIMessageChunk(
                content=reply.content,
                tool_calls=reply.tool_calls,
                usage_metadata=reply.usage_metadata,
                response_metadata=reply.response_metadata,
            )
        )
        if run_manager is not None:
            await run_manager.on_llm_new_token(chunk.text, chunk=chunk)
        yield chunk


def finish(result: str) -> list[dict[str, Any]]:
    return [{"name": FINISH_TASK_NAME, "args": {"result": result}}]


@dataclass
class SpawnRun:
    """What one spawn produced: the spawn tool's result and the spawn thread's tool results."""

    result: str
    tool_messages: list[ToolMessage]
    spilled_paths: list[str] = field(default_factory=list)


async def run_spawn(
    llm: ScriptedWorker,
    tools: Sequence[BaseTool],
    task: str,
    *,
    execution_mode: str = "background",
    context_tokens: int = 0,
) -> SpawnRun:
    """Run one blocking spawn of task on the executor's real spawner; return what it produced.

    context_tokens pads the spawn's stable context, standing in for prod's fixed prefix.
    """
    saver = InMemorySaver()
    registry = {t.name: t for t in tools}
    holder: dict[str, CompiledStateGraph] = {}
    spilled: list[str] = []

    async def provider(
        llm: LanguageModelLike,
        registry: Mapping[str, BaseTool],
        excluded_tool_names: set[str],
        tool_space: str,
        runtime: ToolRuntimeConfig,
        middleware_factory: Callable[[], Sequence[AnyAgentMiddleware]],
    ) -> CompiledStateGraph:
        graph = await get_spawn_graph(
            llm=llm,
            registry=registry,
            excluded_tool_names=excluded_tool_names,
            tool_space=tool_space,
            runtime=runtime,
            middleware_factory=middleware_factory,
        )
        holder["graph"] = graph
        return graph

    async def write_session_file(
        *, user_id: str, conversation_id: str, relative_path: str, content: str
    ) -> tuple[None, str]:
        del user_id, conversation_id, content
        path = f"/workspace/{relative_path}"
        spilled.append(path)
        return None, path

    stack = create_executor_middleware(
        chat_llm=llm,
        subagent=SubagentStackOptions(
            tool_runtime_config=ToolRuntimeConfig(
                initial_tool_names=[*registry, FINISH_TASK_NAME],
                enable_retrieve_tools=False,
                include_subagents_in_retrieve=False,
            ),
        ),
    )
    spawner = next(mw for mw in stack if isinstance(mw, SubagentMiddleware))
    spawner.set_tools(registry=registry)
    spawner.set_spawn_graph_provider(provider)

    conv = "long-run-conv"
    config: RunnableConfig = {
        "configurable": {
            "thread_id": f"executor_{conv}",
            "conversation_id": conv,
            "user_id": "65f1a2b3c4d5e6f7a8b9c0d1",
            "email": "runner@test.local",
            "user_name": "Runner",
            "stream_id": "stream-long-run",
            "execution_mode": execution_mode,
        }
    }
    spawn = spawner.tools[0]
    assert isinstance(spawn, StructuredTool) and spawn.coroutine is not None
    with (
        patch(
            "app.agents.core.subagents.subagent_runner.assemble_context",
            AsyncMock(
                return_value=AssembledContext(
                    stable=SystemMessage(
                        content="ctx" + "c" * (4 * context_tokens),
                        additional_kwargs={"dynamic_context": True},
                    ),
                    volatile=None,
                )
            ),
        ),
        patch(
            "app.agents.core.subagents.spawn_agent.get_tools_store", AsyncMock(return_value=None)
        ),
        patch(
            "app.agents.core.subagents.spawn_agent.get_checkpointer_manager",
            AsyncMock(return_value=SimpleNamespace(get_checkpointer=lambda: saver)),
        ),
        patch(
            "app.utils.agent_utils.get_tool_registry",
            AsyncMock(return_value=SimpleNamespace(get_category_of_tool=lambda _name: "gmail")),
        ),
        patch("app.services.hil.preferences.user_repository.get", AsyncMock(return_value=None)),
        patch(
            "app.services.hil.classification.get_tool_registry",
            AsyncMock(return_value=SimpleNamespace(is_tool_destructive=lambda _name: False)),
        ),
        patch("app.agents.middleware.compaction.write_session_file", write_session_file),
        patch("app.agents.middleware.summarization.write_session_file", write_session_file),
    ):
        command = await spawn.coroutine(
            task=task,
            tool_call_id="tc-long-run",
            selected_tool_ids=[],
            config=config,
            background=False,
        )
        snapshot = await holder["graph"].aget_state(
            {"configurable": {"thread_id": f"spawn_{conv}_tc-long-run"}}
        )
    messages: list[BaseMessage] = snapshot.values.get("messages", [])
    tool_result = command.update["messages"][0]
    return SpawnRun(
        result=str(tool_result.content),
        tool_messages=[m for m in messages if isinstance(m, ToolMessage)],
        spilled_paths=spilled,
    )
