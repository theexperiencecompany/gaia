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
from collections.abc import Callable
import json
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from pydantic import JsonValue

from app.browser_host.cdp_mux import CdpFrame
from app.browser_host.cdp_policy import (
    BATCH_METHOD,
    NAVIGATE_METHOD,
    REQUEST_WILL_BE_SENT,
    WITHHELD_EVENTS,
    WITHHELD_REQUEST_FIELDS,
    CdpRule,
    rule_for,
)
from app.browser_host.gate_records import Refusal
from app.browser_host.proxy_gate import CdpGate, OpenDialog, is_side_effect_reply, refusal_reply
from app.browser_host.pumps import pump_until_first_close
from app.config.browser_host_settings import browser_host_settings
from app.constants.log_tags import LogTag
from app.services.browser.secrets import value_masker
from app.utils.background_tasks import spawn_background_task
from app.utils.url_safety import assert_public_http_url, http_origin
from shared.py.wide_events import log

if TYPE_CHECKING:
    from fastapi import WebSocket

    from app.browser_host.host import BrowserHost, HostSession

# Downstream events that leak other contexts unless filtered by browserContextId.
_CONTEXT_SCOPED_EVENTS = frozenset(
    {
        "Target.attachedToTarget",
        "Target.targetCreated",
        "Target.targetInfoChanged",
    }
)

# Network.setBlockedURLs filters subresources only and does not stop a top-level
# navigation, so file:///etc/passwd and chrome:// are refused here, before the engine.
_ALLOWED_NAVIGATION_SCHEMES = frozenset({"http", "https"})
_CREATE_TARGET_METHOD = "Target.createTarget"
_NAVIGATION_METHODS = frozenset({NAVIGATE_METHOD, _CREATE_TARGET_METHOD})
# The engine's inert blank page, the one non-web URL the host itself opens.
_BLANK_URL = "about:blank"
# The load signal that closes a navigation's timing (see metrics.py).
_LOAD_EVENT_METHOD = "Page.loadEventFired"
#: The commands a Gaia.batch may carry: input, focus and page reads, never navigation or another batch.
_BATCHABLE = frozenset(
    {
        "Input.dispatchMouseEvent",
        "Input.dispatchKeyEvent",
        "Input.insertText",
        "DOM.focus",
        "DOM.scrollIntoViewIfNeeded",
        "DOM.getBoxModel",
        "Runtime.evaluate",
        "Runtime.callFunctionOn",
    }
)
_CONTEXT_PARAM = "browserContextId"
_TARGET_INFOS = "targetInfos"
_ACTIVATE_TARGET_METHOD = "Target.activateTarget"
_SET_AUTO_ATTACH_METHOD = "Target.setAutoAttach"
# Frames the engine may get ahead of a slow client by before the proxy gives up on
# it: the mux sink cannot block, and a dropped frame desynchronises the client for good.
_DOWNSTREAM_BACKLOG_LIMIT = 10_000

_CONTEXT_LIFECYCLE_REFUSAL = "the host owns context lifecycle (one context per session)"
_BROWSER_WIDE_REFUSAL = "it reaches past this session's browser context"
# Every method this proxy refuses outright, keyed to the reason the client is
# told: one table, so a method can never be refused without one.
_REFUSAL_REASONS: dict[str, str] = {
    # Downloads are denied per context at creation; browser-use's DownloadsWatchdog would undo it.
    "Browser.setDownloadBehavior": "downloads are denied for this session",
    "Page.setDownloadBehavior": "downloads are denied for this session",
    # A client minting contexts grows memory unreaped; one disposing them could end a sibling's.
    "Target.createBrowserContext": _CONTEXT_LIFECYCLE_REFUSAL,
    "Target.disposeBrowserContext": _CONTEXT_LIFECYCLE_REFUSAL,
    "Target.getBrowserContexts": _BROWSER_WIDE_REFUSAL,
    "Browser.close": _BROWSER_WIDE_REFUSAL,
    "Browser.crash": _BROWSER_WIDE_REFUSAL,
    "Browser.crashGpuProcess": _BROWSER_WIDE_REFUSAL,
}


class _ClientTooSlow(RuntimeError):
    """Raised when the client falls further behind the engine than the backlog allows."""


def _navigation_url(message: dict[str, Any]) -> str | None:
    """Return the URL a navigation command opens, or None when it is not one or opens the blank page."""
    if message.get("method") not in _NAVIGATION_METHODS:
        return None
    params = message.get("params")
    if not isinstance(params, dict):
        return None
    url = params.get("url")
    # An empty URL opens the blank page too.
    if not isinstance(url, str) or not url or url == _BLANK_URL:
        return None
    return url


def _refused_navigation_url(message: dict[str, Any]) -> str | None:
    """Return the URL to refuse when this command navigates anywhere but an explicit http(s) URL."""
    url = _navigation_url(message)
    if url is None:
        return None
    # CDP navigations take absolute URLs only; a scheme-less string is not resolved
    # against the current page, so it is refused like any foreign scheme.
    if urlsplit(url).scheme.lower() not in _ALLOWED_NAVIGATION_SCHEMES:
        return url
    return None


def _refusal_reason(message: dict[str, Any]) -> str | None:
    """Why this client command must not reach the engine, or None to forward or gate it."""
    method = message.get("method")
    if isinstance(method, str) and method in _REFUSAL_REASONS:
        return f"{method} refused: {_REFUSAL_REASONS[method]}"
    if rule_for(method) is CdpRule.REFUSE:
        return f"{method} refused: not available to the sandbox"
    url = _refused_navigation_url(message)
    if url is not None:
        return f"navigation to {url} refused: only http and https URLs are allowed"
    return None


async def _refused_private_target(message: dict[str, Any]) -> str | None:
    """Why this navigation must not reach the engine: its host resolves to a non-public address.

    The engine resolves the name again itself, so this cannot stop DNS rebinding;
    Obscura's own resolver guard and the egress firewall are what hold there, and
    for the in-page redirects and subresources that never pass this proxy. Only the
    exact origins a test stack allows (never set in production) skip the check.
    """
    url = _navigation_url(message)
    if url is None:
        return None
    allowed = browser_host_settings.BROWSER_HOST_ALLOW_PRIVATE_ORIGINS
    try:
        if allowed and http_origin(url) in allowed:
            return None
        await assert_public_http_url(url)
    except ValueError as exc:
        return f"navigation to {url} refused: {exc}"
    return None


def _refusal_reply(message_id: int | None, reason: str) -> str:
    """Build a CDP error reply, so a refused command fails the caller instead of hanging it."""
    return json.dumps(refusal_reply(message_id, reason))


def _event_context_id(params: dict[str, Any]) -> str | None:
    target_info = params.get("targetInfo")
    if isinstance(target_info, dict):
        ctx = target_info.get(_CONTEXT_PARAM)
        return ctx if isinstance(ctx, str) else None
    return None


def _rewrite_upstream(
    message: dict[str, Any], context_id: str, gettargets_ids: set[int]
) -> dict[str, Any]:
    """Client -> engine: pin new pages to this context; track getTargets ids."""
    method = message.get("method")
    if method == "Target.getTargets":
        message_id = message.get("id")
        if isinstance(message_id, int):
            gettargets_ids.add(message_id)
    elif method == _CREATE_TARGET_METHOD:
        params = message.setdefault("params", {})
        # Pinned even over a client-supplied id: a page opened in the default or a
        # foreign context would act inside a jar another tenant shares.
        if isinstance(params, dict):
            params[_CONTEXT_PARAM] = context_id
    elif method == _SET_AUTO_ATTACH_METHOD and "sessionId" not in message:
        params = message.get("params")
        # Browser-wide it reaches other sessions' new pages too, and a page paused there never resumes.
        if isinstance(params, dict):
            params["waitForDebuggerOnStart"] = False
    return message


def _filter_downstream(
    message: dict[str, Any], context_id: str, gettargets_ids: set[int]
) -> dict[str, Any] | None:
    """Engine -> client: trim getTargets, drop cross-context events. None = drop."""
    message_id = message.get("id")
    if isinstance(message_id, int) and message_id in gettargets_ids:
        gettargets_ids.discard(message_id)
        result = message.get("result")
        if isinstance(result, dict) and isinstance(result.get(_TARGET_INFOS), list):
            result[_TARGET_INFOS] = [
                ti for ti in result[_TARGET_INFOS] if ti.get(_CONTEXT_PARAM) == context_id
            ]
        return message

    method = message.get("method")
    if method in WITHHELD_EVENTS:
        return None
    if method == REQUEST_WILL_BE_SENT:
        request = message["params"]["request"]
        for field in WITHHELD_REQUEST_FIELDS:
            request.pop(field, None)
    if method in _CONTEXT_SCOPED_EVENTS:
        event_ctx = _event_context_id(message.get("params", {}))
        if event_ctx is not None and event_ctx != context_id:
            return None
    return message


def without_secrets(value: JsonValue, secrets: set[str]) -> JsonValue:
    """Return value with every secret masked in its strings, its JSON shape untouched.

    A page script can read a field's value back, and the sandbox never holds a secret.
    """
    return _masked_json(value, value_masker(frozenset(secrets)))


def _masked_json(value: JsonValue, mask: Callable[[str], str]) -> JsonValue:
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, dict):
        return {key: _masked_json(item, mask) for key, item in value.items()}
    if isinstance(value, list):
        return [_masked_json(item, mask) for item in value]
    return value


def _note_command(host: BrowserHost, session: HostSession, message: dict[str, Any]) -> None:
    """Record what a forwarded command tells the host: navigation timing, a new page, a tab brought forward."""
    method = message.get("method")
    if method == NAVIGATE_METHOD:
        host.note_navigation_started(session.session_id)
    elif method == _CREATE_TARGET_METHOD:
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
        self.gate = CdpGate(session.mux, session.gate, session.secret_documents)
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
            reason = _refusal_reason(message)
            reason = reason or await _refused_private_target(message)
            if reason is not None:
                await self._refuse(message, reason)
                continue
            rule = rule_for(message.get("method"))
            if rule in (CdpRule.FORWARD, CdpRule.NAVIGATE):
                _note_command(self.host, self.session, message)
                await self.session.mux.forward(
                    _rewrite_upstream(message, self.session.context_id, self.gettargets_ids),
                    self.enqueue,
                )
                continue
            # A gated command reads the page first; its own task keeps the reads off this loop.
            task = spawn_background_task(self._answer_gated(message))
            self.gated.add(task)
            task.add_done_callback(self.gated.discard)

    async def _answer_gated(self, message: CdpFrame) -> None:
        if message.get("method") == BATCH_METHOD:
            reply = await self._run_batch(message)
        else:
            reply = await self._run_gated(message)
        reply["id"] = message.get("id")
        self.enqueue(reply)

    async def _run_gated(self, message: CdpFrame) -> CdpFrame:
        """Run one gated command (or a batch's command) and return the reply it earns."""
        mux = self.session.mux
        rule = rule_for(message.get("method"))
        if rule is CdpRule.RELOAD:
            load = await self.gate.as_fresh_load(message)
            if isinstance(load, Refusal):
                self._log_refusal(message, load.summary)
                return refusal_reply(None, f"{load.summary}: {load.kind.value}", load)
            _note_command(self.host, self.session, load)
            return await mux.exchange(load)
        if rule is CdpRule.EVALUATE:
            held = await self.gate.hold_secret_read(message)
            if held is not None:
                self._log_refusal(message, held.summary)
                return refusal_reply(None, f"{held.summary}: {held.kind.value}", held)
            outbound, guarded = self.gate.prepare_evaluation(message)
            reply = await mux.exchange(outbound)
            if guarded and is_side_effect_reply(reply):
                refusal = await self.gate.refuse_side_effect(message)
                self._log_refusal(message, refusal.summary)
                return refusal_reply(None, f"{refusal.summary}: {refusal.kind.value}", refusal)
            return reply
        refusal = await self.gate.check(message)
        if refusal is not None:
            self._log_refusal(message, refusal.summary)
            return refusal_reply(None, f"{refusal.summary}: {refusal.kind.value}", refusal)
        try:
            return await mux.exchange(message)
        finally:
            self.gate.dispatched(message)

    async def _run_batch(self, message: CdpFrame) -> CdpFrame:
        """Run a batch's commands in order under the gate; stop at the first error or a dialog one opens."""
        params = message.get("params")
        commands = params.get("commands") if isinstance(params, dict) else None
        if not isinstance(commands, list):
            return refusal_reply(None, f"{BATCH_METHOD} needs a list of commands")
        replies: list[CdpFrame] = []
        for command in commands:
            method = command.get("method") if isinstance(command, dict) else None
            if method not in _BATCHABLE:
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
            forward = _filter_downstream(frame, self.session.context_id, self.gettargets_ids)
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
        await self.client_ws.send_text(
            _refusal_reply(refused_id if isinstance(refused_id, int) else None, reason)
        )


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
