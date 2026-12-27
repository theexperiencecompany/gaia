"""Executor tools for comms agent: delegate tasks and cancel running tasks, here or in another chat.

Non-blocking: spawns executor as a background asyncio task and returns
immediately. The executor saves its terminal text as a new bot message
in Postgres and pushes it via WebSocket when it completes — see
run_executor_background.
"""

import asyncio
from collections.abc import Sequence
import time
from typing import Annotated
from uuid import uuid4

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import InjectedToolCallId, tool

from app.agents.context.live_work import running_elsewhere_text
from app.agents.core.background.executor_channel import ExecutorInbox
from app.agents.core.background.executor_queue import (
    build_lock_value,
    claim_conversation,
    decode_raw_item,
    parse_lock_value,
    release_lock_if_owned,
    try_acquire_lock,
)
from app.agents.core.background.executor_runner import run_executor_background
from app.agents.core.background.run_stop import stop_requested
from app.agents.core.background.session import (
    ExecutorRun,
    RunIdentity,
    RunKind,
    mark_executor_spawned,
)
from app.agents.core.background.work_cancel import cancel_named_work
from app.agents.core.comms_ledger import Closing, close, named
from app.agents.core.subagents.subagent_runner import compose_executor_brief
from app.agents.prompts.wait_prompts import question_answered_brief
from app.constants.agents import TimeHorizon
from app.constants.cache import EXECUTOR_BUSY_PREFIX
from app.constants.general import CALL_EXECUTOR_NAME
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.models.agent_config import StepTurnRef, get_user_id, home_timezone_from_config
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.ownership_models import ExecutorIntent
from app.models.wait_models import WaitDocument
from app.models.work_cancel_models import WorkCancelled
from app.services.conversation.running_work import RunningWork, running_elsewhere
from app.services.conversation.work_log import (
    approvals_awaited_by,
    record_gaia_stop,
    record_work_started,
)
from app.services.conversation_stop_service import press_stop
from app.services.hil.open_items import chat_question_answered
from app.services.hil.when import UserClock
from app.services.question_service import close_question
from app.services.workflow.execution_service import get_last_run_brief
from app.services.workflow.playbook.check import playbook_check_brief
from app.utils.background_tasks import IfCut, spawn_background_task
from shared.py.wide_events import log

# A same-turn "stop X, do Y" redirect races call_executor against
# cancel_executor for the busy lock; these bound the wait for the cancel to free
# it so Y runs live. DETECT: max wait for evidence of a cancel; WAIT: total cap.
REDIRECT_CANCEL_DETECT_S = 0.4
REDIRECT_CANCEL_WAIT_S = 1.5
REDIRECT_CANCEL_POLL_S = 0.05


async def _acquire_lock_through_redirect(
    lock_key: str,
    lock_value: str,
    held_stream_id: str,
) -> bool:
    """Take the busy lock once an in-flight cancel of its current holder frees it.

    Returns True if the lock was acquired for a live run, False if the holder is
    not being cancelled (a genuinely busy different turn — queue instead) or it
    did not release within the wait budget.
    """
    if not held_stream_id:
        return False
    waited = 0.0
    saw_cancel = False
    # Polls Redis state (try_acquire_lock / is_cancelled) freed by cancel_executor,
    # which may run in a different uvicorn worker — an asyncio.Event can't observe
    # that cross-process release, so polling is the correct mechanism here.
    while waited < REDIRECT_CANCEL_WAIT_S:  # NOSONAR python:S7484
        if not saw_cancel:
            saw_cancel = await stop_requested(held_stream_id)
        # Try the lock on every poll: cancel_executor deletes the busy key
        # without calling cancel_stream for empty/"1" stream ids, so
        # is_cancelled() may never flip though the holder is gone.
        if await try_acquire_lock(lock_key, lock_value):
            return True
        if not saw_cancel and waited >= REDIRECT_CANCEL_DETECT_S:
            return False
        await asyncio.sleep(REDIRECT_CANCEL_POLL_S)
        waited += REDIRECT_CANCEL_POLL_S
    return False


@tool
async def call_executor(
    config: RunnableConfig,
    tool_call_id: Annotated[str, InjectedToolCallId],
    task: Annotated[
        str,
        "The task to execute - describe what needs to be done. Never add a limit the user did "
        "not say: 'who do I need to reply to today?' and 'who is waiting on me today?' say "
        "when they act, not when the mail came.",
    ],
    for_messages: Annotated[
        list[int],
        "The [#n] handles of the user's messages this task handles, as numbers (#7 is 7). "
        "Empty when the request carries no handle (a workflow run, a connected integration).",
    ],
    acceptance_criteria: Annotated[
        list[str],
        "What must be TRUE for this task to count as done, as a checklist (e.g. "
        "['the 3 promo emails archived', 'the offer letter flagged']). Give the "
        "executor a concrete target so it doesn't stop after one step. NEVER "
        "omit: even a single-step ask needs a concrete done state.",
    ],
    desired_outcome: Annotated[
        str,
        "What the user actually wants in the end, in one line, beyond the literal "
        "ask (e.g. 'never misses the visa filing deadline').",
    ],
    time_horizon: Annotated[
        TimeHorizon,
        "one_shot (done in this run; something set up to repeat by itself counts: an event "
        "every Tuesday, a daily reminder), deadline (must happen by a date) or ongoing "
        "(needs GAIA's attention over days). Deadline and ongoing work must leave a "
        "follow-up that wakes on its own.",
    ],
    defaults_assumed: Annotated[
        list[str] | None,
        "Every safe default you picked for a missing detail (e.g. '3pm for this "
        "afternoon'), so the result names it. Omit when none.",
    ] = None,
    answer_words: Annotated[
        str | None,
        "When the user's message answers a question waiting on them: only the words that answer "
        "it, copied exactly. Omit when the message is a new request.",
    ] = None,
    choice: Annotated[
        str | None,
        "When the question offered options and they picked one: the option, as offered.",
    ] = None,
    requests: Annotated[
        list[str] | None,
        "With answer_words: every part of the same message that asks for something new, copied "
        "exactly, such as 'add Dune 3 to my calendar'. Those words never answer the question.",
    ] = None,
    integration_ids: Annotated[
        list[str] | None,
        "The apps the task works in, so the executor starts holding their tools: each by its id "
        "in your connected integrations (['gmail', 'googlecalendar']), 'todos' for the user's "
        "own todo list, 'reminders' for a reminder. Omit any you are not sure it needs.",
    ] = None,
    active_todo_id: Annotated[
        str | None,
        "Optional tracked-todo ID to BIND this executor run to. When set, "
        "the executor's canvas writes default to this todo's canvas and a "
        "🎯 ACTIVE TODO banner is added to its context. Use when delegating "
        "work that's clearly about a specific existing tracked todo (e.g. "
        "'update progress on todo X', 'continue working on Y'). Omit for "
        "general tasks.",
    ] = None,
) -> str:
    """Delegate a task to the executor agent for background execution.

    Use this when the user asks you to do something that requires action
    (creating todos, checking calendar, sending emails, searching, etc.)
    or when you need context from your capabilities.

    The executor runs in the background and posts its result to the
    conversation as a new bot message when it completes.

    """
    base_configurable: AgentConfigurable = agent_configurable(config)
    # Shallow-copy so the executor's overrides (todo binding) never mutate the
    # comms agent's live RunnableConfig. The model is inherited from the comms
    # configurable (set by per-plan routing).
    configurable: AgentConfigurable = {**base_configurable}
    if active_todo_id:
        configurable["active_todo_id"] = active_todo_id
    if integration_ids:
        configurable["integration_ids"] = integration_ids
    conversation_id = configurable.get("thread_id", "")

    if not conversation_id:
        log.error(f"{LogTag.TOOL} call_executor: missing thread_id in configurable")
        return "Internal error: conversation context unavailable. Please try again."
    user_id = get_user_id(config)
    step: StepTurnRef = configurable["conversation_step"]
    # Checked before dispatch, closed only once handed: a failed hand-off still owes them.
    handled = named(config, for_messages)
    if handled is not None:
        configurable["conversation_step"] = {**step, "answers": list(handled)}
    if not step["asked"]:
        log.warning(
            f"{LogTag.TOOL} call_executor refused: the attempt only reports finished work",
            conversation_id=conversation_id,
        )
        return NOTHING_NEW_ASKED
    task_id = str(uuid4())
    # Read off the configurable, never a tool argument: asking the comms model to
    # re-transcribe the request corrupted 3 of 4 recipient addresses on a pasted
    # billing table and dropped the verbatim copy entirely.

    # A workflow run's threads are reset before it starts, so its previous run
    # reaches the executor here — as one recorded trace instead of the whole
    # replayed transcript. Empty for interactive chat and for a first run.
    workflow_id = base_configurable.get("workflow_id")
    last_run = await get_last_run_brief(workflow_id, user_id) if workflow_id else ""
    # Asked here, not at narration time: write_playbook is an executor tool that
    # comms (which narrates the result) cannot reach. The stopped-replay record
    # rides along verbatim for the same reason as the request: comms paraphrases.
    playbook_check = (
        await playbook_check_brief(
            workflow_id, user_id, fallback_note=base_configurable.get("playbook_fallback")
        )
        if workflow_id
        else ""
    )

    # The question closes only when the message passes the open-item reason check; any other message
    # is a new request and the question stays open.
    question = (
        await _question_answered_by(
            user_id, conversation_id, for_messages, answer_words, choice, requests or []
        )
        if answer_words
        else None
    )
    # A run resumed after the user approved its step redeems it; the ticket rides verbatim, like the request.
    approved = base_configurable.get("approval_ticket")
    asked_task = f"{task}\n\n{approved}" if approved else task
    composed_task = compose_executor_brief(
        asked_task
        if question is None
        else question_answered_brief(question.subject_name, asked_task),
        acceptance_criteria,
        verbatim_request=base_configurable.get("user_request"),
        last_run=last_run,
        playbook_check=playbook_check,
        intent=ExecutorIntent(
            desired_outcome=desired_outcome,
            time_horizon=time_horizon,
            defaults_assumed=tuple(defaults_assumed or ()),
        ),
    )

    try:
        dispatched = await _dispatch_executor(
            task=composed_task,
            task_id=task_id,
            configurable=configurable,
            conversation_id=conversation_id,
            user_id=user_id,
            handoff=tool_call_id,
        )
    except Exception as e:
        log.error(f"{LogTag.TOOL} Error dispatching executor", error=str(e))
        # Release only if this dispatch's acquire holds the lock: an unconditional
        # delete here freed a FOREIGN lock when failure hit the queue branch,
        # letting a second concurrent executor start in the same conversation.
        await release_lock_if_owned(conversation_id, configurable.get("stream_id"), task_id)
        return f"Error starting task: {e!s}"
    if dispatched != _NOT_STARTED_STOPPED:
        close(config, Closing.HANDED, for_messages)
        # Answered only once the answer reached a run; a dispatch that failed leaves it open.
        if question is not None:
            await close_question(question, "reply")
    return dispatched


async def _question_answered_by(
    user_id: str,
    conversation_id: str,
    for_messages: list[int],
    answer_words: str,
    choice: str | None,
    requests: list[str],
) -> WaitDocument | None:
    """Return the open question the answer words close, read from the newest handled message that holds them."""
    for seq in reversed(for_messages):
        question = await chat_question_answered(
            user_id, conversation_id, seq, answer_words, choice, requests
        )
        if question is not None:
            return question
    return None


# Naming a message that is not open (NotOpenError) is the model's to correct: a result, not a raise.
call_executor.handle_tool_error = True


async def _dispatch_executor(
    *,
    task: str,
    task_id: str,
    configurable: AgentConfigurable,
    conversation_id: str,
    user_id: str,
    handoff: str,
) -> str:
    """Core dispatch logic — acquire lock, queue if busy, or spawn; handoff is the comms tool call that asked."""
    log.set(
        tool={
            "name": CALL_EXECUTOR_NAME,
            "action": "dispatch",
            "task_id": task_id,
        },
    )
    stream_id = configurable.get("stream_id")
    user_message_id = configurable.get("user_message_id")
    bot_message_id = configurable.get("bot_message_id")
    # Dispatch stamp every later latency derives from; monotonic, never logged.
    t_dispatch = time.perf_counter()

    lock_key = f"{EXECUTOR_BUSY_PREFIX}{conversation_id}"
    lock_value = build_lock_value(stream_id, task_id)

    acquired = await claim_conversation(conversation_id, lock_value)
    held_value = None if acquired else await redis_cache.client.get(lock_key)
    if not acquired and held_value is None:
        # Freed between the acquire and the read (a concurrent cancel): there is no run to hand to.
        acquired = await try_acquire_lock(lock_key, lock_value)

    if not acquired:
        # The lock is held: same stream_id means a duplicate call_executor in one
        # turn (reject it — the first dispatch covers the turn); a different one
        # means a new request while busy, handed to the live run's inbox.
        held_stream_id, held_task_id = (
            parse_lock_value(decode_raw_item(held_value)) if held_value else ("", "")
        )
        if stream_id and held_stream_id == stream_id:
            log.warning(
                f"{LogTag.TOOL} Duplicate call_executor in same turn — ignored, not queued",
                task_id=task_id,
                stream_id=stream_id,
                conversation_id=conversation_id,
            )
            return (
                "That task is already running from this same message, not "
                "starting it again. The results are on the way."
            )

        # A same-turn redirect (cancel + call_executor together) races the
        # cancel: wait for it to free the lock and run live in the same turn's
        # card instead of queuing. Only waits when a cancel is in flight.
        redirect_start = time.perf_counter()
        redirect_acquired = await _acquire_lock_through_redirect(
            lock_key, lock_value, held_stream_id
        )
        if redirect_acquired:
            log.set(
                tool={
                    "name": CALL_EXECUTOR_NAME,
                    "action": "dispatch",
                    "task_id": task_id,
                    "redirect_wait_ms": round((time.perf_counter() - redirect_start) * 1000.0, 2),
                },
            )
            log.info(
                f"{LogTag.TOOL} Acquired executor lock after redirect cancel — running live",
                task_id=task_id,
                conversation_id=conversation_id,
            )
        else:
            # The executor is mid-run on a different turn: hand this to that run,
            # whose drain hook reads the inbox before every model call.
            if not await record_work_started(
                configurable["conversation_step"],
                conversation_id,
                user_id,
                task_id,
                joins=held_task_id,
                handoff=handoff,
            ):
                return _NOT_STARTED_STOPPED
            # The live run is past its opening step, so it activates these itself.
            needs = ", ".join(configurable.get("integration_ids") or [])
            await ExecutorInbox(conversation_id).append(
                task_id, f"{task}\n\nIntegrations it needs: {needs}" if needs else task
            )
            log.info(
                f"{LogTag.TOOL} Executor busy — task handed to the live run",
                task_id=task_id,
                conversation_id=conversation_id,
            )
            return (
                "It's been added to the work already in progress and will be "
                "covered in the same answer. Acknowledge it with a reaction or a few plain "
                "words; never mention runs, task ids, queues, or waiting."
            )

    # MCP tools load lazily inside each subagent's first use — the old eager
    # warmup hit get_all_connected_tools() on every executor call and
    # dominated cold-start latency.

    if not await record_work_started(
        configurable["conversation_step"],
        conversation_id,
        user_id,
        task_id,
        handoff=handoff,
    ):
        await release_lock_if_owned(conversation_id, stream_id, task_id)
        return _NOT_STARTED_STOPPED

    if stream_id:
        mark_executor_spawned(stream_id)

    run = ExecutorRun.from_configurable(
        configurable,
        identity=RunIdentity(
            stream_id=stream_id or "",
            conversation_id=conversation_id,
            kind=RunKind.LIVE,
            task_id=task_id,
            user_message_id=user_message_id,
            bot_message_id=bot_message_id,
            t_dispatch_perf=t_dispatch,
        ),
    )
    spawn_background_task(
        run_executor_background(
            run=run,
            task=task,
            configurable=configurable,
        ),
        if_cut=IfCut.GOES_ON,
    )

    log.info(
        f"{LogTag.TOOL} Executor dispatched to background",
        task_id=task_id,
        stream_id=stream_id,
    )
    return handoff_message(task_id)


def handoff_message(task_id: str) -> str:
    """What comms reads the moment work is handed off, before the executor has run a single tool."""
    return (
        f"Handed to the executor (task_id: {task_id}). If a step needs the user's approval, "
        "it has not run yet and their decision releases it or skips it."
    )


@tool
async def cancel_executor(
    config: RunnableConfig,
    task_ids: Annotated[
        list[str],
        "task_ids of this chat, or ids of work listed as running outside it. Empty = all of this chat's.",
    ] = [],  # noqa: B006 -- empty default is the cancel-all sentinel; list is never mutated
    message: Annotated[
        str | None,
        "What the user wants INSTEAD, when they are redirecting rather than just "
        "stopping ('stop that, do X'). Delivered to the executor together with the "
        "stop, so prefer this over a separate call_executor for a redirect.",
    ] = None,
) -> str:
    """Cancel this chat's background work by task_id, or work running outside this chat by its id.

    Only when the user EXPLICITLY asks to stop, cancel or abort ("stop that", "kill that
    task", "don't do that anymore"). Never because they changed the subject, asked something
    new, or said "nevermind" about a NEW request.

    - [] stops EVERYTHING in this chat, running and queued: "stop everything", a generic "stop that".
    - Named task_ids stop only those: "stop the second one". Match what they mean to the ids
      call_executor answered with, e.g. "Handed to the executor (task_id: abc-123)".
    - An id from the list of what runs outside this chat (a workflow run, a to-do run, another
      chat's work) stops that run and everything else in its chat. When several could be the
      one they mean, ask which, by name and start time. When nothing matches, the answer lists
      what is running outside this chat now.
    """
    configurable: AgentConfigurable = agent_configurable(config)
    conversation_id = configurable.get("thread_id", "")

    if not conversation_id:
        return "No conversation context available."

    user_id = get_user_id(config)
    try:
        # An outside app's turn neither sees nor stops what else the user has going.
        elsewhere = (
            []
            if configurable.get("connected_app_grant_id")
            else await running_elsewhere(user_id, conversation_id)
        )
        named = [work for work in elsewhere if work.id in task_ids]
        for running in named:
            await press_stop(running.conversation_id, user_id)
        here = [task_id for task_id in task_ids if task_id not in {work.id for work in named}]
        if named and not here:
            # Never on to the stop below: no ids there means everything in this chat.
            return _stopped_elsewhere_report(named, message)
        if here:
            approvals = await approvals_awaited_by(conversation_id, user_id, here)
            work = await cancel_named_work(
                conversation_id,
                user_id,
                here,
                approval_ids=approvals,
                redirect=message,
            )
        else:
            step = configurable["conversation_step"]
            work = await record_gaia_stop(step, conversation_id, user_id, uuid4().hex)
            if message:
                await ExecutorInbox(conversation_id).append(str(uuid4()), message)
    except Exception as e:
        # Deliberately no lock cleanup here: unconditional deletion previously
        # let two executors run concurrently on one conversation. TTL recovers it.
        log.error(f"{LogTag.TOOL} cancel_executor failed", error=str(e))
        return f"Cancellation attempted but hit an error: {e}"
    report = _cancel_report(work, targeted=bool(here))
    if named:
        return f"{_stopped_elsewhere_report(named, None)} {report}"
    if elsewhere and not work.stopped_anything:
        clock = UserClock.current(home_timezone_from_config(config))
        return f"{report}\n{running_elsewhere_text(elsewhere, clock)}"
    return report


def _stopped_elsewhere_report(stopped: Sequence[RunningWork], redirect: str | None) -> str:
    """Say what stopped outside this chat, and what the stop left alone."""
    names = ", ".join(work.name for work in stopped)
    report = (
        f"Stopped outside this chat: {names}. Only what was running stopped; whatever starts "
        "it again (a schedule, a trigger, a next check) is unchanged."
    )
    if redirect:
        report += " The new instruction was not started: hand it to call_executor."
    return report


def _cancel_report(work: WorkCancelled, *, targeted: bool) -> str:
    """Say what a cancel stopped, the way the comms model reads it."""
    cancelled = [
        *([work.executor_task_id or "running"] if work.executor_stopped else []),
        *work.pending_task_ids,
        *([f"{len(work.subagent_ids)} running subagent(s)"] if work.subagent_ids else []),
        *([f"{len(work.approval_ids)} pending approval(s)"] if work.approval_ids else []),
        *(["the browser"] if work.browser_closed else []),
    ]
    if not cancelled:
        return _NOTHING_MATCHED if targeted else _NOTHING_TO_CANCEL
    result = f"Cancelled: {', '.join(cancelled)}."
    if work.executor_spared:
        result += " Currently running task was not in the cancel list, still running."
    return result


NOTHING_NEW_ASKED = (
    "Not dispatched: nothing new was asked. This turn reports work that already finished; "
    "tell the user its result and what they need to do. Start work only when they ask."
)
_NOT_STARTED_STOPPED = (
    "Not dispatched: the user stopped this request, or this turn was replaced by a newer one. "
    "Do not say the work is underway."
)
_NOTHING_TO_CANCEL = "No executor tasks are running or pending for this conversation."
_NOTHING_MATCHED = "None of the specified task_ids matched any running or pending tasks."


tools = [call_executor, cancel_executor]
