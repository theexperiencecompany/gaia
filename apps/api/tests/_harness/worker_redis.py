"""The async Redis client every real-services test uses: this worker's database and its own channels.

Redis delivers a publish to the subscribers of every database, so a database per worker isolates
keys but not Pub/Sub: a test heard the broadcasts of whatever ran beside it. This client names
each channel <worker>:<channel> on the wire, and as the app names it everywhere else.
"""

from typing import Any, cast, override

from redis.asyncio.client import PubSub
from redis.asyncio.connection import ConnectionPool

from app.db.store_timing import TimedRedis
from tests._harness.waits import listened, until
from tests.helpers import worker_name, worker_redis_url


def _on_the_wire(channel: object) -> str:
    return f"{worker_name()}:{channel}"


class _WorkerPubSub(PubSub):
    @override
    async def execute_command(self, *args: Any) -> None:
        command, *channels = args
        await super().execute_command(command, *map(_on_the_wire, channels))

    @override
    async def handle_message(self, response: Any, ignore_subscribe_messages: bool = False) -> Any:
        # [type, channel, data], or [type, pattern, channel, data]; a pong names no channel.
        if isinstance(response, list):
            kind, *names, data = response
            prefix = _on_the_wire("")
            response = [kind, *(name and name.removeprefix(prefix) for name in names), data]
        return await super().handle_message(response, ignore_subscribe_messages)


class WorkerRedis(TimedRedis):
    """The app's own client, whose Pub/Sub no other worker hears or reaches."""

    @override
    async def execute_command(self, *args: object, **options: object) -> object:
        if args[0] == "PUBLISH":
            command, channel, *rest = args
            args = (command, _on_the_wire(channel), *rest)
        return await super().execute_command(*args, **options)

    @override
    def pubsub(self, **kwargs: Any) -> PubSub:
        return _WorkerPubSub(cast(ConnectionPool, self.connection_pool), **kwargs)

    async def wait_for_listener(self, channel: str) -> None:
        """Return once something listens on channel: what is published before that is lost."""
        await listened(self, _on_the_wire(channel))

    async def wait_for_blocked_reader(self) -> None:
        """Return once a client of this worker's database waits inside a blocking read."""
        database = str(self.connection_pool.connection_kwargs["db"])

        async def blocked() -> list[dict[str, str]]:
            clients = await self.client_list()
            return [c for c in clients if c["db"] == database and "b" in c["flags"]]

        await until(blocked, "a client blocked in a read")


def worker_redis(url: str | None = None) -> WorkerRedis:
    """Build a client on this worker's own Redis database, or on url."""
    return cast(WorkerRedis, WorkerRedis.from_url(url or worker_redis_url(), decode_responses=True))
