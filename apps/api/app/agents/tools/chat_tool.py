"""The tool GAIA reads any of the user's chats with, whole: messages, tool calls, approvals and failures."""

from typing import Annotated

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.constants.chat import ConversationSource
from app.constants.conversation import CHAT_LIST_MAX, CHAT_PAGE_ENTRIES
from app.db.repositories.conversations import conversation_repository
from app.decorators import with_doc
from app.memory.user_time import resolve_user_timezone
from app.models.agent_models import get_user_id
from app.models.conversation_models import ChatListed
from app.services.conversation.transcript import PageAsked, ago, read_call, read_page
from app.templates.docstrings.chat_tool_docs import READ_CHAT
from shared.py.wide_events import log


@tool
@with_doc(READ_CHAT)
async def read_chat(
    config: RunnableConfig,
    chat: Annotated[str | None, "The chat's id. Leave out to list chats, newest first"] = None,
    find: Annotated[str | None, "When listing: words of the chat's title"] = None,
    app: Annotated[ConversationSource | None, "When listing: only chats on this app"] = None,
    before: Annotated[int | None, "Read the page before this #number"] = None,
    after: Annotated[int | None, "Read the page after this #number"] = None,
    call: Annotated[
        str | None, "Show this one tool call whole: what it was given and returned"
    ] = None,
    whole: Annotated[bool, "Do not cut long messages"] = False,
) -> str:
    user_id = get_user_id(config)
    log.set(tool={"name": "read_chat"}, chat={"listed": chat is None, "call": call is not None})
    if chat is None:
        chats = await conversation_repository.list_for_reading(
            user_id, title=find, source=app, limit=CHAT_LIST_MAX
        )
        return "\n".join(map(_listed, chats)) if chats else "No chat matches that."
    if call is not None:
        shown = await read_call(user_id, chat, call)
        return shown or f"Chat {chat} holds no tool call {call}."
    zone = await resolve_user_timezone(user_id)
    page = await read_page(user_id, chat, zone, PageAsked(CHAT_PAGE_ENTRIES, before, after, whole))
    if page is None:
        return f"This user has no chat {chat}."
    if not page.lines:
        return f"Nothing there: the chat has entries #1 to #{page.head}."
    rest = [
        *([f"before={page.first_seq}"] if page.first_seq > 1 else []),
        *([f"after={page.last_seq}"] if page.last_seq < page.head else []),
    ]
    more = f"\n(more with {' or '.join(rest)})" if rest else ""
    return "\n".join(page.lines) + more


def _listed(chat: ChatListed) -> str:
    of_a_job = ("todo", chat.todo_id), ("workflow", chat.workflow_id)
    kind = chat.system_purpose or next((name for name, job_id in of_a_job if job_id), "")
    where = f"{chat.source.value}{f', {kind}' if kind else ''}"
    return f'{chat.conversation_id} "{chat.description}" ({where}), {chat.log_head or 0} entries, last used {ago(chat.activity_at)}'


tools = [read_chat]
