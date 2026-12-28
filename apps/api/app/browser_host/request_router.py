"""Pauses every request one Chrome makes, once, and hands each to the session that made it.

One Chrome serves many users, and a paused request names only its frame. The frame's browser
context says whose it is, and a frame never changes context, so each is looked up once.
"""

from __future__ import annotations

from app.browser_host.cdp_mux import CdpCommandError, CdpFrame, CdpMux
from app.browser_host.cdp_shapes import FrameTree, TargetInfo, TargetList
from app.browser_host.held_sends import READS, REQUEST_PAUSED, HeldSends, Press
from app.constants.log_tags import LogTag
from app.utils.background_tasks import spawn_background_task
from shared.py.wide_events import log

#: Every kind of target, workers included: the default leaves some out.
_EVERY_TARGET = {"filter": [{}]}
_PAGE_TYPE = "page"


class RequestRouter:
    """One engine's paused requests, routed to the sessions registered with it."""

    def __init__(self, root: CdpMux) -> None:
        self._root = root
        # browser context id -> its session's held requests.
        self._sessions: dict[str, HeldSends] = {}
        # frame (or worker) id -> the browser context it lives in.
        self._contexts: dict[str, str] = {}

    async def start(self) -> None:
        """Pause the engine's requests from now to its end."""
        self._root.subscribe(self._note)
        await self._root.send_raw("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})

    def register(self, context_id: str, sends: HeldSends) -> None:
        self._sessions[context_id] = sends

    def unregister(self, context_id: str) -> None:
        """Forget a session that ended, and every frame of its context."""
        self._sessions.pop(context_id, None)
        self._contexts = {f: c for f, c in self._contexts.items() if c != context_id}

    def _note(self, frame: CdpFrame) -> None:
        if frame.get("method") != REQUEST_PAUSED or "sessionId" in frame:
            return
        params = frame["params"]
        # Whose press it may be is settled now, before a lookup lets another one happen.
        presses = {context: sends.press for context, sends in self._sessions.items()}
        context = self._contexts.get(params["frameId"])
        if context is not None:
            self._hand(context, params, presses)
        elif params["request"]["method"] in READS and not any(presses.values()):
            self._release(params)
        else:
            spawn_background_task(self._find_then_hand(params, presses))

    def _hand(self, context: str, params: CdpFrame, presses: dict[str, Press | None]) -> None:
        sends = self._sessions.get(context)
        if sends is None:
            # No session holds this context's requests: it ended, or is still being opened.
            self._release(params)
            return
        sends.take(params, presses.get(context))

    async def _find_then_hand(self, params: CdpFrame, presses: dict[str, Press | None]) -> None:
        context = await self._context_of(params["frameId"])
        if context is not None:
            self._hand(context, params, presses)
            return
        if params["request"]["method"] in READS or not any(presses.values()):
            self._release(params)
            return
        # It may be what a user's press sends, and nobody can judge it for them.
        log.warning(
            f"{LogTag.BROWSER} a request of no known session was dropped",
            kind=params["resourceType"],
        )
        self._tell("Fetch.failRequest", {**_named(params), "errorReason": "Aborted"})

    async def _context_of(self, frame_id: str) -> str | None:
        """Return the browser context a frame lives in, remembering every one the engine lists."""
        reply = await self._root.send_raw("Target.getTargets", _EVERY_TARGET)
        targets = TargetList.model_validate(reply).target_infos
        for target in targets:
            if target.browser_context_id is not None:
                self._contexts[target.target_id] = target.browser_context_id
        if frame_id not in self._contexts:
            await self._read_inner_frames(targets)
        return self._contexts.get(frame_id)

    async def _read_inner_frames(self, targets: list[TargetInfo]) -> None:
        """Learn the frames that share their page's process, which are no targets of their own."""
        for page in targets:
            context = page.browser_context_id
            if page.type != _PAGE_TYPE or context is None or context not in self._sessions:
                continue
            try:
                session = await self._root.attach(page.target_id, _ignore)
                reply = await self._root.send_raw("Page.getFrameTree", {}, session)
                await self._root.detach(session)
            except CdpCommandError:
                # The page closed under the read: its frames went with it.
                continue
            frames = FrameTree.model_validate(reply).frame_tree.frame_ids()
            self._contexts.update(dict.fromkeys(frames, context))

    def _release(self, params: CdpFrame) -> None:
        self._tell("Fetch.continueRequest", _named(params))

    def _tell(self, method: str, params: CdpFrame) -> None:
        spawn_background_task(tell(self._root, method, params))


async def tell(mux: CdpMux, method: str, params: CdpFrame) -> None:
    """Release or drop a paused request; one its page gave up on first needs neither."""
    try:
        await mux.send_raw(method, params)
    except CdpCommandError:
        return


def _named(params: CdpFrame) -> CdpFrame:
    return {"requestId": params["requestId"]}


def _ignore(_frame: CdpFrame) -> None:
    """Swallow the events of a page attached only to read its frames."""
