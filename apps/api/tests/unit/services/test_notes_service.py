"""Unit tests for notes service operations.

The service now delegates all persistence and caching to note_repository (the
DB/cache behaviour is covered by the repository contract tests). These tests mock
the repository singleton and assert the service's own responsibilities: delegating
correctly, mapping the not-found case to 404, and shaping the NoteResponse.
"""

from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
import pytest

from app.models.notes_models import NoteDocument, NoteModel, NoteResponse
from app.services.notes_service import (
    create_note_service,
    delete_note,
    get_all_notes,
    get_note,
    update_note,
)
from tests.helpers import last_await

FAKE_USER_ID = "507f1f77bcf86cd799439011"
FAKE_NOTE_ID = "507f1f77bcf86cd799439099"


def _note_doc(**overrides) -> NoteDocument:
    return NoteDocument.model_validate(
        {
            "id": FAKE_NOTE_ID,
            "user_id": FAKE_USER_ID,
            "content": "<p>Hello</p>",
            "plaintext": "Hello",
            **overrides,
        }
    )


@pytest.fixture
def mock_repo():
    with patch("app.services.notes_service.note_repository") as repo:
        repo.get = AsyncMock()
        repo.list_notes = AsyncMock()
        repo.update = AsyncMock()
        repo.delete = AsyncMock()
        repo.create = AsyncMock()
        yield repo


@pytest.fixture
def sample_note_model():
    return NoteModel(content="<p>Hello</p>", plaintext="Hello")


class TestGetNote:
    async def test_returns_note_from_repository(self, mock_repo):
        mock_repo.get.return_value = _note_doc(content="<p>Body</p>", plaintext="Body")

        result = await get_note(FAKE_NOTE_ID, FAKE_USER_ID)

        assert isinstance(result, NoteResponse)
        assert result.id == FAKE_NOTE_ID
        assert result.content == "<p>Body</p>"
        mock_repo.get.assert_awaited_once_with(FAKE_NOTE_ID, user_id=FAKE_USER_ID)

    async def test_raises_404_when_not_found(self, mock_repo):
        mock_repo.get.return_value = None

        with pytest.raises(HTTPException) as exc_info:
            await get_note(FAKE_NOTE_ID, FAKE_USER_ID)

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "Note not found"


class TestGetAllNotes:
    async def test_maps_every_note_to_a_response(self, mock_repo):
        mock_repo.list_notes.return_value = [
            _note_doc(id="ca978112ca1bbdcafac231b3", plaintext="A"),
            _note_doc(id="3e23e8160039594a33894f65", plaintext="B"),
        ]

        result = await get_all_notes(FAKE_USER_ID)

        assert [n.plaintext for n in result] == ["A", "B"]
        assert all(isinstance(n, NoteResponse) for n in result)
        mock_repo.list_notes.assert_awaited_once_with(user_id=FAKE_USER_ID)

    async def test_returns_empty_list(self, mock_repo):
        mock_repo.list_notes.return_value = []
        assert await get_all_notes(FAKE_USER_ID) == []


class TestUpdateNote:
    async def test_updates_note(self, mock_repo):
        mock_repo.update.return_value = _note_doc(content="<p>Updated</p>", plaintext="Updated")

        note = NoteModel(content="<p>Updated</p>", plaintext="Updated")
        result = await update_note(FAKE_NOTE_ID, note, FAKE_USER_ID)

        assert isinstance(result, NoteResponse)
        assert result.plaintext == "Updated"
        mock_repo.update.assert_awaited_once()

    async def test_raises_404_when_note_not_matched(self, mock_repo):
        mock_repo.update.return_value = None

        note = NoteModel(content="<p>New</p>", plaintext="New")
        with pytest.raises(HTTPException) as exc_info:
            await update_note(FAKE_NOTE_ID, note, FAKE_USER_ID)

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "Note not found"


class TestDeleteNote:
    async def test_deletes_note(self, mock_repo):
        mock_repo.delete.return_value = True

        await delete_note(FAKE_NOTE_ID, FAKE_USER_ID)

        mock_repo.delete.assert_awaited_once_with(FAKE_NOTE_ID, user_id=FAKE_USER_ID)

    async def test_raises_404_when_not_found(self, mock_repo):
        mock_repo.delete.return_value = False

        with pytest.raises(HTTPException) as exc_info:
            await delete_note(FAKE_NOTE_ID, FAKE_USER_ID)

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == "Note not found"


class TestCreateNoteService:
    async def test_creates_the_note_in_the_repository(self, mock_repo):
        mock_repo.create.return_value = _note_doc(
            id="6ca13d52ca70c883e0f0bb10", content="<p>Hi</p>", plaintext="Hi"
        )

        note = NoteModel(content="<p>Hi</p>", plaintext="Hi")
        result = await create_note_service(note, FAKE_USER_ID)

        assert result.id == "6ca13d52ca70c883e0f0bb10"
        created = last_await(mock_repo.create).args[0]
        assert (created.user_id, created.content, created.plaintext) == (
            FAKE_USER_ID,
            "<p>Hi</p>",
            "Hi",
        )

    async def test_raises_500_on_insert_failure(self, mock_repo):
        mock_repo.create.side_effect = Exception("insert failed")
        note = NoteModel(content="<p>Bad</p>", plaintext="Bad")

        with pytest.raises(HTTPException) as exc_info:
            await create_note_service(note, FAKE_USER_ID)

        assert exc_info.value.status_code == 500
        assert exc_info.value.detail == "Failed to create note"
