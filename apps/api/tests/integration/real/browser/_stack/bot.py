"""The stack's Telegram bot: the real TypeScript bot pipeline, run by gaia-sim serve, and what it shows each chat.

The bot is libs/shared/ts/src/bots (its follower, browser-progress and outbound
consumer) inside the harness adapter emulating Telegram (apps/bots/harness), the
one owner of how a browser run reads in a chat. A scenario sends each message
through it, as a person types into Telegram, and reads the chats it renders from
its JSONL transcript. It is the one consumer of the stack's outbound queue,
as the real bot is, so the browser stack runs one stack at a time per broker.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path
import secrets
import shutil
from typing import Any

import aio_pika
import httpx
import pytest

from app.constants.chat import ConversationSource
from app.constants.outbound import OUTBOUND_QUEUES
from tests.helpers import pick_free_port
from tests.integration.real.browser._stack.processes import (
    API_ROOT,
    StackProcess,
    child_environment,
)
from tests.integration.real.browser._stack.transcript import Transcript, destination_of

_HARNESS_DIR = API_ROOT.parents[1] / "apps" / "bots" / "harness"
_PLATFORM = ConversationSource.TELEGRAM
_OUTBOUND = OUTBOUND_QUEUES[_PLATFORM]
_POLL_SECONDS = 0.1
#: How long one message may take to be posted; its answer is read from the transcript.
_POST_SECONDS = 60.0
#: Unset for the bot: its config loader would fill an empty one from Infisical or apps/bots/.env.
_FENCED = (
    "INFISICAL_MACHINE_IDENTITY_CLIENT_ID",
    "INFISICAL_MACHINE_IDENTITY_CLIENT_SECRET",
    "INFISICAL_PROJECT_ID",
    "POSTHOG_PROJECT_TOKEN",
)


def _pnpm() -> str:
    found = shutil.which("pnpm")
    if not found:
        pytest.fail("the browser stack runs the real bot through pnpm, which is not on PATH")
    return found


class SimBot:
    """The bot process and the chats it rendered, one transcript per chat."""

    def __init__(
        self, *, api_url: str, frontend_url: str, bot_key: str, rabbitmq_url: str, log_dir: Path
    ) -> None:
        self.control_port = pick_free_port()
        self.out_path = log_dir / "bot-transcript.jsonl"
        self.rabbitmq_url = rabbitmq_url
        self._read_at = 0
        self._chats: dict[str, Transcript] = {}
        self._tail: asyncio.Task[None] | None = None
        self._stopping = asyncio.Event()
        self._env = child_environment(
            {
                "GAIA_API_URL": api_url,
                "GAIA_BOT_API_KEY": bot_key,
                "FRONTEND_URL": frontend_url,
                "BOT_LOG_HASH_SECRET": secrets.token_hex(32),
                "RABBITMQ_URL": rabbitmq_url,
                **dict.fromkeys(_FENCED, ""),
            }
        )
        self._api_url = api_url
        self._log_path = log_dir / "bot.log"
        self.process: StackProcess | None = None

    @property
    def _control(self) -> str:
        return f"http://127.0.0.1:{self.control_port}"

    async def start(self) -> None:
        """Start the bot and wait until it answers on its control port."""
        process = self.process = StackProcess(
            name="bot",
            argv=[
                _pnpm(),
                "--dir",
                str(_HARNESS_DIR),
                "exec",
                "tsx",
                "src/cli.ts",
                "serve",
                "--emulate",
                _PLATFORM.value,
                "--api",
                self._api_url,
                "--control-port",
                str(self.control_port),
                "--out",
                str(self.out_path),
            ],
            env=self._env,
            log_path=self._log_path,
        )
        process.start()

        async def answers() -> bool:
            try:
                async with httpx.AsyncClient(timeout=5) as client:
                    return (await client.post(f"{self._control}/settle")).status_code == 200
            except httpx.TransportError:
                return False

        await process.wait_until(answers, f"served gaia-sim on {self._control}")
        self._tail = asyncio.create_task(self._read_until_stopped())

    async def stop(self) -> None:
        if self._tail is not None:
            self._stopping.set()
            await asyncio.gather(self._tail, return_exceptions=True)
        if self.process is not None:
            self.process.stop()

    def log(self) -> str:
        """Return the bot's whole log."""
        return self.process.log() if self.process is not None else ""

    def tail(self) -> str:
        """Return the bot's log tail, for a failing scenario's report."""
        return self.process.tail() if self.process is not None else ""

    def watch(self, destination_id: str) -> Transcript:
        """Return the chat's transcript: every message the bot shows there from now on."""
        return self._chats.setdefault(destination_id, Transcript(destination_id))

    async def send(self, platform_user_id: str, text: str, channel_id: str | None = None) -> None:
        """Send text as the user, as Telegram hands the bot a message; returns once it is posted."""
        body: dict[str, Any] = {"platformUserId": platform_user_id, "text": text}
        if channel_id is not None:
            body["channelId"] = channel_id
        async with httpx.AsyncClient(timeout=_POST_SECONDS) as client:
            response = await client.post(f"{self._control}/messages", json=body)
        if response.status_code != 202:
            raise AssertionError(
                f"the bot answered {response.status_code} to a message: {response.text}\n"
                f"{self.tail()}"
            )

    async def drained(self, timeout: float) -> bool:
        """Whether the bot has shown everything within timeout: no conversation answering, nothing left on its queue.

        Its settle waits as long as a conversation answers, so one still answering at timeout is False.
        """
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                settled = await client.post(f"{self._control}/settle")
        except httpx.ReadTimeout:
            return False
        if settled.status_code != 200:
            raise AssertionError(f"the bot failed to settle: {settled.text}\n{self.tail()}")
        connection = await aio_pika.connect(self.rabbitmq_url)
        async with connection:
            channel = await connection.channel()
            queue = await channel.declare_queue(_OUTBOUND, passive=True)
            return not queue.declaration_result.message_count

    async def _read_until_stopped(self) -> None:
        while not self._stopping.is_set():
            self._read_new()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), _POLL_SECONDS)

    def _read_new(self) -> None:
        """Apply every whole line the bot appended since the last read."""
        if not self.out_path.exists():
            return
        with self.out_path.open("rb") as transcript:
            transcript.seek(self._read_at)
            for line in transcript:
                if not line.endswith(b"\n"):
                    break
                self._read_at += len(line)
                event = json.loads(line)
                destination = destination_of(event)
                if destination is not None and destination in self._chats:
                    self._chats[destination].apply(event)
