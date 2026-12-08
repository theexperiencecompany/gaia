"""Service module for handling search operations and URL metadata fetching."""

import re
import time

from fastapi import HTTPException, status

from app.db.repositories.conversations import conversation_repository
from app.db.repositories.notes import note_repository
from app.models.conversation_screen_models import NoticeItem, UserItem
from app.models.search_models import MessageSearchResult, NoteSearchResult, SearchResultsResponse
from app.services.conversation.shown_links import shown_items
from app.utils.general_utils import get_context_window
from app.utils.log_identifiers import user_text_shape
from shared.py.conversation_wire import ReplyItem
from shared.py.wide_events import SearchContext, log


async def search_messages(query: str, user_id: str) -> SearchResultsResponse:
    """
    Search for messages, conversations, and notes for a given user that match the query.

    Raises:
        HTTPException: If an error occurs during the search process.
    """
    log.set(
        search=SearchContext(
            query=user_text_shape(query),
            mode="keyword",
            scope=["messages", "conversations", "notes"],
        ),
        user_id=user_id,
        component="search_service",
    )
    search_start = time.monotonic()
    escaped_query = re.escape(query)
    try:
        conversation_results = await conversation_repository.search(user_id, pattern=escaped_query)
        note_hits = await note_repository.search_by_plaintext(user_id, pattern=escaped_query)

        shown = list(
            zip(
                (hit.conversation_id for hit in conversation_results.messages),
                await shown_items(user_id, [hit.item for hit in conversation_results.messages]),
                strict=True,
            )
        )
        messages = [
            MessageSearchResult(
                conversation_id=conversation_id,
                item=item,
                # Snippet for search highlighting, centered on the matched text.
                snippet=get_context_window(_text(item), query, chars_before=30),
            )
            for conversation_id, item in shown
        ]

        notes_with_snippets = [
            NoteSearchResult(
                id=hit.id,
                plaintext=hit.plaintext,
                snippet=get_context_window(hit.plaintext, query, chars_before=30),
            )
            for hit in note_hits
        ]

        result_count = (
            len(messages) + len(conversation_results.conversations) + len(notes_with_snippets)
        )
        duration_ms = int((time.monotonic() - search_start) * 1000)
        log.set(search=SearchContext(result_count=result_count, duration_ms=duration_ms))
        return SearchResultsResponse(
            messages=messages,
            conversations=conversation_results.conversations,
            notes=notes_with_snippets,
        )
    except Exception as e:
        log.error(
            "Error in search_messages", error=str(e), error_type=type(e).__name__, user_id=user_id
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to perform search: {e!s}",
        ) from e


def _text(item: UserItem | ReplyItem | NoticeItem) -> str:
    return item.message.text if isinstance(item, UserItem) else "\n\n".join(item.bubbles)
