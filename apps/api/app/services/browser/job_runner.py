"""One browser task, run end to end with nothing of the request around it.

The process-agnostic half of the browser tool: no stream writer, no LangGraph
config, no tool result. Card snapshots go to the job's own Redis feed, bots are
mirrored here, and every failure becomes a terminal result card because nobody
is holding a tool call to hear an exception.
"""

import asyncio
from collections.abc import Awaitable, Callable
import contextlib
from functools import partial
from time import perf_counter, time
import uuid

from app.config.feature_flags import FeatureFlag
from app.config.settings import settings
from app.constants.browser import (
    BROWSER_JOB_CRASHED_SUMMARY,
    BROWSER_JOB_WORKER_STOPPED_SUMMARY,
    BROWSER_NO_CHROME_HOST,
    BROWSER_RUN_CANCELLED_SUMMARY,
    BROWSER_TASK_EVENT,
    BROWSER_TOOL_CATEGORY,
    BrowserEngine,
    BrowserRunFailure,
    BrowserSessionStatus,
    EngineFailure,
    HandoffMode,
    HandoffStatus,
    SensitiveCategory,
)
from app.constants.chat import BROWSER_GROUP_PREFIX
from app.constants.log_tags import LogTag
from app.models.chat_models import SourceCategory
from app.models.stream_events import ToolOutputPayload
from app.models.tool_card_registry import tool_card_data
from app.schemas.browser import (
    BrowserActionOutput,
    BrowserCardSnapshot,
    BrowserHandoffSnapshot,
    BrowserResultSnapshot,
    BrowserSessionSnapshot,
    BrowserStepSnapshot,
    HandoffOutcome,
    HandoffRequest,
    NewHandoff,
)
from app.schemas.browser_job import (
    BrowserJobEnding,
    BrowserJobFinished,
    BrowserJobRequest,
    BrowserJobState,
    BrowserJobStatus,
)
from app.services.analytics_service import capture
from app.services.browser import host_client
from app.services.browser.exceptions import (
    BrowserConcurrencyLimit,
    BrowserSessionGone,
    BrowserUnavailableError,
)
from app.services.browser.handoff import (
    await_handoff,
    cancel_handoff,
    create_pending_handoff,
    fail_handoff,
    reply_address,
)
from app.services.browser.jev.secrets import RunSecrets
from app.services.browser.job_events import JOB_TERMINAL_FRAME, publish_job_event
from app.services.browser.job_teller import end_job
from app.services.browser.jobs import (
    clear_job_wait,
    job_cancel_requested,
    job_messages_waiting,
    put_job_state,
    set_job_wait,
    take_job_messages,
)
from app.services.browser.ledger import RunLedger
from app.services.browser.live_view import create_live_view_link
from app.services.browser.replay import create_replay_link
from app.services.browser.run_contract import FinishedRun
from app.services.browser.run_failure import record_run_result
from app.services.browser.runner import (
    BrowserRunConfig,
    BrowserRunnerCallbacks,
    BrowserTaskRunner,
)
from app.services.browser.session import (
    BrowserHostSession,
    LiveSessionState,
    browser_session,
)
from app.services.browser.tasks import BrowserTaskRecord, record_browser_task
from app.services.feature_flags import is_enabled
from app.utils.agent_utils import (
    SubagentStartDetails,
    format_browser_action_entry,
    format_subagent_end_event,
    format_subagent_start_event,
)
from app.utils.background_tasks import spawn_background_task
from app.utils.tool_events import normalize_custom_event
from shared.py.analytics import UserId
from shared.py.analytics.catalog.browser import BrowserTaskFinished
from shared.py.wide_events import log

#: Where one already-shaped stream frame goes: the job's own replayable feed.
FramePublisher = Callable[[dict[str, object]], Awaitable[None]]
#: Builds the result card a run would end on; only called when no ending is on the feed yet.
CardFactory = Callable[[], Awaitable[BrowserResultSnapshot]]
#: Records that the run finished on this result unless the job's ending is recorded already; answers the ending of record.
RecordFinishedFn = Callable[[BrowserResultSnapshot], Awaitable[BrowserJobEnding]]


async def _given(card: BrowserResultSnapshot) -> BrowserResultSnapshot:
    """Return card: the factory for an ending whose card is already built."""
    return card


async def publish_frame_to_job(job_id: str, payload: dict[str, object]) -> None:
    """Normalize a raw frame once, here at the producer, and append it to the job's feed."""
    await publish_job_event(job_id, normalize_custom_event(payload))


class BrowserThreadMirror:
    """Mirrors the browser agent's own actions into the chat's tool thread.

    The card shows what the browser is doing; this shows what it called — every
    action with its arguments, grouped under one "Browser" row exactly like a
    subagent's tool calls, instead of one opaque browser_task row. The group is
    keyed by the browser_task call that started the run, so a client pairs the
    call with its group by id, and a move to the fallback engine keeps it.
    """

    def __init__(self, publish: FramePublisher, tool_call_id: str) -> None:
        self._publish = publish
        self._group = f"{BROWSER_GROUP_PREFIX}{tool_call_id}"
        # "" reads as falsy exactly like None: set while the group is open.
        self._group_id: str | None = None  # pragma: no mutate
        #: Set when the group opens; nothing reads it before then.
        self._started_at: float
        # tool_call_ids of the action rows emitted, so an output only ever
        # lands on a row that exists (an errored step emits no rows).
        self._emitted_ids: set[str] = set()
        # Outputs can arrive before their row: step rows go through a background
        # task that uploads the screenshot first (~1s), while action results
        # arrive synchronously. Buffer early outputs and flush on row arrival.
        self._pending_outputs: dict[str, str] = {}

    def reopen(self, started_at: float) -> None:
        """Take over the group a worker that died opened at started_at (epoch), so its end closes it."""
        self._group_id = self._group
        self._started_at = started_at

    async def mirror(self, snapshot: BrowserCardSnapshot) -> None:
        if isinstance(snapshot, BrowserSessionSnapshot):
            await self._open()
        elif isinstance(snapshot, BrowserStepSnapshot):
            await self._actions(snapshot)
        elif isinstance(snapshot, BrowserResultSnapshot):
            await self._close()

    async def _open(self) -> None:
        if self._group_id:
            return
        self._group_id = self._group
        self._started_at = time()
        await self._publish(
            {
                "subagent_start": format_subagent_start_event(
                    subagent_name="Browser",
                    agent_type="spawned",
                    subagent_id=self._group_id,
                    details=SubagentStartDetails(tool_category=BROWSER_TOOL_CATEGORY),
                )
            }
        )

    async def _actions(self, snapshot: BrowserStepSnapshot) -> None:
        if not self._group_id:
            return
        for position, action in enumerate(snapshot.actions):
            tool_call_id = f"{self._group_id}:{snapshot.index}:{position}"
            self._emitted_ids.add(tool_call_id)
            await self._publish(
                {
                    "tool_data": format_browser_action_entry(
                        name=action.name,
                        inputs=action.inputs,
                        target=action.target,
                        subagent_id=self._group_id,
                        tool_call_id=tool_call_id,
                    )
                }
            )
            buffered = self._pending_outputs.pop(tool_call_id, None)
            if buffered is not None:
                await self._emit_output(tool_call_id, buffered)

    async def results(self, step_index: int, outputs: list[BrowserActionOutput]) -> None:
        """Attach each executed action's result to its row.

        Buffered until the row is emitted when it arrives first — the row's
        background task may still be uploading the step's screenshot.
        """
        if not self._group_id:
            return
        for output in outputs:
            tool_call_id = f"{self._group_id}:{step_index}:{output.position}"
            if tool_call_id in self._emitted_ids:
                await self._emit_output(tool_call_id, output.output)
            else:
                self._pending_outputs[tool_call_id] = output.output

    async def _emit_output(self, tool_call_id: str, output: str) -> None:
        payload = ToolOutputPayload(
            tool_call_id=tool_call_id,
            output=output,
            subagent_id=self._group_id,
        )
        # Every field is a str, so the json and python dump modes agree.
        dumped = payload.model_dump(mode="json")  # pragma: no mutate
        await self._publish({"tool_output": dumped})

    async def _close(self) -> None:
        if not self._group_id:
            return
        await self._publish(
            {
                "subagent_end": format_subagent_end_event(
                    subagent_id=self._group_id,
                    duration_ms=int((time() - self._started_at) * 1000),
                )
            }
        )
        # "" reads as falsy exactly like None.
        self._group_id = None  # pragma: no mutate


def _live_view_owner(request: BrowserJobRequest) -> str | None:
    """Return who a bot-asked run's hand-off link is minted for; None for a run asked on the web, which has the live view."""
    is_bot = request.source_category == SourceCategory.BOT.value
    return request.user_id if is_bot and request.user_id else None


class ProgressEmitter:
    """Publishes each card snapshot into the run's feed, the one path every surface reads the run from.

    Records the published screenshots and captions the history recap reads back
    once the run finishes, and the run's session and its one ending, which a
    cancelled run is ended with.
    """

    def __init__(
        self,
        publish: FramePublisher,
        thread_mirror: BrowserThreadMirror,
        live_view_owner: str | None,
        record_finished: RecordFinishedFn,
    ) -> None:
        self._publish = publish
        self._record_finished = record_finished
        self.thread_mirror = thread_mirror
        self._live_view_owner = live_view_owner
        #: The newest session card, which a note to the user is shown on.
        self._session: BrowserSessionSnapshot | None = None
        # Captions for the recap ("what's going on" per step), keyed by step index.
        self.step_goals: dict[int, str] = {}
        # The screenshots that were published, by step; a step with no photo has none.
        self.step_shots: dict[int, str] = {}
        #: The session the run opened, whose recap a failure still links; None until then.
        # Equivalent mutant: nothing is shot before a session opens, so "" links no recap either.
        self.session_id: str | None = None  # pragma: no mutate
        #: The run's one ending in flight, which a later ending waits on instead of writing its own.
        self._ending: asyncio.Task[BrowserResultSnapshot] | None = None
        #: The result card on the feed, once it is there.
        self._ended: BrowserResultSnapshot | None = None

    async def note(self, text: str) -> None:
        """Show one plain line to the user on the run's session card; before a session opens there is no card to show it on."""
        if self._session is None:
            log.info(f"{LogTag.BROWSER} Browser note before the session opened", note=text)
            return
        await self._show(self._session.model_copy(update={"detail": text}))

    async def emit(self, snapshot: BrowserCardSnapshot) -> None:
        if isinstance(snapshot, BrowserResultSnapshot):
            await self.end(partial(_given, snapshot))
        else:
            await self._show(snapshot)

    async def end(self, card: CardFactory) -> BrowserResultSnapshot:
        """Return the card the job ends on: the one already on the feed, else card() published as the ending of record.

        A run has one. The ending is shielded: a stop's abort landing after the card
        is written waits for it instead of writing a second; card() is only built
        when no ending got out (none started, or one failed or was cut off).
        """
        if self._ending is not None:
            # Waits without raising: the ending's own failure is its first caller's to hear.
            await asyncio.wait({self._ending})
            if self._ended is not None:
                return self._ended
        self._ending = spawn_background_task(self._publish_ending(card), name="browser_job_ending")
        return await asyncio.shield(self._ending)

    async def _publish_ending(self, card: CardFactory) -> BrowserResultSnapshot:
        result = await self._ending_card(await card())
        await self._publish_card(result)
        # On the feed: whatever fails after this, the run ended on this card.
        self._ended = result
        await self._record(result)
        return result

    async def _show(self, snapshot: BrowserCardSnapshot) -> None:
        shown = await self._prepare(snapshot)
        await self._publish_card(shown)
        await self._record(shown)

    async def _prepare(self, snapshot: BrowserCardSnapshot) -> BrowserCardSnapshot:
        """Return the card as it goes out: a pending take-over carries the one link that opens the live browser."""
        match snapshot:
            case BrowserSessionSnapshot():
                self._session = snapshot
            case BrowserHandoffSnapshot(
                status=HandoffStatus.PENDING, mode=HandoffMode.TAKE_OVER, session_id=str(session_id)
            ) if self._live_view_owner:
                # One link per hand-off, revoked when it is settled: only one is ever open.
                link = await create_live_view_link(
                    session_id, self._live_view_owner, snapshot.handoff_id
                )
                return snapshot.model_copy(update={"live_view_url": link})
        return snapshot

    async def _publish_card(self, snapshot: BrowserCardSnapshot) -> None:
        await self._publish({BROWSER_TASK_EVENT: tool_card_data(BROWSER_TASK_EVENT, snapshot)})

    async def _record(self, snapshot: BrowserCardSnapshot) -> None:
        """Mirror the published card into the tool thread and keep what the recap reads back."""
        await self.thread_mirror.mirror(snapshot)
        if isinstance(snapshot, BrowserStepSnapshot):
            if snapshot.goal:
                self.step_goals[snapshot.index] = snapshot.goal
            if snapshot.screenshot is not None:
                self.step_shots[snapshot.index] = snapshot.screenshot

    async def _ending_card(self, result: BrowserResultSnapshot) -> BrowserResultSnapshot:
        """Record that the run finished on result; return the card the job ends on, as its ending of record says.

        The run's end, a stop and the reaper race to record the one ending
        (jobs.record_ending): a run that lost to a stop is shown as stopped,
        since the stop already told the user.
        """
        recorded = await self._record_finished(result)
        if isinstance(recorded, BrowserJobFinished):
            return recorded.result
        if result.status is BrowserSessionStatus.CANCELLED:
            return result
        return result.model_copy(
            update={
                "status": BrowserSessionStatus.CANCELLED,
                "success": False,
                "summary": BROWSER_RUN_CANCELLED_SUMMARY,
            }
        )


def _handoff_snapshot(
    handoff_id: str,
    req: HandoffRequest,
    session: BrowserHostSession,
    status: HandoffStatus,
) -> BrowserHandoffSnapshot:
    return BrowserHandoffSnapshot(
        handoff_id=handoff_id,
        category=req.category,
        reason=req.reason,
        session_id=session.session_id,
        status=status,
        mode=req.mode,
        saves_login=req.category == SensitiveCategory.CREDENTIALS
        and settings.BROWSER_PERSIST_LOGINS,
    )


async def _await_unless_stopped(
    job_id: str, handoff_id: str, timeout_seconds: int
) -> HandoffOutcome:
    """Wait on the handoff the run is paused on; a stop settles it cancelled, whether it came before the wait or during it."""
    await set_job_wait(job_id, handoff_id)
    try:
        # A stop that landed before the wait was recorded found nothing to settle.
        if await job_cancel_requested(job_id):
            await cancel_handoff(handoff_id)
        return await await_handoff(handoff_id, timeout_seconds)
    finally:
        await clear_job_wait(job_id)


async def _fail_when_session_gone(session: BrowserHostSession, handoff_id: str) -> None:
    """End the handoff once the host has lost the paused browser: nobody can finish a step there."""
    await session.gone.wait()
    await fail_handoff(handoff_id, EngineFailure.SESSION_GONE)


async def _run_handoff(
    req: HandoffRequest,
    session: BrowserHostSession,
    *,
    emit: Callable[[BrowserCardSnapshot], Awaitable[None]],
    request: BrowserJobRequest,
) -> HandoffOutcome:
    """Pause the run on the user: a step they finish in the live view, or a question they answer in chat.

    Only the user ends it, by saying they are done or tapping the button; the
    outcome (completed with optional note, cancelled, timed out, or failed with
    the browser) resumes the loop.
    """
    handoff_id = uuid.uuid4().hex
    if req.category == SensitiveCategory.CREDENTIALS:
        # Asked to sign in again here, so an earlier "done" did not leave a login to save.
        try:
            session.forget_login(await _page_url(session))
        except BrowserSessionGone:
            return HandoffOutcome(status=HandoffStatus.FAILED, cause=EngineFailure.SESSION_GONE)
    await create_pending_handoff(
        handoff_id,
        NewHandoff(
            job_id=request.job_id,
            user_id=request.user_id,
            conversation_id=request.conversation_id,
            reason=req.reason,
            reply_to=reply_address(
                request.conversation_id, request.user_id, request.conversation_source
            ),
        ),
    )
    await emit(_handoff_snapshot(handoff_id, req, session, HandoffStatus.PENDING))
    # The job holds the session's lease for its whole life; a browser the host
    # lost meanwhile leaves the user nothing to come back to.
    watch = spawn_background_task(
        _fail_when_session_gone(session, handoff_id), name="browser_handoff_session_watch"
    )
    try:
        outcome = await _await_unless_stopped(
            request.job_id, handoff_id, settings.BROWSER_USE_HANDOFF_TIMEOUT_SECONDS
        )
    except asyncio.CancelledError:
        # Cut off mid-wait (a stop's abort, the worker shutting down): the card and
        # the record must not go on asking the user to finish a step nobody waits for.
        await asyncio.shield(_abandon_handoff(handoff_id, req, session, emit))
        raise
    finally:
        watch.cancel()
    if outcome.status == HandoffStatus.COMPLETED and req.category == SensitiveCategory.CREDENTIALS:
        outcome = await _mark_signed_in(session, outcome)
    log.set_ns(
        "browser",
        handoff_category=req.category.value,
        handoff_result=outcome.status.value,
    )
    await emit(_handoff_snapshot(handoff_id, req, session, outcome.status))
    return outcome


async def _page_url(session: BrowserHostSession) -> str | None:
    """Return the page the session shows now; raises BrowserSessionGone, marking it gone, once the host has lost it."""
    try:
        page = await host_client.get_session(session.session_id, session.host_url)
    except BrowserSessionGone:
        session.gone.set()
        raise
    return page.url


async def _mark_signed_in(session: BrowserHostSession, outcome: HandoffOutcome) -> HandoffOutcome:
    """Record the site the user said they signed in on, so its login is saved; a lost browser ends the handoff with it."""
    try:
        session.mark_authenticated(await _page_url(session))
    except BrowserSessionGone:
        return HandoffOutcome(status=HandoffStatus.FAILED, cause=EngineFailure.SESSION_GONE)
    except BrowserUnavailableError as exc:
        # The run goes on; with the site unknown, no login is saved for it.
        log.warning(
            f"{LogTag.BROWSER} Could not read where the user signed in; their login is not saved",
            error_type=type(exc).__name__,
            browser={"session_id": session.session_id, "operation": "mark_signed_in"},
        )
    return outcome


async def _abandon_handoff(
    handoff_id: str,
    req: HandoffRequest,
    session: BrowserHostSession,
    emit: Callable[[BrowserCardSnapshot], Awaitable[None]],
) -> None:
    status = await cancel_handoff(handoff_id)
    await emit(_handoff_snapshot(handoff_id, req, session, status))


async def _hand_over_to_fallback(
    sessions: contextlib.AsyncExitStack,
    primary: contextlib.AsyncExitStack,
    user_id: str,
    host_url: str,
    url: str | None,
    carried: LiveSessionState | None,
) -> BrowserHostSession:
    """Open the fallback host's session for url, seeded with carried, then release the primary at once.

    The primary holds nothing the run still needs: its logins moved to the
    fallback with its state, and an idle browser only costs the host capacity.
    """
    fallback = await sessions.enter_async_context(
        browser_session(user_id=user_id, host_url=host_url, start_url=url, carried=carried)
    )
    await primary.aclose()
    return fallback


async def persist_run_outcome(
    request: BrowserJobRequest, run: FinishedRun, *, emitter: ProgressEmitter
) -> None:
    """Record analytics + the browser-history row for a finished run.

    A job has no authenticated request context, so the id must be explicit or
    the event lands on an anonymous profile (see analytics conventions in
    CLAUDE.md). The history write is awaited rather than spawned: in the worker
    the task body is the lifetime, and a fire-and-forget write dies with it.
    """
    if not request.user_id:
        return
    result = run.result
    capture(
        UserId(request.user_id),
        BrowserTaskFinished(
            status=result.status.value,
            success=result.success,
            steps=result.steps,
            actions=run.actions,
            duration_ms=run.run_ms,
            source=request.source_category or "web",
            # With success, says whether the fallback engine recovered a run
            # the primary could not finish, and so points at engine gaps.
            engine_fallback=run.engine_fallback,
        ),
    )
    await record_browser_task(
        BrowserTaskRecord(
            user_id=request.user_id,
            conversation_id=request.conversation_id,
            task=request.task,
            session_id=run.session_id,
            source=request.conversation_source.value if request.conversation_source else "",
        ),
        result,
        actions=run.actions,
        step_goals=[emitter.step_goals.get(i, "") for i in range(1, result.steps + 1)],
        step_screenshots=[emitter.step_shots.get(i, "") for i in range(1, result.steps + 1)],
    )


async def _record_finished_run(
    request: BrowserJobRequest, finished: FinishedRun, emitter: ProgressEmitter
) -> None:
    """Record a run that has its result; a failure here is logged and never turns that result into a crash."""
    record_run_result(finished)
    try:
        await persist_run_outcome(request, finished, emitter=emitter)
    except Exception as exc:
        log.error(
            f"{LogTag.BROWSER} Browser run finished but its history was not recorded",
            error_type=type(exc).__name__,
            error=str(exc),
            browser={"job_id": request.job_id},
        )


def hosts_for(engine: BrowserEngine) -> tuple[str, str | None]:
    """Return the host a run that wants engine opens on, and the Chrome host behind it.

    BROWSER_FALLBACK_HOST_URL, when set, is a Chrome host. BROWSER_HOST_URL is the
    primary, whichever engine it runs; its sessions report that engine. Chrome is
    the default engine, Obscura an opt-in one.
    """
    chrome_host = settings.BROWSER_FALLBACK_HOST_URL
    if engine is BrowserEngine.OBSCURA:
        return settings.BROWSER_HOST_URL, chrome_host
    return chrome_host or settings.BROWSER_HOST_URL, None


async def _end_on(
    emitter: ProgressEmitter, status: BrowserSessionStatus, summary: str
) -> BrowserResultSnapshot:
    """Return the card the run ends on: the one it already ended on, else one the job writes now.

    Once a result card is out it is the run's result: a failure after it (a
    teardown, a cancel landing late) never puts a second, contradicting card
    on top. Carries the recap link a finished run gets once a session opened.
    """

    async def _written() -> BrowserResultSnapshot:
        shots = [emitter.step_shots[index] for index in sorted(emitter.step_shots)]
        session_id = emitter.session_id
        return BrowserResultSnapshot(
            status=status,
            success=False,
            summary=summary,
            replay_url=await create_replay_link(session_id, shots) if session_id else None,
        )

    return await emitter.end(_written)


async def close_job_feed(job_id: str) -> None:
    """Close the job's feed, once its last card is on it: what a follower of the feed stops on."""
    await publish_job_event(job_id, JOB_TERMINAL_FRAME)


async def _record_finished(
    request: BrowserJobRequest, result: BrowserResultSnapshot
) -> BrowserJobEnding:
    """Record that the run finished on result, told with it, unless the job's ending is recorded already.

    Kept with the decision, the result outlives a worker that dies before it
    publishes the card or closes the feed.
    """
    return await end_job(request.job_id, BrowserJobFinished(result=result))


def _emitter_for(request: BrowserJobRequest) -> ProgressEmitter:
    emit_frame = partial(publish_frame_to_job, request.job_id)
    return ProgressEmitter(
        emit_frame,
        BrowserThreadMirror(emit_frame, request.tool_call_id),
        _live_view_owner(request),
        partial(_record_finished, request),
    )


async def end_lost_job(state: BrowserJobState, summary: str) -> BrowserResultSnapshot:
    """End a job whose worker died on a failed card, as its own run would have: told, its group closed, its feed ended."""
    emitter = _emitter_for(state.request)
    if state.running_since is not None:
        emitter.thread_mirror.reopen(state.running_since)
    result = await _end_on(emitter, BrowserSessionStatus.FAILED, summary)
    await close_job_feed(state.job_id)
    return result


async def refuse_browser_job(request: BrowserJobRequest, summary: str) -> BrowserResultSnapshot:
    """End a job that must not run at all on a failure card, told like any ending."""
    result = await _end_on(_emitter_for(request), BrowserSessionStatus.FAILED, summary)
    await close_job_feed(request.job_id)
    return result


async def execute_browser_job(
    request: BrowserJobRequest, ledger: RunLedger | None = None
) -> BrowserResultSnapshot:
    """Run one browser task end to end: its last card, its ending told, the end of its feed.

    Every ending publishes a terminal card and closes the feed, a cancellation
    included (a stop's abort, or the worker shutting down), which then propagates.
    A caller that reads the run's ledger (the browser eval) passes its own.
    """
    emitter = _emitter_for(request)
    try:
        result = await _run_job(request, emitter, ledger or RunLedger())
    except asyncio.CancelledError:
        log.fail(BrowserRunFailure.CANCELLED)
        # Nobody holds a tool call to hear this; without it the card stays RUNNING forever.
        await asyncio.shield(_end_cancelled(request, emitter))
        raise
    await close_job_feed(request.job_id)
    return result


async def _end_cancelled(request: BrowserJobRequest, emitter: ProgressEmitter) -> None:
    """End a job whose task was cancelled: on the card the run already ended on, else on a stopped one."""
    if await job_cancel_requested(request.job_id):
        await _end_on(emitter, BrowserSessionStatus.CANCELLED, BROWSER_RUN_CANCELLED_SUMMARY)
    else:
        await _end_on(emitter, BrowserSessionStatus.FAILED, BROWSER_JOB_WORKER_STOPPED_SUMMARY)
    await close_job_feed(request.job_id)


async def _run_job(
    request: BrowserJobRequest, emitter: ProgressEmitter, ledger: RunLedger
) -> BrowserResultSnapshot:
    """Open the browser and run the task; every failure becomes a terminal result card here."""
    if await job_cancel_requested(request.job_id):
        # Stopped while it queued: ARQ is never asked to drop a queued job, so it ends here.
        return await _end_on(emitter, BrowserSessionStatus.CANCELLED, BROWSER_RUN_CANCELLED_SUMMARY)
    full_task = (
        request.task
        if not request.start_url
        else f"{request.task}\n\nStart at: {request.start_url}"
    )
    try:
        engine = (
            BrowserEngine.OBSCURA
            if await is_enabled(FeatureFlag.BROWSER_OBSCURA, request.user_id)
            else BrowserEngine.CHROMIUM
        )
        jev = await is_enabled(FeatureFlag.BROWSER_JEV, request.user_id)
        host_url, fallback_host = hosts_for(engine)
        secrets = RunSecrets(request.secrets)
        async with contextlib.AsyncExitStack() as sessions:
            # Its own stack, so a run handed over to the fallback releases it there and then.
            primary = contextlib.AsyncExitStack()
            sessions.push_async_callback(primary.aclose)
            session = await primary.enter_async_context(
                browser_session(
                    user_id=request.user_id,
                    host_url=host_url,
                    start_url=request.start_url,
                )
            )
            log.set(browser={"session_id": session.session_id})
            # A run that fails before its first card still links the recap of this session.
            emitter.session_id = session.session_id
            log.set_ns("browser", engine=session.engine.value, jev=jev)
            if engine is BrowserEngine.CHROMIUM and session.engine is not BrowserEngine.CHROMIUM:
                # The host says it is not Chrome: a user who never chose Obscura is not run on it.
                raise BrowserUnavailableError(BROWSER_NO_CHROME_HOST)
            await put_job_state(BrowserJobState.of(request, BrowserJobStatus.RUNNING, time()))

            runner = BrowserTaskRunner(
                session=session,
                secrets=secrets,
                callbacks=BrowserRunnerCallbacks(
                    ledger=ledger,
                    emit=emitter.emit,
                    request_handoff=partial(_run_handoff, emit=emitter.emit, request=request),
                    # Only a run the host put on Obscura has anywhere to move to.
                    open_fallback_session=(
                        partial(
                            _hand_over_to_fallback,
                            sessions,
                            primary,
                            request.user_id,
                            fallback_host,
                        )
                        if fallback_host and session.engine is BrowserEngine.OBSCURA
                        else None
                    ),
                    is_cancelled=partial(job_cancel_requested, request.job_id),
                    user_waiting=partial(job_messages_waiting, request.job_id),
                    take_user_messages=partial(take_job_messages, request.job_id),
                    action_results=emitter.thread_mirror.results,
                    note=emitter.note,
                ),
                config=BrowserRunConfig.from_settings(
                    start_url=request.start_url or None,
                    jev=jev,
                ),
                user_id=request.user_id or None,
                root_request_id=request.root_request_id,
            )
            run_t0 = perf_counter()
            returned = await runner.run(full_task)
            # The card the run ended on, as its ending of record left it: a stop that won makes it the stopped card.
            result = await emitter.end(partial(_given, returned))
            finished = FinishedRun(
                result=result,
                session_id=runner.session.session_id,
                actions=runner.ledger.action_count,
                engine_fallback=runner.used_fallback,
                run_ms=round((perf_counter() - run_t0) * 1000),
                failure=runner.failure,
            )
        await _record_finished_run(request, finished, emitter)
        return result
    except BrowserConcurrencyLimit as exc:
        log.warning(f"{LogTag.BROWSER} Browser host at capacity", error=str(exc))
        log.fail(BrowserRunFailure.HOST_AT_CAPACITY)
        return await _end_on(emitter, BrowserSessionStatus.FAILED, str(exc))
    except BrowserUnavailableError as exc:
        log.warning(
            f"{LogTag.BROWSER} Browser session unavailable",
            error_type=type(exc).__name__,
            error=str(exc),
        )
        log.fail(BrowserRunFailure.HOST_UNAVAILABLE)
        return await _end_on(emitter, BrowserSessionStatus.FAILED, str(exc))
    except Exception as exc:
        log.error(
            f"{LogTag.BROWSER} Browser job crashed",
            error_type=type(exc).__name__,
            error=str(exc),
            browser={"job_id": request.job_id},
            exc_info=True,
        )
        log.fail(BrowserRunFailure.RUN_CRASHED)
        return await _end_on(emitter, BrowserSessionStatus.FAILED, BROWSER_JOB_CRASHED_SUMMARY)
