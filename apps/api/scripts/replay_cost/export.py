"""Read the shape of recent production runs, read only. Run it where the database is."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
import hashlib
import json
import os

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph.message import REMOVE_ALL_MESSAGES
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.agents.context.slots import slot_of
from app.agents.llm.prompt_shape import message_identity
from app.config.settings import settings
from app.constants.execute import ACTIVATE_INTEGRATION_TOOL_NAME
from app.constants.general import ASK_USER_TOOL_NAME, FINISH_TASK_NAME
from app.constants.graphs import GraphName
from app.db.postgresql import create_postgres_engine
from app.db.tables.usage import LLMCallRow
from app.services.llm_metering import extract_generation_id

from .shapes import Call, Kind, Message, Run

STATEMENT_TIMEOUT = "50s"
_DIGEST_BYTES = 6
_WHOLE_TOOLS = frozenset({ACTIVATE_INTEGRATION_TOOL_NAME, ASK_USER_TOOL_NAME, FINISH_TASK_NAME})
#: The ledger column that names the checkpoint thread of each agent.
_THREAD_COLUMNS = {
    GraphName.EXECUTOR: LLMCallRow.lane_thread,
    GraphName.COMMS: LLMCallRow.conversation_id,
}
_THREAD_WRITES = text(
    "SELECT type, blob FROM checkpoint_writes "
    "WHERE thread_id = :thread AND checkpoint_ns = '' AND channel = 'messages' "
    "ORDER BY checkpoint_id, task_id, idx"
)

#: A call is matched to the reply it produced by the provider's generation id both recorded.
Bills = dict[str, Call]


def _flat(value: object) -> list[object]:
    if isinstance(value, list | tuple):
        return [leaf for item in value for leaf in _flat(item)]
    return [value]


class Shaper:
    """Turns messages into shapes, fingerprinted under a salt that dies with the export."""

    def __init__(self) -> None:
        self._salt = os.urandom(16)

    def _digest(self, value: str) -> str:
        return hashlib.blake2b(
            value.encode(), key=self._salt, digest_size=_DIGEST_BYTES
        ).hexdigest()

    def shape(self, message: BaseMessage, bills: Bills) -> Message:
        """Return a message's shape; message.id must be set."""
        digest = self._digest(str(message.id))
        if message.type == Kind.REMOVE:
            kind = Kind.REMOVE_ALL if message.id == REMOVE_ALL_MESSAGES else Kind.REMOVE
            return Message(kind=kind, id=digest)
        body = str(message.text)
        call = None
        if isinstance(message, AIMessage):
            body += "".join(json.dumps(c["args"], default=str) for c in message.tool_calls)
            # Popped: a reply written to the thread again must not bill its call twice.
            if generation := extract_generation_id(message):
                call = bills.pop(generation, None)
        return Message(
            kind=Kind(message.type),
            id=digest,
            slot=slot_of(message),
            chars=len(body),
            fingerprint=self._digest(message_identity(message)),
            kept_whole=isinstance(message, ToolMessage) and message.name in _WHOLE_TOOLS,
            call=call,
        )


async def _bills(conn: AsyncConnection, agent: GraphName, thread: str, since: datetime) -> Bills:
    rows = await conn.execute(
        select(
            LLMCallRow.generation_id,
            func.coalesce(LLMCallRow.model_served, LLMCallRow.model_requested).label("model"),
            LLMCallRow.created_at,
            LLMCallRow.input_tokens,
            LLMCallRow.output_tokens,
            LLMCallRow.cached_tokens,
            LLMCallRow.cache_write_tokens,
            LLMCallRow.cost_usd,
        ).where(
            LLMCallRow.agent_name == agent,
            _THREAD_COLUMNS[agent] == thread,
            LLMCallRow.created_at >= since,
            LLMCallRow.generation_id.is_not(None),
        )
    )
    return {
        row.generation_id: Call(
            model=row.model,
            at=row.created_at.timestamp(),
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            cached_tokens=row.cached_tokens,
            cache_write_tokens=row.cache_write_tokens,
            cost_usd=row.cost_usd,
        )
        for row in rows
    }


async def _threads(
    conn: AsyncConnection, agent: GraphName, since: datetime, limit: int
) -> Sequence[str]:
    column = _THREAD_COLUMNS[agent]
    latest = (
        select(column)
        .where(LLMCallRow.agent_name == agent, column.is_not(None), LLMCallRow.created_at >= since)
        .group_by(column)
        .order_by(func.max(LLMCallRow.created_at).desc())
        .limit(limit)
    )
    return [thread for thread in (await conn.scalars(latest)) if thread is not None]


async def export_runs(days: int, limit: int) -> list[Run]:
    """Return up to limit of each agent's most recent threads that called a model in the last days."""
    since = datetime.now(UTC) - timedelta(days=days)
    shaper, serde = Shaper(), JsonPlusSerializer()
    engine = create_postgres_engine(settings.POSTGRES_URL)
    runs: list[Run] = []
    try:
        async with engine.connect() as raw:
            conn = await raw.execution_options(postgresql_readonly=True)
            async with conn.begin():
                await conn.execute(
                    select(func.set_config("statement_timeout", STATEMENT_TIMEOUT, True))
                )
                for agent in _THREAD_COLUMNS:
                    for thread in await _threads(conn, agent, since, limit):
                        bills = await _bills(conn, agent, thread, since)
                        writes = await conn.execute(_THREAD_WRITES, {"thread": thread})
                        messages = [
                            shaper.shape(message, bills)
                            for row in writes
                            for message in _flat(serde.loads_typed((row.type, bytes(row.blob))))
                            if isinstance(message, BaseMessage) and message.id is not None
                        ]
                        if any(message.call for message in messages):
                            runs.append(Run(agent=agent, messages=messages))
    finally:
        await engine.dispose()
    return runs
