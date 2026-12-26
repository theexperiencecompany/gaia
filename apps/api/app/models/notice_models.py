"""What a message GAIA sends on its own carries under its text."""

from pydantic import BaseModel, Field

from shared.py.conversation_wire import WIRE_CONFIG


class NoticeAnswer(BaseModel):
    """An answer to what a notice asks, as a button where a chat app has them."""

    model_config = WIRE_CONFIG

    label: str = Field(min_length=1)
    #: What a press does is stored under this id (card_action_store); the button carries nothing else.
    action_id: str = Field(min_length=1)
