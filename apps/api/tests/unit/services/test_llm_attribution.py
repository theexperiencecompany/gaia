"""Who a call was for and what it was for, read off the ambient run it is made in."""

from typing import Any

from langchain_core.runnables.config import set_config_context
import pytest

from app.agents.llm.client import call_config, metered_config
from app.constants.general import COMMS_AGENT_NAME
from app.constants.llm import BackgroundCostChannel
from app.constants.llm_ledger import (
    DIGEST_LABEL,
    EMAIL_VERDICT_LABEL,
    EMBEDDING_LABEL,
    FOLD_LABEL,
    HIL_INTENT_LABEL,
    LlmJob,
    LlmStep,
)
from app.constants.mail_threads import MAIL_THREAD_LABEL
from app.constants.meetings import MEETING_BRIEF_LABEL
from app.constants.task_work import DESK_REPORT_LABEL, DESK_SORT_LABEL
from app.services.analytics_service import AIFeature
from app.services.llm_attribution import (
    _JOB_OF_FEATURE,
    _JOB_OUTSIDE_A_RUN,
    _STEP_BY_LABEL,
    CallRun,
    CallSubject,
    EnclosingRun,
    _RunMetadata,
    agent_of,
    call_run,
    calling_with,
    feature_for_label,
    job_of,
    step_of,
    subject_of,
)
from shared.py.wide_events import log

USER = "6a40d2f0c1b2a3d4e5f60718"
CONVERSATION = "8f2a1c4e-0b3d-4a71-9c62-5d8e1f0a7b34"


@pytest.fixture(autouse=True)
def _fresh_wide_event() -> None:
    log.reset()


def _run(metadata: dict[str, Any] | None = None, **configurable: Any) -> Any:
    """Make a run ambient, as LangChain does around every node and every wrapped call."""
    base = {"user_id": USER, "conversation_id": CONVERSATION}
    return set_config_context(
        {"configurable": {**base, **configurable}, "metadata": metadata or {}}
    )


EXECUTOR = {"llm_label": "executor_agent"}


# --- which call it is ----------------------------------------------------------- #


@pytest.mark.parametrize(
    ("metadata", "subject"),
    [
        (
            {"llm_label": "executor_agent", "llm_agent_step": True},
            CallSubject("executor_agent", agent_step=True),
        ),
        ({"llm_label": "memory:extract", "llm_agent_step": False}, CallSubject("memory:extract")),
        ({**EXECUTOR, "lc_source": "summarization"}, CallSubject(FOLD_LABEL)),
        ({**EXECUTOR, "langgraph_node": "tools"}, CallSubject(DIGEST_LABEL)),
        ({**EXECUTOR, "langgraph_node": "agent"}, None),
        ({}, None),
    ],
    ids=["agent-step", "helper", "fold", "digest", "bare-in-a-model-node", "bare"],
)
def test_the_ambient_run_says_which_call_this_is(
    metadata: dict[str, Any], subject: CallSubject | None
) -> None:
    with _run(metadata) as context:
        assert subject_of(context.run(EnclosingRun.now)) == subject


def test_a_fold_or_digest_is_booked_to_the_agent_it_runs_for() -> None:
    with _run({**EXECUTOR, "lc_source": "summarization"}) as context:
        assert agent_of(context.run(EnclosingRun.now)) == "executor_agent"


def test_a_call_ainvoke_llm_makes_inside_the_tool_node_is_not_a_digest() -> None:
    """Every tool's own helper runs there too; only a call on a bare client is the digest."""
    stamped = call_config("hil_intent", {"metadata": {"langgraph_node": "tools"}})

    with set_config_context(stamped) as context:
        assert subject_of(context.run(EnclosingRun.now)) == CallSubject("hil_intent")


# --- what it did ---------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("subject", "called_tools", "step"),
    [
        (CallSubject("executor_agent", agent_step=True), True, LlmStep.TOOL_STEP),
        (CallSubject(COMMS_AGENT_NAME, agent_step=True), False, LlmStep.REPLY),
        (CallSubject(FOLD_LABEL), False, LlmStep.FOLD),
        (CallSubject(DIGEST_LABEL), False, LlmStep.DIGEST),
        (CallSubject(EMBEDDING_LABEL), False, LlmStep.EMBEDDING),
        (CallSubject(HIL_INTENT_LABEL), False, LlmStep.JUDGE),
        (CallSubject("brief_heading_check"), False, LlmStep.JUDGE),
        (CallSubject("tool_media_vision"), False, LlmStep.VISION),
        # A structured helper answers through a tool call and is still one shot.
        (CallSubject("memory:extract"), True, LlmStep.ONE_SHOT),
        (CallSubject("nobody_claims_this"), False, LlmStep.UNATTRIBUTED),
        (None, True, LlmStep.UNATTRIBUTED),
    ],
)
def test_the_step_is_what_the_call_did(
    subject: CallSubject | None, called_tools: bool, step: LlmStep
) -> None:
    assert step_of(subject, called_tools=called_tools) is step


# --- which job it was for -------------------------------------------------------- #


@pytest.mark.parametrize(
    ("label", "job"),
    [
        ("follow_up_actions", LlmJob.EMAIL_THREAD),
        (HIL_INTENT_LABEL, LlmJob.EMAIL_THREAD),
        (FOLD_LABEL, LlmJob.EMAIL_THREAD),
        ("memory:extract", LlmJob.MEMORY),
        (EMAIL_VERDICT_LABEL, LlmJob.EVENT_GATE),
    ],
)
def test_a_helper_inside_a_run_is_the_runs_job_unless_it_is_a_job_of_its_own(
    label: str, job: LlmJob
) -> None:
    with _run(job="email_thread") as context:
        assert job_of(CallSubject(label), context.run(EnclosingRun.now)) is job


@pytest.mark.parametrize(
    ("configurable", "job"),
    [
        ({"active_task_id": "t"}, LlmJob.TASK),
        ({}, LlmJob.CHAT),
    ],
)
def test_a_run_stored_before_jobs_is_read_from_what_it_works_on(
    configurable: dict[str, Any], job: LlmJob
) -> None:
    with _run(**configurable) as context:
        assert (
            job_of(CallSubject("executor_agent", agent_step=True), context.run(EnclosingRun.now))
            is job
        )


@pytest.mark.parametrize(
    ("label", "job"),
    [
        (MAIL_THREAD_LABEL, LlmJob.EMAIL_THREAD),
        (DESK_SORT_LABEL, LlmJob.INBOX_DESK),
        (DESK_REPORT_LABEL, LlmJob.INBOX_DESK),
        (MEETING_BRIEF_LABEL, LlmJob.MEETING_PREP),
    ],
)
def test_a_fixed_jobs_call_is_named_by_its_label_and_booked_to_the_task_channel(
    label: str, job: LlmJob
) -> None:
    """No agent runs it, so there is no run to read either from."""
    log.set(task_run={"id": "run-1", "task_id": "task-1"})

    assert job_of(CallSubject(label), EnclosingRun.now()) is job
    assert call_run(EnclosingRun.now(), background=True).channel is BackgroundCostChannel.TODO


def test_a_call_with_no_run_and_no_known_label_is_unattributed() -> None:
    assert job_of(None, EnclosingRun.now()) is LlmJob.UNATTRIBUTED
    assert job_of(CallSubject("nobody_claims_this"), EnclosingRun.now()) is LlmJob.UNATTRIBUTED


def test_every_helper_has_a_job_when_no_run_says_otherwise() -> None:
    """A feature in neither table would book every call it makes outside a run as a wiring bug."""
    labelled = {feature for feature in AIFeature if feature.labels} | {AIFeature.MEMORY}

    assert labelled - set(_JOB_OF_FEATURE) - set(_JOB_OUTSIDE_A_RUN) == set()


# --- whose it was ---------------------------------------------------------------- #


def test_a_helpers_own_config_naming_only_its_user_keeps_the_enclosing_run() -> None:
    """LangChain replaces the ambient configurable whole, which lost the conversation and the job."""
    with _run(active_task_id="task-1", job="task", model="gpt-6-luna") as context:
        config = context.run(call_config, "follow_up_actions", metered_config(USER))

    configurable = config["configurable"]
    assert configurable["conversation_id"] == CONVERSATION
    assert (configurable["active_task_id"], configurable["job"]) == ("task-1", "task")
    # What picks a model never crosses: the helper runs on its own.
    assert "model" not in configurable


def test_a_config_only_passed_to_the_call_still_says_whose_it_is() -> None:
    """LangChain makes a config ambient only through some wrappers; abatch is not one of them."""
    batch = call_config("file_chunk_summary", metered_config("6a40d2f0c1b2a3d4e5f60799"))

    def described() -> EnclosingRun:
        with calling_with(batch):
            return EnclosingRun.now()

    with _run({**EXECUTOR, "langgraph_node": "tools"}, job="email_thread") as context:
        run = context.run(described)

    assert subject_of(run) == CallSubject("file_chunk_summary")
    assert run.configurable.get("user_id") == "6a40d2f0c1b2a3d4e5f60799"
    assert run.configurable.get("job") == "email_thread"


def test_the_helpers_own_user_wins_over_the_enclosing_runs() -> None:
    with _run() as context:
        config = context.run(call_config, "chatbot", metered_config("6a40d2f0c1b2a3d4e5f60799"))

    assert config["configurable"]["user_id"] == "6a40d2f0c1b2a3d4e5f60799"


def test_outside_a_run_the_request_says_whose_call_it_is() -> None:
    log.set(user={"id": USER})

    assert call_run(EnclosingRun.now(), background=True).user_id == USER


def test_a_call_is_named_by_everything_its_run_says() -> None:
    run = EnclosingRun(
        configurable={
            "user_id": USER,
            "conversation_id": CONVERSATION,
            "thread_id": f"executor_{CONVERSATION}",
            "root_request_id": "req-1",
            "active_task_id": "task-1",
            "provider": "openai",
            "conversation_step": {
                "epoch": 3,
                "batch_start": 5,
                "cause_through": 7,
                "answers": ["m1"],
                "asked": True,
            },
        },
        metadata=_RunMetadata(langgraph_step=4),
    )

    assert call_run(run, background=True) == CallRun(
        user_id=USER,
        conversation_id=CONVERSATION,
        thread_id=f"executor_{CONVERSATION}",
        root_request_id="req-1",
        booked_request_id="req-1",
        channel=BackgroundCostChannel.TODO,
        cause_seq=7,
        step_index=4,
        provider="openai",
    )


def test_a_run_serving_another_requests_work_is_booked_there_and_still_counted_as_itself() -> None:
    run = EnclosingRun(
        configurable={
            "root_request_id": "own",
            "booked_request_id": "the-message",
            "job": LlmJob.BRIEF,
        },
        metadata=_RunMetadata(),
    )

    named = call_run(run, background=False)

    assert (named.root_request_id, named.booked_request_id) == ("own", "the-message")


def test_a_helpers_config_keeps_the_request_its_run_is_booked_under() -> None:
    with _run(root_request_id="own", booked_request_id="the-message") as context:
        config = context.run(call_config, "follow_up_actions", metered_config(USER))

    assert config["configurable"]["booked_request_id"] == "the-message"


def test_a_run_that_says_nothing_names_nothing() -> None:
    run = EnclosingRun(configurable={"conversation_id": ""}, metadata=_RunMetadata())

    assert call_run(run, background=False) == CallRun(*[None] * 10)
    assert call_run(run, background=True).channel is BackgroundCostChannel.SYSTEM


def test_the_call_site_names_the_owner_before_the_run_and_the_run_before_the_request() -> None:
    log.set(user={"id": "from-the-request"}, user_id="from-the-task")
    run = EnclosingRun(configurable={"user_id": USER}, metadata=_RunMetadata())
    nobodys = EnclosingRun(configurable={}, metadata=_RunMetadata())

    assert call_run(run, background=True, user_id="given").user_id == "given"
    assert call_run(run, background=True).user_id == USER
    assert call_run(nobodys, background=True).user_id == "from-the-request"


def test_a_task_that_names_only_its_user_still_owns_its_calls() -> None:
    log.set(user_id=USER)

    assert call_run(EnclosingRun.now(), background=True).user_id == USER


def test_an_agent_named_by_its_run_is_that_agent() -> None:
    with _run(EXECUTOR, agent_name="gmail_agent") as context:
        assert agent_of(context.run(EnclosingRun.now)) == "gmail_agent"


@pytest.mark.parametrize(
    ("label", "job"),
    [("hil_intent", LlmJob.CHAT), ("research_queries", LlmJob.CHAT)],
)
def test_a_helper_outside_any_run_is_booked_by_what_it_does(label: str, job: LlmJob) -> None:
    assert job_of(CallSubject(label), EnclosingRun.now()) is job


def test_a_config_with_no_configurable_inherits_the_runs_whole() -> None:
    """An empty one would override it, model choice included."""
    assert "configurable" not in call_config("research_queries")


# --- every label in the code is known --------------------------------------------- #


def test_every_step_label_is_claimed_by_a_feature_or_names_a_bare_call() -> None:
    unclaimed = {
        label for label in _STEP_BY_LABEL if feature_for_label(label) is AIFeature.UNATTRIBUTED
    }

    assert unclaimed == {FOLD_LABEL, DIGEST_LABEL, "create_artifact"}
