"""The shapes the conversation log stored in Mongo beside the app's own models.

On Postgres these fields are columns the log store reads with SQL, so no app model declares
them; the snapshot's string rules and the transfer's parse both need them, and this module is
their one owner.
"""

from datetime import datetime
from typing import cast, get_args

from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.models.conversation_log_models import ConversationState, Entry

#: Every variant of the stored entry union, each discriminated by its kind Literal.
ENTRY_VARIANTS = cast("tuple[type[BaseModel], ...]", get_args(get_args(Entry)[0]))
#: Validates a stored entry as the one variant its kind names.
ENTRY_ADAPTER: TypeAdapter[Entry] = TypeAdapter(Entry)


class StoredRunner(BaseModel):
    """The step holder a head records: the epoch it was handed and the key its liveness is kept under."""

    model_config = ConfigDict(extra="forbid")

    epoch: int
    alive_key: str


class StoredConversationHead(BaseModel):
    """The log fields of a conversations document; the rest is ConversationDocument."""

    log_head: int | None = None
    state: ConversationState | None = None
    runner_epoch: int = 0
    runner: StoredRunner | None = None
    #: Entries staged before the append wrote them; the transfer refuses a head that still holds any.
    outbox: dict[str, dict[str, object]] | None = None


class StoredEntryEnvelope(BaseModel):
    """Where a stored entry sits in its log; the entry's own fields are one Entry variant."""

    conversation_id: str
    user_id: str
    seq: int
    at: datetime | None = None
    revision: int | None = None
    #: The log migration's provenance of a renamed or rebuilt field: read so the document
    #: parses, then dropped on purpose, the target has no column for it.
    migration_fields: dict[str, str] | None = None
    #: The 30-day retention already cleared this entry's tool outputs.
    outputs_dropped: bool = False
