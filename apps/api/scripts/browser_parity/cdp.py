"""A minimal CDP client that drives Chrome and Obscura the same way."""

import asyncio
import json
from typing import Any

import httpx
import websockets


class CdpBrowser:
    """One CDP connection to a browser's root endpoint."""

    def __init__(self, port: int) -> None:
        self.port = port
        self._ws: Any = None
        self._next_id = 0

    async def __aenter__(self) -> "CdpBrowser":
        async with httpx.AsyncClient() as http:
            version = await http.get(f"http://127.0.0.1:{self.port}/json/version", timeout=10)
        # No keepalive pings: an engine busy laying out a page answers nothing for
        # a while, and a ping timeout would drop the connection mid-load.
        self._ws = await websockets.connect(
            version.json()["webSocketDebuggerUrl"], max_size=None, ping_interval=None
        )
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._ws.close()

    async def call(
        self,
        method: str,
        events: list[dict[str, Any]],
        session: str | None = None,
        **params: object,
    ) -> dict[str, Any]:
        self._next_id += 1
        message: dict[str, Any] = {"id": self._next_id, "method": method, "params": params}
        if session:
            message["sessionId"] = session
        await self._ws.send(json.dumps(message))
        while True:
            reply = json.loads(await self._ws.recv())
            if reply.get("id") == self._next_id:
                if "error" in reply:
                    raise RuntimeError(f"{method}: {reply['error'].get('message')}")
                return dict(reply.get("result") or {})
            if "method" in reply:
                events.append(reply)

    async def drain(self, seconds: float, events: list[dict[str, Any]]) -> None:
        loop = asyncio.get_running_loop()
        end = loop.time() + seconds
        while (left := end - loop.time()) > 0:
            try:
                reply = json.loads(await asyncio.wait_for(self._ws.recv(), timeout=left))
            except TimeoutError:
                return
            if "method" in reply:
                events.append(reply)


def _error_text(event: dict[str, Any]) -> str:
    """What an uncaught exception or console error said; empty for any other event."""
    params = event.get("params") or {}
    if event.get("method") == "Runtime.exceptionThrown":
        details = params.get("exceptionDetails") or {}
        thrown = details.get("exception") or {}
        return str(thrown.get("description") or details.get("text", ""))
    if event.get("method") == "Runtime.consoleAPICalled" and params.get("type") == "error":
        return " ".join(str(a.get("value") or a.get("description") or "") for a in params["args"])
    return ""


def page_errors(events: list[dict[str, Any]]) -> list[str]:
    """Distinct uncaught exceptions and console errors, first line each."""
    texts = [_error_text(event).strip() for event in events]
    return list(dict.fromkeys(text.splitlines()[0][:220] for text in texts if text))


async def await_endpoint(port: int) -> None:
    async with httpx.AsyncClient() as http:
        for _ in range(100):
            try:
                (
                    await http.get(f"http://127.0.0.1:{port}/json/version", timeout=1)
                ).raise_for_status()
                return
            except httpx.HTTPError:
                await asyncio.sleep(0.2)
    raise RuntimeError(f"no CDP endpoint on port {port}")
