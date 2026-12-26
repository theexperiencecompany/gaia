"""Per-session CDP filtering proxy: the sandbox sees and touches only its own context.

The model's Python (browser-use in the user's sandbox) attaches to WS /cdp/{session_id}
believing it owns the whole browser; one engine holds every user's context. This proxy:

  * forwards only what cdp_policy.py names; gated commands pass proxy_gate.py (final and
    user-only steps, side-effect-free page JavaScript unless that exact code is permitted),
  * runs Gaia.batch's commands here, in order, each under the same rules,
  * trims targets to this session's context and pins context-scoped commands to it,
  * refuses browser-wide commands and navigations to anything but public http(s) URLs,
  * masks every secret GAIA typed out of what the sandbox reads.

The live view and the host's own page session share this connection but own their
sessions on the mux, so their frames never reach this client.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
import json
from typing import TYPE_CHECKING, Any

from app.browser_host.cdp_mux import CdpCommandError, CdpFrame, CDPTimeoutError
from app.browser_host.cdp_policy import (
    BATCHABLE,
    NAVIGATE_METHOD,
    SCREENSHOT_METHOD,
    CdpRule,
    rule_for,
)
from app.browser_host.cdp_shapes import CommandParams, OpenDialog
from app.browser_host.context_filter import (
    CREATE_TARGET_METHOD,
    filter_downstream,
    refusal_reason,
    refused_private_target,
    rewrite_upstream,
    without_secrets,
)
from app.browser_host.gate_records import Refusal
from app.browser_host.proxy_gate import CdpGate, refusal_reply
from app.browser_host.pumps import pump_until_first_close
from app.browser_host.sandbox_wire import BATCH_METHOD, MOUSE_METHOD, MOUSE_PRESSED
from app.constants.log_tags import LogTag
from app.utils.background_tasks import spawn_background_task
from shared.py.wide_events import log

if TYPE_CHECKING:
    from fastapi import WebSocket

    from app.browser_host.host import BrowserHost, HostSession

# The load signal that closes a navigation's timing (see metrics.py).
_LOAD_EVENT_METHOD = "Page.loadEventFired"
_ACTIVATE_TARGET_METHOD = "Target.activateTarget"
# Frames the engine may get ahead of a slow client by before the proxy gives up on
# it: the mux sink cannot block, and a dropped frame desynchronises the client for good.
_DOWNSTREAM_BACKLOG_LIMIT = 10_000


class _ClientTooSlow(RuntimeError):
    """Raised when the client falls further behind the engine than the backlog allows."""


def _note_command(host: BrowserHost, session: HostSession, message: dict[str, Any]) -> None:
    """Record what a forwarded command tells the host: navigation timing, a new page, a tab brought forward."""
    method = message.get("method")
    if method == NAVIGATE_METHOD:
        host.note_navigation_started(session.session_id)
    elif method == CREATE_TARGET_METHOD:
        host.note_page_created(session.session_id)
    elif method == _ACTIVATE_TARGET_METHOD:
        target_id = (message.get("params") or {}).get("targetId")
        if isinstance(target_id, str):
            host.note_focus(session.session_id, target_id)


class _Bridge:
    """One client socket bridged to its session's engine connection, filtered to one context and gated."""

    def __init__(self, host: BrowserHost, session: HostSession, client_ws: WebSocket) -> None:
        self.host = host
        self.session = session
        self.client_ws = client_ws
        self.gate = CdpGate(session.mux, session.gate, session.secret_documents, self._send)
        self.gettargets_ids: set[int] = set()
        self.downstream: asyncio.Queue[dict[str, Any]] = asyncio.Queue(
            maxsize=_DOWNSTREAM_BACKLOG_LIMIT
        )
        self.overflowed = asyncio.Event()
        self.gated: set[asyncio.Task[None] | asyncio.Task[CdpFrame]] = set()

    def enqueue(self, frame: dict[str, Any]) -> None:
        """Hand a frame to the drain task; runs inside the mux read loop, so it never awaits."""
        try:
            self.downstream.put_nowait(frame)
        except asyncio.QueueFull:
            self.overflowed.set()

    async def client_to_engine(self) -> None:
        """Forward each client command as its rule says: refused, forwarded, or gated in its own task."""
        while True:
            message = json.loads(await self.client_ws.receive_text())
            reason = refusal_reason(message)
            reason = reason or await refused_private_target(message)
            if reason is not None:
                await self._refuse(message, reason)
                continue
            if message.get("method") == SCREENSHOT_METHOD:
                self._run_apart(self._answer_screenshot(message))
                continue
            rule = rule_for(message.get("method"))
            if rule in (CdpRule.FORWARD, CdpRule.NAVIGATE):
                _note_command(self.host, self.session, message)
                await self.session.mux.forward(
                    rewrite_upstream(message, self.session.context_id, self.gettargets_ids),
                    self.enqueue,
                )
                continue
            # A gated command reads the page first; its own task keeps the reads off this loop.
            self._run_apart(self._answer_gated(message))

    def _run_apart(self, answering: Coroutine[object, object, None]) -> None:
        task = spawn_background_task(answering)
        self.gated.add(task)
        task.add_done_callback(self.gated.discard)

    async def _answer_screenshot(self, message: CdpFrame) -> None:
        """Take a screenshot over the host's own session on the page: over another, Chrome drops the size the host holds it at."""
        client_session = message.get("sessionId")
        target = self.gate.page_of(client_session) if isinstance(client_session, str) else None
        try:
            if target is not None:
                message = {**message, "sessionId": await self.session.questions.watch(target)}
            reply = await self.session.mux.exchange(message)
        except (CdpCommandError, CDPTimeoutError) as exc:
            # The page closed as it was asked for: the caller hears so instead of waiting.
            reply = refusal_reply(None, f"No screenshot: {type(exc).__name__}")
        reply["id"] = message.get("id")
        if isinstance(client_session, str):
            reply["sessionId"] = client_session
        self.enqueue(reply)

    async def _answer_gated(self, message: CdpFrame) -> None:
        if message.get("method") == BATCH_METHOD:
            reply = await self._run_batch(message)
        else:
            reply = await self._run_gated(message)
        reply["id"] = message.get("id")
        self.enqueue(reply)

    async def _run_gated(self, message: CdpFrame) -> CdpFrame:
        """Run one gated command (or a batch's command) under the gate and return the reply it earns."""
        outcome = await self.gate.run(message)
        if not isinstance(outcome, Refusal):
            if message.get("method") == MOUSE_METHOD and "error" not in outcome:
                self._note_pointer(message)
            return outcome
        self._log_refusal(message, outcome.summary)
        return refusal_reply(None, f"{outcome.summary}: {outcome.kind.value}", outcome)

    def _note_pointer(self, message: CdpFrame) -> None:
        """Record where a mouse command the engine accepted pointed, for the live view's cursor."""
        params = CommandParams.model_validate(message.get("params") or {})
        self.session.move_pointer(params.x, params.y, pressed=params.type == MOUSE_PRESSED)

    async def _send(self, frame: CdpFrame) -> CdpFrame:
        """Send a command the gate let through, noting what it tells the host (a reload's load)."""
        _note_command(self.host, self.session, frame)
        return await self.session.mux.exchange(frame)

    async def _run_batch(self, message: CdpFrame) -> CdpFrame:
        """Run a batch's commands in order under the gate; stop at the first error or a dialog one opens."""
        params = message.get("params")
        commands = params.get("commands") if isinstance(params, dict) else None
        if not isinstance(commands, list):
            return refusal_reply(None, f"{BATCH_METHOD} needs a list of commands")
        replies: list[CdpFrame] = []
        for command in commands:
            method = command.get("method") if isinstance(command, dict) else None
            if method not in BATCHABLE:
                replies.append(refusal_reply(None, f"{method} cannot run in a batch"))
                break
            inner: CdpFrame = {"method": method, "params": command.get("params") or {}}
            # A command naming no session acts on the page the batch itself was sent to.
            session = command.get("sessionId", message.get("sessionId"))
            if isinstance(session, str):
                inner["sessionId"] = session
            reply = await self._run_until_dialog(inner)
            replies.append({k: v for k, v in reply.items() if k in ("result", "error", "dialog")})
            if "error" in reply or "dialog" in reply:
                break
        return {"result": {"replies": replies}}

    async def _run_until_dialog(self, command: CdpFrame) -> CdpFrame:
        """Run a batch command; answer with the dialog instead when one opens while Chrome holds its reply."""
        opened = self.gate.next_dialog()
        running = asyncio.ensure_future(self._run_gated(command))
        racing: list[asyncio.Task[CdpFrame] | asyncio.Future[OpenDialog]] = [running, opened]
        await asyncio.wait(racing, return_when=asyncio.FIRST_COMPLETED)
        if running.done():
            opened.cancel()
            return running.result()
        # Chrome answers the command once the dialog is handled; that late reply has no one to go to.
        self.gated.add(running)
        running.add_done_callback(self.gated.discard)
        dialog = opened.result()
        return {"dialog": {"type": dialog.type, "message": dialog.message}}

    async def engine_to_client(self) -> None:
        """Forward each queued engine frame this context may see back to the client."""
        while True:
            frame = await self.downstream.get()
            if frame.get("method") == _LOAD_EVENT_METHOD:
                self.host.note_navigation_finished(self.session.session_id)
            self.gate.note_event(frame)
            forward = filter_downstream(frame, self.session.context_id, self.gettargets_ids)
            if forward is not None:
                secrets = self.session.typed_secrets
                await self.client_ws.send_text(
                    json.dumps(without_secrets(forward, secrets) if secrets else forward)
                )

    async def give_up_on_a_slow_client(self) -> None:
        await self.overflowed.wait()
        raise _ClientTooSlow(f"client fell {_DOWNSTREAM_BACKLOG_LIMIT} frames behind the engine")

    def _log_refusal(self, message: dict[str, Any], reason: str) -> None:
        log.warning(
            f"{LogTag.BROWSER} browser cdp command refused",
            error_type="RefusedCdpCommand",
            browser={
                "session_id": self.session.session_id,
                "method": message.get("method"),
                "reason": reason,
            },
        )

    async def _refuse(self, message: dict[str, Any], reason: str) -> None:
        self._log_refusal(message, reason)
        refused_id = message.get("id")
        # A refused command gets an error reply, so it fails the caller instead of hanging it.
        reply = refusal_reply(refused_id if isinstance(refused_id, int) else None, reason)
        await self.client_ws.send_text(json.dumps(reply))


async def run_cdp_proxy(host: BrowserHost, session: HostSession, client_ws: WebSocket) -> None:
    """Bridge a browser-use client socket to the session's engine connection, filtered to one context."""
    bridge = _Bridge(host, session, client_ws)
    unsubscribe = session.mux.subscribe(bridge.enqueue)
    try:
        await pump_until_first_close(
            bridge.client_to_engine(),
            bridge.engine_to_client(),
            bridge.give_up_on_a_slow_client(),
            session.mux.wait_closed(),
            sockets=(client_ws,),
        )
    finally:
        unsubscribe()
        for task in bridge.gated:
            task.cancel()
        await bridge.gate.close()
    log.set(browser={"session_id": session.session_id, "operation": "cdp_proxy_closed"})
    log.info(f"{LogTag.BROWSER} browser cdp proxy closed")
