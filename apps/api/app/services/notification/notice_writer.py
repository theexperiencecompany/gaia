"""The one writer of a background notice: code hands over facts, the model writes the message.

Every notice GAIA sends that no chat turn writes (a reminder going off, a workflow paused)
is written here, in the comms agent's own voice. A todo run's write-up is the comms step's
reply under the same message rules (BACKGROUND_MESSAGE_RULES). A message that drops a link
the facts carry is an error, never a message sent without it.
"""

from typing import Annotated

from pydantic import BaseModel, StringConstraints

from app.agents.llm.client import StructuredCallOptions, ainvoke_structured, metered_config
from app.agents.prompts.notice_prompts import (
    BACKGROUND_MESSAGE_RULES,
    NOTICE_SITUATIONS,
    NOTICE_WRITER_PROMPT,
)
from app.constants.llm import NOTICE_WRITER_LABEL
from app.models.notification.notice_facts import NoticeFacts
from app.services.onboarding.first_question import comms_voice_rules
from app.utils.written_urls import written_urls
from shared.py.wide_events import log

#: The provider holds the reply to the schema, so the message cannot come back missing.
_SCHEMA_HELD = StructuredCallOptions(schema_held=True)


class WrittenNotice(BaseModel):
    """The model's answer: the message the user reads."""

    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class NoticeWriteError(Exception):
    """The written message dropped or altered a link the facts carry."""

    def __init__(self, missing: list[str]) -> None:
        super().__init__(f"the written notice dropped {len(missing)} link(s) its facts carry")
        self.missing = missing


def notice_prompt(facts: NoticeFacts) -> str:
    """Build the writer's prompt: the comms voice, what happened, and the facts as JSON."""
    return NOTICE_WRITER_PROMPT.format(
        voice=comms_voice_rules(),
        situation=NOTICE_SITUATIONS[facts.kind],
        rules=BACKGROUND_MESSAGE_RULES,
        facts=facts.model_dump_json(indent=2),
    )


async def write_notice(user_id: str, facts: NoticeFacts) -> str:
    """Write the message the user reads about facts; raise NoticeWriteError when it drops a link."""
    written = await ainvoke_structured(
        WrittenNotice,
        notice_prompt(facts),
        label=NOTICE_WRITER_LABEL,
        config=metered_config(user_id),
        options=_SCHEMA_HELD,
    )
    text = written.text
    carried = set(written_urls(text))
    missing = [url for url in facts.urls if url not in carried]
    if missing:
        raise NoticeWriteError(missing)
    log.set_ns("notice", kind=facts.kind.value, chars=len(text))
    return text
