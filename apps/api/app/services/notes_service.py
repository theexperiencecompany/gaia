"""Service module for handling note operations."""

from fastapi import HTTPException, status

from app.constants.log_tags import LogTag
from app.db.repositories.notes import note_repository
from app.models.notes_models import NoteDocument, NoteModel, NoteResponse, NoteUpdate
from shared.py.wide_events import log

NOTE_NOT_FOUND = "Note not found"


async def get_note(note_id: str, user_id: str) -> NoteResponse:
    """Retrieve a single note by its ID for the user."""
    log.set(component="notes_service", operation="get_note", note_id=note_id, user_id=user_id)
    note = await note_repository.get(note_id, user_id=user_id)
    if note is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOTE_NOT_FOUND)
    return NoteResponse.model_validate(note.model_dump())


async def get_all_notes(user_id: str) -> list[NoteResponse]:
    """Retrieve all notes for the user."""
    log.set(component="notes_service", operation="get_all_notes", user_id=user_id)
    notes = await note_repository.list_notes(user_id=user_id)
    return [NoteResponse.model_validate(note.model_dump()) for note in notes]


async def update_note(note_id: str, note: NoteModel, user_id: str) -> NoteResponse:
    """Update an existing note by its ID for the user."""
    log.set(component="notes_service", operation="update_note", note_id=note_id, user_id=user_id)

    updated = await note_repository.update(
        note_id,
        user_id=user_id,
        update=NoteUpdate(content=note.content, plaintext=note.plaintext),
    )
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOTE_NOT_FOUND)

    return NoteResponse.model_validate(updated.model_dump())


async def delete_note(note_id: str, user_id: str) -> None:
    """Delete a note by its ID for the user."""
    log.set(component="notes_service", operation="delete_note", note_id=note_id, user_id=user_id)

    deleted = await note_repository.delete(note_id, user_id=user_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOTE_NOT_FOUND)


async def create_note_service(note: NoteModel, user_id: str) -> NoteResponse:
    """Create a new note for the authenticated user."""
    try:
        created = await note_repository.create(
            NoteDocument(user_id=user_id, content=note.content, plaintext=note.plaintext)
        )
        log.info(f"{LogTag.API} Note created", note_id=created.id, user_id=user_id)
        return NoteResponse.model_validate(created.model_dump())
    except Exception as e:
        log.error(
            "Failed to create note", error=str(e), error_type=type(e).__name__, user_id=user_id
        )
        raise HTTPException(status_code=500, detail="Failed to create note") from e
