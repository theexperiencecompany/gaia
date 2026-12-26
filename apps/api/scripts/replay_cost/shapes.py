"""The export format: the shape and bill of real runs.

No field can hold text: every string is an enum, a hex digest or a model id pattern.
"""

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

from app.agents.context.slots import PromptSlot
from app.constants.graphs import GraphName

Fingerprint = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{12}$")]
ModelId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9@~./:_-]{1,100}$")]


class Kind(StrEnum):
    """A checkpointed message's type, with the two tombstones that take messages back."""

    HUMAN = "human"
    AI = "ai"
    SYSTEM = "system"
    TOOL = "tool"
    REMOVE = "remove"
    REMOVE_ALL = "remove_all"


class _Shape(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Call(_Shape):
    """One model call's real bill, as the ledger recorded it."""

    model: ModelId
    at: float = Field(description="When the call was recorded, in epoch seconds")
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    cache_write_tokens: int
    cost_usd: float


class Message(_Shape):
    """One write to a thread's messages, reduced to its size and identity."""

    kind: Kind
    id: Fingerprint = Field(description="Salted digest of the message id")
    slot: PromptSlot | None = Field(
        None, description="Where it sits in a request; None on a removal"
    )
    chars: int = Field(0, description="Length of its text and tool call arguments")
    fingerprint: Fingerprint | None = Field(None, description="Salted digest of that text")
    kept_whole: bool = Field(False, description="A tool result the model needs in full")
    call: Call | None = Field(None, description="The model call that produced this reply")


class Run(_Shape):
    """One thread of one agent, as the ordered writes to its messages."""

    agent: GraphName
    messages: list[Message]


RUNS = TypeAdapter(list[Run])
