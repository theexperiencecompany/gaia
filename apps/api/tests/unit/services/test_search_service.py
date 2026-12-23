"""Unit tests for the search service.

search_messages orchestrates two repositories (conversations + notes) and
assembles the response with highlight snippets. These tests mock the repository
singletons (services never mock the DB) and assert the service's own behaviour:
response shape, snippet attachment, error mapping, and — critically — that the
user query is regex-escaped before it reaches either repository.
"""

import re
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
import pytest

from app.db.repositories.short_links import short_link_repository
from app.models.conversation_models import (
    ConversationDescriptionHit,
    ConversationMessageHit,
    ConversationSearchResults,
)
from app.models.notes_models import NoteSearchHit
from app.models.short_link_models import RecordTarget, ShortLink, ShortLinkTargetType
from app.services import search_service
from app.services.links.placeholders import link_placeholder
from app.services.links.urls import build_url
from app.services.search_service import search_messages
from app.utils.log_identifiers import user_text_shape
from shared.py.conversation_wire import ReplyItem
from tests.factories import make_reply_item
from tests.helpers import captured_wide_event, last_await

FAKE_USER_ID = "507f1f77bcf86cd799439011"


@pytest.fixture
def mock_conversation_repo():
    repo = AsyncMock()
    with patch.object(search_service, "conversation_repository", repo):
        yield repo


@pytest.fixture
def mock_note_repo():
    repo = AsyncMock()
    with patch.object(search_service, "note_repository", repo):
        yield repo


@pytest.fixture
def mock_get_context_window():
    with patch.object(
        search_service, "get_context_window", return_value="...matched text..."
    ) as mock_fn:
        yield mock_fn


def _conversation_results() -> ConversationSearchResults:
    return ConversationSearchResults(
        messages=[
            ConversationMessageHit(
                conversation_id="conv1",
                item=make_reply_item("test response about Python", reply_id="m1"),
            ),
            ConversationMessageHit(
                conversation_id="conv2",
                item=make_reply_item("Python programming", reply_id="m2"),
            ),
        ],
        conversations=[
            ConversationDescriptionHit(conversation_id="conv3", description="A Python tutorial")
        ],
    )


def _note_hits() -> list[NoteSearchHit]:
    return [
        NoteSearchHit(id="n1", plaintext="Python is great for data science"),
        NoteSearchHit(id="n2", plaintext="Learning Python basics"),
    ]


class TestSearchMessagesHappyPath:
    async def test_returns_all_three_sources_with_snippets(
        self, mock_conversation_repo, mock_note_repo, mock_get_context_window
    ):
        mock_conversation_repo.search.return_value = _conversation_results()
        mock_note_repo.search_by_plaintext.return_value = _note_hits()

        result = await search_messages("Python", FAKE_USER_ID)

        assert len(result.messages) == 2
        assert len(result.conversations) == 1
        assert len(result.notes) == 2
        assert all(m.snippet == "...matched text..." for m in result.messages)
        assert all(n.snippet == "...matched text..." for n in result.notes)
        assert result.messages[0].conversation_id == "conv1"
        assert result.notes[0].id == "n1"

    async def test_a_reply_snippet_spans_its_bubbles_with_thirty_characters_before_the_match(
        self, mock_conversation_repo, mock_note_repo
    ):
        item = make_reply_item("x", reply_id="m1").model_copy(
            update={"bubbles": ("A" * 40, "Python rocks")}
        )
        mock_conversation_repo.search.return_value = ConversationSearchResults(
            messages=[ConversationMessageHit(conversation_id="conv1", item=item)], conversations=[]
        )
        mock_note_repo.search_by_plaintext.return_value = []

        result = await search_messages("python", FAKE_USER_ID)

        assert [m.snippet for m in result.messages] == ["..." + "A" * 28 + "\n\nPython rocks"]


class TestSearchMessagesLogsNoUserText:
    async def test_the_event_records_the_query_shape_and_never_its_words(
        self, mock_conversation_repo, mock_note_repo, mock_get_context_window
    ):
        mock_conversation_repo.search.return_value = _conversation_results()
        mock_note_repo.search_by_plaintext.return_value = _note_hits()

        async with captured_wide_event() as event:
            with patch.object(search_service, "time") as clock:
                clock.monotonic.side_effect = [10.0, 10.25]
                await search_messages("my divorce papers", FAKE_USER_ID)

        assert event["search"] == {
            "query": user_text_shape("my divorce papers"),
            "mode": "keyword",
            "scope": ["messages", "conversations", "notes"],
            "result_count": 5,
            "duration_ms": 250,
        }

    async def test_a_failed_search_still_records_only_the_query_shape(
        self, mock_conversation_repo, mock_note_repo, mock_get_context_window
    ):
        mock_conversation_repo.search.side_effect = Exception("DB connection failed")

        async with captured_wide_event() as event:
            with pytest.raises(HTTPException):
                await search_messages("my divorce papers", FAKE_USER_ID)

        assert event["search"] == {
            "query": user_text_shape("my divorce papers"),
            "mode": "keyword",
            "scope": ["messages", "conversations", "notes"],
        }


class TestSearchMessagesEmpty:
    async def test_returns_empty_when_no_results(
        self, mock_conversation_repo, mock_note_repo, mock_get_context_window
    ):
        mock_conversation_repo.search.return_value = ConversationSearchResults()
        mock_note_repo.search_by_plaintext.return_value = []

        result = await search_messages("nonexistent", FAKE_USER_ID)

        assert result.messages == []
        assert result.conversations == []
        assert result.notes == []


class TestSearchMessagesErrors:
    async def test_raises_500_on_repository_error(
        self, mock_conversation_repo, mock_note_repo, mock_get_context_window
    ):
        mock_conversation_repo.search.side_effect = Exception("DB connection failed")

        with pytest.raises(HTTPException) as exc_info:
            await search_messages("Python", FAKE_USER_ID)

        assert exc_info.value.status_code == 500
        assert "Failed to perform search" in exc_info.value.detail

    async def test_a_hit_that_loses_its_shown_item_fails_the_search_instead_of_dropping_it(
        self, mock_conversation_repo, mock_note_repo, mock_get_context_window
    ):
        mock_conversation_repo.search.return_value = _conversation_results()
        mock_note_repo.search_by_plaintext.return_value = []
        first_hit = _conversation_results().messages[0].item

        with (
            patch.object(search_service, "shown_items", AsyncMock(return_value=[first_hit])),
            pytest.raises(HTTPException) as exc_info,
        ):
            await search_messages("Python", FAKE_USER_ID)

        assert exc_info.value.status_code == 500

    async def test_error_detail_contains_exception_message(
        self, mock_conversation_repo, mock_note_repo, mock_get_context_window
    ):
        mock_conversation_repo.search.side_effect = Exception("timeout reached")

        with pytest.raises(HTTPException) as exc_info:
            await search_messages("query", FAKE_USER_ID)

        assert "timeout reached" in exc_info.value.detail


class TestSearchMessagesRegexEscaping:
    async def test_query_is_regex_escaped_before_reaching_repositories(
        self, mock_conversation_repo, mock_note_repo, mock_get_context_window
    ):
        """A metacharacter-laden query must reach both repositories as an escaped literal, never the raw pattern."""
        mock_conversation_repo.search.return_value = ConversationSearchResults()
        mock_note_repo.search_by_plaintext.return_value = []

        raw_query = "a.*(b|c)+[x]$"
        escaped = re.escape(raw_query)
        assert escaped != raw_query  # meaningful only if it has metacharacters

        await search_messages(raw_query, FAKE_USER_ID)

        assert mock_conversation_repo.search.call_args.kwargs["pattern"] == escaped
        assert mock_note_repo.search_by_plaintext.call_args.kwargs["pattern"] == escaped
        # And each repository is scoped to the caller.
        assert mock_conversation_repo.search.call_args[0][0] == FAKE_USER_ID
        assert mock_note_repo.search_by_plaintext.call_args[0][0] == FAKE_USER_ID


async def test_a_found_reply_shows_its_link_read_under_the_searching_user(
    mock_conversation_repo, mock_note_repo
) -> None:
    target = RecordTarget(type=ShortLinkTargetType.OPENUI_ARTIFACT, id="art_1")
    hit = ConversationMessageHit(
        conversation_id="conv1", item=make_reply_item(f"the plan {link_placeholder(target)}")
    )
    mock_conversation_repo.search.return_value = ConversationSearchResults(
        messages=[hit], conversations=[]
    )
    mock_note_repo.search_by_plaintext.return_value = []
    live = AsyncMock(return_value=[ShortLink(slug="ab12cd", user_id=FAKE_USER_ID, target=target)])

    with patch.object(short_link_repository, "live_by_short_ids", live):
        results = await search_messages("plan", FAKE_USER_ID)

    [message] = results.messages
    assert isinstance(message.item, ReplyItem)
    assert message.item.bubbles == (f"the plan {build_url('ab12cd')}",)
    assert last_await(live).args[0] == FAKE_USER_ID
