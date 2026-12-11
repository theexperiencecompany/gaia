"""E2E tests: workflow execution, plus the agent-graph lifecycle it runs on.

Sibling: tests/integration/test_workflow_execution.py covers the workflow service layer in
isolation with mocked I/O; this file drives the real compiled agent graphs end to end.

Real: execute_workflow_by_id / execute_workflow_as_chat in app.workers.tasks.workflow_tasks (the
entry point a workflow fire goes through) over app.services.workflow.execution_service -- a step
that fails partway must surface as a failed execution record naming the failing step plus a user
notification, never a silent success; build_comms_graph / build_executor_graph compiled with the
real middleware stack, whose hooks run and whose tools are bound; the todos and selected_tool_ids
channels of the GAIA State; MemorySaver accumulating state across turns; and thread isolation,
where separate thread_ids keep independent state. Doubled at I/O edges only: the LLM, the store
(InMemoryStore), the checkpointer (MemorySaver), Mongo repositories, the Redis-backed scheduler
and notification delivery.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from bson import ObjectId
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool as lc_tool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.store.memory import InMemoryStore
import pytest

from app.agents.core.graph_builder.build_graph import (
    EXECUTOR_INITIAL_TOOL_IDS,
    build_comms_graph,
    build_executor_graph,
)
from app.agents.middleware.accounting import LLMAccountingMiddleware
from app.agents.tools.todo_tools import TODO_TOOL_NAMES
from app.api.v1.middleware import tiered_rate_limiter
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.playbooks import playbook_repository
from app.db.repositories.users import user_repository
from app.db.repositories.workflow_executions import workflow_executions_repository
from app.db.repositories.workflows import workflow_repository
from app.models.conversation_log_models import (
    Reply,
    ReplySettled,
    WorkFinished,
    WorkflowFired,
    WorkOutcome,
)
from app.models.notification.details_models import WorkflowFailedNotification
from app.models.notification.notification_models import (
    NotificationRecord,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
)
from app.models.user_activity_models import UserActivityDates
from app.models.user_models import UserDocument
from app.models.workflow_execution_models import (
    RecordedCall,
    WorkflowExecutionDocument,
    WorkflowExecutionUpdate,
)
from app.models.workflow_models import (
    TriggerConfig,
    TriggerType,
    Workflow,
    WorkflowStep,
)
from app.override.langgraph_bigtool.utils import _replace_todos, dedupe_str_list
from app.services.conversation.outcome import EntryOutcome
from app.services.delivery.chat_channel import InApp
from app.services.notification.orchestrator import Notified
from app.services.workflow.execution_service import WorkflowTurnFailed
from app.services.workflow.scheduler import WorkflowScheduler
from app.workers.tasks import workflow_tasks
from app.workers.tasks.workflow_tasks import execute_workflow_by_id
from shared.py.conversation_wire import ReplyOutcome
from tests.e2e._harness.graph_run import asked
from tests.e2e.conftest import build_gaia_test_graph
from tests.helpers import BindableToolsFakeModel, users_get
from tests.unit.services.conversation.log_helpers import EMPTY


@pytest.mark.e2e
class TestWorkflowExecution:
    """E2E tests for GAIA graph lifecycle and state schema correctness."""

    async def test_todos_channel_uses_replace_reducer(self):
        """The 'todos' channel's _replace_todos reducer must use last-write-wins semantics."""
        first_todos = ["Buy milk", "Call dentist"]
        second_todos = ["Submit report"]

        result = _replace_todos(first_todos, second_todos)

        assert result == second_todos, (
            "_replace_todos must return the right-hand (newest) list, "
            "not the left-hand one or a merge of both."
        )
        assert "Buy milk" not in result, "Previous todos must be fully replaced, not merged."

    def test_selected_tool_ids_channel_deduplicates(self):
        """dedupe_str_list must remove duplicate tool IDs while preserving first-seen order."""
        ids_with_duplicates = ["tool_a", "tool_b", "tool_a", "tool_c", "tool_b"]

        result = dedupe_str_list(ids_with_duplicates)

        assert result == ["tool_a", "tool_b", "tool_c"], (
            "dedupe_str_list must remove duplicates while preserving first-seen order."
        )
        assert len(result) == 3

    async def test_compiled_graph_returns_gaia_state_on_invoke(
        self, thread_config, in_memory_store, memory_saver
    ):
        """A compiled GAIA graph must return state with the 'todos' and 'selected_tool_ids' channels."""
        fake_llm = BindableToolsFakeModel(responses=[AIMessage(content="Workflow complete.")])

        graph = build_gaia_test_graph(
            fake_llm=fake_llm,
            tool_registry={},
            checkpointer=memory_saver,
            store=in_memory_store,
        )

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="Run the workflow")]},
            config=thread_config,
        )

        assert "messages" in result
        assert "todos" in result, (
            "Graph result must include 'todos' (GAIA State channel). "
            "This confirms the graph uses GAIA State, not generic MessagesState."
        )
        assert "selected_tool_ids" in result, (
            "Graph result must include 'selected_tool_ids' (GAIA bigtool State channel)."
        )

    async def test_checkpointing_accumulates_messages_across_turns(
        self, in_memory_store, memory_saver
    ):
        """MemorySaver checkpointing must accumulate GAIA State messages across turns on one thread_id."""
        fake_llm = BindableToolsFakeModel(
            responses=[
                AIMessage(content="Response to first message."),
                AIMessage(content="Response to second message."),
            ]
        )

        graph = build_gaia_test_graph(
            fake_llm=fake_llm,
            tool_registry={},
            checkpointer=memory_saver,
            store=in_memory_store,
        )

        thread_id = str(uuid4())
        user_id = str(uuid4())
        config = {"configurable": {"thread_id": thread_id, "user_id": user_id}}

        # First invocation
        await graph.ainvoke(
            {"messages": [HumanMessage(content="First message")]},
            config=config,
        )

        # Second invocation on the SAME thread
        await graph.ainvoke(
            {"messages": [HumanMessage(content="Second message")]},
            config=config,
        )

        state_snapshot = await graph.aget_state(config)
        accumulated = state_snapshot.values["messages"]

        # Should have: HumanMessage1, AIMessage1, HumanMessage2, AIMessage2
        assert len(accumulated) == 4, (
            f"Expected 4 accumulated messages after 2 turns, got {len(accumulated)}. "
            "MemorySaver checkpointing must accumulate state across turns."
        )

        # Assert on specific message content to prove both turns were persisted
        contents = [m.content for m in accumulated]
        assert "First message" in contents, (
            "Turn-1 HumanMessage must be present in the accumulated checkpoint."
        )
        assert "Second message" in contents, (
            "Turn-2 HumanMessage must be present in the accumulated checkpoint."
        )
        assert "Response to first message." in contents, (
            "Turn-1 AIMessage must be present in the accumulated checkpoint."
        )
        assert "Response to second message." in contents, (
            "Turn-2 AIMessage must be present in the accumulated checkpoint."
        )

    async def test_different_thread_ids_have_independent_state(self, in_memory_store):
        """Separate thread_ids must not share state (thread isolation), mirroring concurrent users."""
        checkpointer = MemorySaver()

        # Unique sentinel phrases that cannot appear in each other's thread
        sentinel_a = f"SENTINEL-ALPHA-{uuid4().hex}"
        sentinel_b = f"SENTINEL-BETA-{uuid4().hex}"

        fake_llm_a = BindableToolsFakeModel(
            responses=[AIMessage(content=f"Acknowledged: {sentinel_a}")]
        )
        fake_llm_b = BindableToolsFakeModel(
            responses=[AIMessage(content=f"Acknowledged: {sentinel_b}")]
        )

        graph_a = build_gaia_test_graph(
            fake_llm=fake_llm_a,
            tool_registry={},
            checkpointer=checkpointer,
            store=in_memory_store,
        )
        graph_b = build_gaia_test_graph(
            fake_llm=fake_llm_b,
            tool_registry={},
            checkpointer=checkpointer,
            store=in_memory_store,
        )

        config_a = {"configurable": {"thread_id": "thread-alpha", "user_id": str(uuid4())}}
        config_b = {"configurable": {"thread_id": "thread-beta", "user_id": str(uuid4())}}

        await graph_a.ainvoke(
            {"messages": [HumanMessage(content=f"Message for alpha: {sentinel_a}")]},
            config=config_a,
        )
        await graph_b.ainvoke(
            {"messages": [HumanMessage(content=f"Message for beta: {sentinel_b}")]},
            config=config_b,
        )

        state_a = await graph_a.aget_state(config_a)
        state_b = await graph_b.aget_state(config_b)

        all_content_a = " ".join(m.content for m in state_a.values["messages"])
        all_content_b = " ".join(m.content for m in state_b.values["messages"])

        assert sentinel_a in all_content_a, (
            f"Thread A must contain its own sentinel phrase. Got: {all_content_a!r}"
        )
        assert sentinel_b not in all_content_a, (
            f"Thread A must NOT contain thread B's sentinel. Got: {all_content_a!r}"
        )
        assert sentinel_b in all_content_b, (
            f"Thread B must contain its own sentinel phrase. Got: {all_content_b!r}"
        )
        assert sentinel_a not in all_content_b, (
            f"Thread B must NOT contain thread A's sentinel. Got: {all_content_b!r}"
        )

    async def test_comms_graph_runs_its_real_middleware_stack(self):
        """build_comms_graph must wire the REAL, unmocked comms middleware, and it must run."""

        fake_llm = BindableToolsFakeModel(responses=[AIMessage(content="Comms agent response.")])

        async def _noop_hook(state, config, store):  # NOSONAR — LangGraph hook interface
            return state

        agents_that_ran_middleware: list[str] = []
        real_aafter_model = LLMAccountingMiddleware.aafter_model

        async def _spy_aafter_model(self, *args, **kwargs):
            agents_that_ran_middleware.append(self.agent_name)
            return await real_aafter_model(self, *args, **kwargs)

        with (
            patch(
                "app.agents.core.graph_builder.build_graph.get_catalog_store",
                new_callable=AsyncMock,
                return_value=InMemoryStore(),
            ),
            patch(
                "app.agents.core.graph_builder.build_graph.get_checkpointer_manager",
                new_callable=AsyncMock,
                return_value=MagicMock(),
            ),
            patch(
                "app.agents.core.graph_builder.build_graph.follow_up_actions_node",
                new=_noop_hook,
            ),
            patch("app.agents.core.graph_builder.build_graph.memory_node", new=_noop_hook),
            patch.object(LLMAccountingMiddleware, "aafter_model", _spy_aafter_model),
        ):
            async with build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True) as graph:
                result = await graph.ainvoke(
                    {"messages": [HumanMessage(content="Hello from comms graph test")]},
                    config={
                        "configurable": {
                            "thread_id": str(uuid4()),
                            "user_id": str(uuid4()),
                        }
                    },
                )

        assert "messages" in result, "Comms graph result must contain 'messages' key"
        assert agents_that_ran_middleware == ["comms_agent"], (
            "The real comms middleware stack must run exactly once for a one-turn "
            f"comms invocation. Middleware runs observed: {agents_that_ran_middleware!r}"
        )

    async def test_comms_graph_binds_its_memory_tools(self):
        """The comms agent's memory tools (search_memory) must be bound, not rejected as unbound."""

        fake_llm = BindableToolsFakeModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "search_memory", "args": {"query": "birthday"}, "id": "call-1"}
                    ],
                ),
                AIMessage(content="Nothing found."),
            ]
        )

        async def _noop_hook(state, config, store):  # NOSONAR — LangGraph hook interface
            return state

        with (
            patch(
                "app.agents.core.graph_builder.build_graph.get_catalog_store",
                new_callable=AsyncMock,
                return_value=InMemoryStore(),
            ),
            patch(
                "app.agents.core.graph_builder.build_graph.get_checkpointer_manager",
                new_callable=AsyncMock,
                return_value=MagicMock(),
            ),
            patch(
                "app.agents.core.graph_builder.build_graph.follow_up_actions_node",
                new=_noop_hook,
            ),
            patch("app.agents.core.graph_builder.build_graph.memory_node", new=_noop_hook),
        ):
            async with build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True) as graph:
                result = await graph.ainvoke(
                    {"messages": [HumanMessage(content="What did I say about birthdays?")]},
                    config={
                        "configurable": {
                            "thread_id": str(uuid4()),
                            "user_id": str(uuid4()),
                        }
                    },
                )

        tool_messages = [
            m
            for m in result["messages"]
            if isinstance(m, ToolMessage) and m.name == "search_memory"
        ]
        assert tool_messages, "search_memory must produce a ToolMessage — the comms graph ran it"
        assert "is not bound" not in tool_messages[0].text, (
            "search_memory must be bound on the comms agent, but reject_unbound_tools "
            f"rejected it: {tool_messages[0].text!r}"
        )

    async def test_executor_graph_binds_the_real_subagent_middleware_tool(self):
        """Build_executor_graph must wire the REAL executor middleware stack."""
        fake_llm = BindableToolsFakeModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "spawn_subagent",
                            "args": {"task": "summarize the inbox"},
                            "id": "call-1",
                        }
                    ],
                ),
                AIMessage(content="", tool_calls=[asked("Executor agent response.")]),
            ]
        )

        def _make_stub(name: str):
            async def _stub(query: str = "") -> str:
                return f"stub:{name}"

            _stub.__name__ = name
            _stub.__doc__ = f"Stub for {name}."
            return lc_tool(_stub)

        # Stub every tool the graph binds up front, so the mock registry always
        # satisfies what build_executor_graph expects.
        injected_by_graph = {"handoff"} | TODO_TOOL_NAMES
        tool_dict = {
            tid: _make_stub(tid)
            for tid in EXECUTOR_INITIAL_TOOL_IDS
            if tid not in injected_by_graph
        }

        mock_registry = MagicMock()
        mock_registry.get_tool_dict.return_value = tool_dict

        async def _fake_retrieve_tools(store, config, query=None, exact_tool_names=None):
            """Minimal stub with proper signature for StructuredTool.from_function."""
            return {"tools_to_bind": [], "response": []}

        with (
            patch(
                "app.agents.core.graph_builder.build_graph.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.agents.core.graph_builder.build_graph.get_catalog_store",
                new_callable=AsyncMock,
                return_value=InMemoryStore(),
            ),
            patch(
                "app.agents.core.graph_builder.build_graph.get_retrieve_tools_function",
                return_value=_fake_retrieve_tools,
            ),
            patch(
                "app.agents.core.graph_builder.build_graph.get_checkpointer_manager",
                new_callable=AsyncMock,
                return_value=MagicMock(),
            ),
            # The run ends asking, which needs no work: its two writes stay off Mongo.
            patch(
                "app.agents.tools.ask_user_tool.ask_question",
                new_callable=AsyncMock,
                return_value="conversation-1",
            ),
            patch("app.agents.tools.ask_user_tool.notify_question_pending", new_callable=AsyncMock),
        ):
            async with build_executor_graph(
                chat_llm=fake_llm, in_memory_checkpointer=True
            ) as graph:
                result = await graph.ainvoke(
                    {"messages": [HumanMessage(content="Hello from executor graph test")]},
                    config={
                        "configurable": {
                            "thread_id": str(uuid4()),
                            "user_id": str(uuid4()),
                        }
                    },
                )

        assert "messages" in result, "Executor graph result must contain 'messages' key"
        spawn_results = [
            m
            for m in result["messages"]
            if isinstance(m, ToolMessage) and m.name == "spawn_subagent"
        ]
        assert spawn_results, (
            "spawn_subagent must produce a ToolMessage — the executor graph must route "
            "the call to the SubagentMiddleware tool."
        )
        assert "is not bound" not in spawn_results[0].text, (
            "spawn_subagent must be bound via the real SubagentMiddleware, but "
            f"reject_unbound_tools rejected it: {spawn_results[0].text!r}"
        )


class _InMemoryExecutionRecords:
    """Stand-in for the Mongo side of workflow_executions_repository.

    Only the three base CRUD primitives are replaced, so the repository's own
    complete() (status/duration/error-message assembly) and both execution
    service functions still run for real.
    """

    def __init__(self) -> None:
        self.records: dict[str, WorkflowExecutionDocument] = {}

    async def create(self, document: WorkflowExecutionDocument) -> WorkflowExecutionDocument:
        self.records[document.execution_id] = document
        return document

    async def get(self, execution_id: str, **_: object) -> WorkflowExecutionDocument | None:
        return self.records.get(execution_id)

    async def get_for_user(
        self, execution_id: str, user_id: str
    ) -> WorkflowExecutionDocument | None:
        record = self.records.get(execution_id)
        return record if record is not None and record.user_id == user_id else None

    async def update(
        self, execution_id: str, update: WorkflowExecutionUpdate
    ) -> WorkflowExecutionDocument | None:
        existing = self.records.get(execution_id)
        if existing is None:
            return None
        # Re-validate rather than model_copy: Mongo stores the $set dicts and the
        # repository validates them back into the document model on read, so a
        # copy that skips validation would hand tests shapes production never sees.
        updated = WorkflowExecutionDocument.model_validate(
            {**existing.model_dump(), **update.model_dump(exclude_unset=True)}
        )
        self.records[execution_id] = updated
        return updated

    def only(self) -> WorkflowExecutionDocument:
        assert len(self.records) == 1, f"Expected exactly one execution, got {self.records!r}"
        return next(iter(self.records.values()))


def _make_multi_step_workflow(user_id: str) -> Workflow:
    return Workflow(
        delivery=WorkflowDelivery.NOW,
        user_id=user_id,
        title="Morning briefing",
        description="Summarize overnight mail and post it to Slack.",
        prompt="Summarize overnight mail and post it to Slack.",
        trigger_config=TriggerConfig(type=TriggerType.MANUAL, enabled=True),
        steps=[
            WorkflowStep(id="s1", title="Read overnight email", category="gmail", description="a"),
            WorkflowStep(
                id="s2", title="Summarize the thread", category="general", description="b"
            ),
            WorkflowStep(id="s3", title="Post to Slack", category="slack", description="c"),
        ],
    )


@pytest.mark.e2e
# The fire's reservation renews its liveness in Redis: a per-test one, never the ambient client.
# The run's link is a real short link, written through this test's own Mongo client.
@pytest.mark.usefixtures("fake_redis", "mongo_db")
class TestWorkflowExecutionFailurePropagation:
    """E2E tests for the real workflow-execution path.

    Drives execute_workflow_by_id — the function an actual workflow fire
    (manual "run now", a schedule, or an integration trigger) lands on — through
    execute_workflow_as_chat and app.services.workflow.execution_service.
    Only I/O edges are replaced: the Redis-backed scheduler, the Mongo side of the
    execution/workflow repositories, notification delivery, and the agent turn
    that stands in for the LLM.
    """

    @pytest.fixture
    def workflow_execution_env(self, monkeypatch):
        """Patch every I/O edge of the execution path and expose the observable ones."""

        # Stubbed explicitly so the "no playbook" branch runs, not the lookup-failure fallback.
        monkeypatch.setattr(playbook_repository, "get_for_workflow", AsyncMock(return_value=None))

        records = _InMemoryExecutionRecords()
        monkeypatch.setattr(workflow_executions_repository, "create", records.create)
        monkeypatch.setattr(workflow_executions_repository, "get", records.get)
        monkeypatch.setattr(workflow_executions_repository, "get_for_user", records.get_for_user)
        monkeypatch.setattr(workflow_executions_repository, "update", records.update)

        recorded_stats: list[bool] = []

        async def _record_execution(_workflow_id, _user_id, *, successful):
            recorded_stats.append(successful)
            return True

        monkeypatch.setattr(workflow_repository, "record_execution", _record_execution)

        notifications: list[object] = []

        async def _create_notification(request: NotificationRequest) -> Notified:
            notifications.append(request)
            record = NotificationRecord(
                id=request.id,
                user_id=request.user_id,
                status=NotificationStatus.DELIVERED,
                created_at=datetime.now(UTC),
                original_request=request,
            )
            return Notified(record=record, target=InApp("no_chat_app"))

        monkeypatch.setattr(workflow_tasks.notification_service, "notify", _create_notification)

        monkeypatch.setattr(WorkflowScheduler, "initialize", AsyncMock())
        monkeypatch.setattr(WorkflowScheduler, "close", AsyncMock())
        monkeypatch.setattr(
            workflow_tasks,
            "get_or_create_workflow_conversation",
            AsyncMock(return_value="conv-workflow-1"),
        )
        # The fire is admitted to that conversation before it spends anything. Stubbed
        # so the tier stays offline: the admission is Redis and the log, and its own
        # behaviour is proven in tests/unit/workers/test_workflow_tasks_playbook.py.
        monkeypatch.setattr(
            workflow_tasks,
            "redis_cache",
            MagicMock(
                client=MagicMock(
                    set=AsyncMock(return_value=True),
                    get=AsyncMock(return_value=None),
                    delete=AsyncMock(),
                )
            ),
        )
        monkeypatch.setattr(
            workflow_tasks,
            "runtime_ports",
            MagicMock(return_value=MagicMock(log=MagicMock(state=AsyncMock(return_value=EMPTY)))),
        )
        monkeypatch.setattr(
            workflow_tasks, "get_user_by_id", AsyncMock(return_value=UserDocument(timezone="UTC"))
        )
        # The owner check reads the users collection; every owner here is a real user.
        monkeypatch.setattr(user_repository, "get", users_get)
        monkeypatch.setattr(
            tiered_rate_limiter.tiered_limiter, "check_and_increment", AsyncMock(return_value={})
        )
        # These tests are about the execution path, not the paid-only gate —
        # default the owner to an active subscription so it stays out of the way.
        monkeypatch.setattr(workflow_tasks, "is_paid", AsyncMock(return_value=True))
        # Nor the dormant-owner gate: the owner was seen just now.
        monkeypatch.setattr(
            user_repository,
            "get_activity_dates",
            AsyncMock(return_value=UserActivityDates(last_active_at=datetime.now(UTC))),
        )

        def serve(workflow: Workflow) -> None:
            """Serve the workflow to the fire and to its run's link, two reads of one document."""
            monkeypatch.setattr(WorkflowScheduler, "get_task", AsyncMock(return_value=workflow))
            monkeypatch.setattr(
                workflow_repository, "get_for_user", AsyncMock(return_value=workflow)
            )

        return {
            "records": records,
            "recorded_stats": recorded_stats,
            "notifications": notifications,
            "serve": serve,
        }

    @staticmethod
    def _install_stepwise_agent(monkeypatch, failing_step_title: str | None) -> list[str]:
        """Replace the conversation step with one that walks the workflow's steps in order.

        The fire is appended and its outcome awaited as in production; the stand-in answers
        it the way the step does when its work ends: done with a reply, or failed with the
        executor's report. Returns the list each completed step title is appended to, so a
        test can prove the run stopped *partway* rather than after every step.
        """
        completed: list[str] = []
        recorded: list[RecordedCall] = []
        outcomes: list[EntryOutcome] = []

        async def _fire(_ports, _conversation_id, _user_id, fired: WorkflowFired) -> MagicMock:
            recorded.clear()
            outcome = WorkOutcome.DONE
            report = "all steps done"
            for step in fired.run.workflow.steps:
                if step.title == failing_step_title:
                    outcome = WorkOutcome.FAILED
                    report = (
                        f"Step '{step.title}' failed: Gmail API returned 503 Service Unavailable"
                    )
                    break
                completed.append(step.title)
                recorded.append(RecordedCall(tool_name=step.title, args={"step_id": step.id}))
            settled = ReplySettled(
                id="settled",
                reply_id="t1",
                outcome=ReplyOutcome.ANSWERED,
                answers=(fired.id,),
                through=3,
                quote_target=None,
            )
            reply = Reply(id="reply", reply_id="t1", attempt_id="a1", text=report)
            finished = WorkFinished(id="f", task_id="t1", outcome=outcome, report=report)
            outcomes.append(EntryOutcome(settled=settled, reply=reply, work=(finished,)))
            return MagicMock()

        async def _outcome(*_args: object) -> EntryOutcome:
            return outcomes[-1]

        monkeypatch.setattr(workflow_tasks, "accept", _fire)
        monkeypatch.setattr(workflow_tasks, "await_outcome", _outcome)
        # The record is written by the invocation layer inside the real run; the
        # stand-in seeds it, so the run trace still reads back what it did.
        monkeypatch.setattr(
            workflow_tasks,
            "read_run_record",
            AsyncMock(side_effect=lambda _record_id: list(recorded)),
        )
        return completed

    async def test_step_failure_records_a_failed_execution_naming_the_step(
        self, monkeypatch, workflow_execution_env
    ):
        """A step that fails partway through must surface as a failed execution naming the step."""

        workflow = _make_multi_step_workflow(user_id=str(ObjectId()))
        completed = self._install_stepwise_agent(
            monkeypatch, failing_step_title="Summarize the thread"
        )

        workflow_execution_env["serve"](workflow)

        with pytest.raises(WorkflowTurnFailed, match="Summarize the thread"):
            await execute_workflow_by_id({}, workflow.id, {"trigger_type": "manual"})

        assert completed == ["Read overnight email"], (
            "Execution must stop at the failing step — steps after it must not run. "
            f"Completed: {completed!r}"
        )

        execution = workflow_execution_env["records"].only()
        assert execution.status == "failed", (
            f"A failed step must record status 'failed', got {execution.status!r}. "
            "A step failure that reaches the completion record as 'success' means the "
            "error was swallowed somewhere on the way up."
        )
        assert execution.error_message is not None
        assert "Summarize the thread" in execution.error_message, (
            "The execution record must name the step that failed, otherwise the user "
            f"cannot tell what broke. Got: {execution.error_message!r}"
        )
        assert "503" in execution.error_message, (
            f"The underlying cause must survive into the record. Got: {execution.error_message!r}"
        )
        assert execution.summary is None, "A failed run must not carry a success summary"
        assert execution.completed_at is not None and execution.duration_seconds is not None

        assert workflow_execution_env["recorded_stats"] == [False], (
            "The run must be counted as an unsuccessful execution exactly once, got "
            f"{workflow_execution_env['recorded_stats']!r}"
        )

        notifications = workflow_execution_env["notifications"]
        assert len(notifications) == 1, f"Expected one failure notification, got {notifications!r}"
        assert notifications[0].user_id == workflow.user_id
        assert workflow.title in notifications[0].content.title
        details = notifications[0].details
        assert isinstance(details, WorkflowFailedNotification)
        assert details.workflow_id == workflow.id

    async def test_all_steps_succeeding_records_a_successful_execution(
        self, monkeypatch, workflow_execution_env
    ):
        """Control for the failure test: an uneventful run must record success."""

        workflow = _make_multi_step_workflow(user_id=str(ObjectId()))
        completed = self._install_stepwise_agent(monkeypatch, failing_step_title=None)

        workflow_execution_env["serve"](workflow)

        result = await execute_workflow_by_id({}, workflow.id, {"trigger_type": "manual"})

        assert completed == [
            "Read overnight email",
            "Summarize the thread",
            "Post to Slack",
        ], f"Every step must run when none fails. Completed: {completed!r}"

        execution = workflow_execution_env["records"].only()
        assert execution.status == "success"
        assert execution.error_message is None
        assert execution.conversation_id == "conv-workflow-1", (
            "A successful run must link the conversation holding its messages"
        )
        assert [call.tool_name for call in execution.trace] == completed, (
            "A successful run must record what it did — the next run reads this "
            "instead of replaying the conversation's checkpoints"
        )
        assert execution.trace[0].args == {"step_id": "s1"}
        assert workflow_execution_env["recorded_stats"] == [True]
        sources = [n.source for n in workflow_execution_env["notifications"]]
        assert sources == [NotificationSourceEnum.WORKFLOW_COMPLETED], (
            "A successful run raises its completion heads-up, never a failure notification"
        )
        assert "executed successfully" in result

    async def test_execution_record_is_completed_even_when_notification_delivery_fails(
        self, monkeypatch, workflow_execution_env
    ):
        """Notification delivery is best-effort; it must not lose the failure record."""

        workflow = _make_multi_step_workflow(user_id=str(ObjectId()))
        self._install_stepwise_agent(monkeypatch, failing_step_title="Post to Slack")

        workflow_execution_env["serve"](workflow)
        monkeypatch.setattr(
            workflow_tasks.notification_service,
            "notify",
            AsyncMock(side_effect=RuntimeError("notification backend unreachable")),
        )

        with pytest.raises(WorkflowTurnFailed, match="Post to Slack"):
            await execute_workflow_by_id({}, workflow.id, {"trigger_type": "manual"})

        execution = workflow_execution_env["records"].only()
        assert execution.status == "failed"
        assert "Post to Slack" in (execution.error_message or "")
        assert workflow_execution_env["recorded_stats"] == [False]

    async def test_missing_workflow_creates_no_execution_record(
        self, monkeypatch, workflow_execution_env
    ):
        """A fire for a deleted workflow must not leave a dangling 'running' record."""

        monkeypatch.setattr(WorkflowScheduler, "get_task", AsyncMock(return_value=None))

        result = await execute_workflow_by_id({}, "wf_deleted", {"trigger_type": "manual"})

        assert result == "Workflow wf_deleted not found"
        assert workflow_execution_env["records"].records == {}, (
            "No execution record may be created for a workflow that no longer exists"
        )
        assert workflow_execution_env["recorded_stats"] == []
        assert workflow_execution_env["notifications"] == []
