"""What GAIA made in a run, to be looked at with what the run asks or tells: files, artifacts and images."""

import asyncio
from collections.abc import Sequence
from pathlib import PurePosixPath

from app.agents.workspace.paths import session_artifacts
from app.constants.ask_files import FILE_ID_CHARS, MADE_FILE_MARK, MADE_IMAGE_NAME
from app.constants.chat import ARTIFACT_CARD
from app.constants.openui_artifacts import ARTIFACT_DONE_EVENT
from app.models.artifact_models import ArtifactCard as FileCard
from app.models.ask_file_models import MadeFile
from app.models.openui_artifact_models import ArtifactCard, ArtifactStatus
from app.models.short_link_models import RenderMode
from app.services.blob_store import blob_store
from app.services.files.look import look_at, type_named
from app.services.hil.call_files import read_workspace_file
from app.services.hil.fingerprint import canonical_digest
from app.services.openui_artifacts.read import get_owned_artifact
from shared.py.conversation_wire import ImageData, ToolDataEntry
from shared.py.wide_events import log


async def files_made(
    user_id: str, conversation_id: str, cards: Sequence[ToolDataEntry], image: ImageData | None
) -> list[MadeFile]:
    """Return what a run's cards show that it made and still has, in the order it made them."""
    made: dict[str, MadeFile] = {}
    for card in cards:
        if card["tool_name"] == ARTIFACT_CARD:
            written = FileCard.model_validate(card["data"])
            made.pop(written.path, None)
            if written.event == "upsert":
                made[written.path] = _file(conversation_id, written)
        elif card["tool_name"] == ARTIFACT_DONE_EVENT:
            artifact = ArtifactCard.model_validate(card["data"])
            if artifact.status is ArtifactStatus.READY and artifact.artifact_id is not None:
                made[artifact.artifact_id] = _artifact(artifact, artifact.artifact_id)
    files = [*made.values(), *([_image(image)] if image is not None else [])]
    looked = await asyncio.gather(*(_looked_at(user_id, file) for file in files))
    return [file for file in looked if file is not None]


async def read_made(user_id: str, file: MadeFile) -> bytes:
    """Return the bytes of something GAIA made, an artifact's being the program that draws it."""
    if file.workspace_path is not None:
        return await read_workspace_file(user_id, file.workspace_path)
    if file.artifact_id is not None:
        return (await get_owned_artifact(user_id, file.artifact_id)).program.encode()
    url = file.image_url or ""
    return await blob_store().read(user_id, PurePosixPath(url).name, url)


async def _looked_at(user_id: str, file: MadeFile) -> MadeFile | None:
    """Return a file with what there is to see of it; None when it is not there to be shown."""
    try:
        data = await read_made(user_id, file)
    except (
        Exception
    ) as unread:  # whatever keeps it from being shown, what the run found still counts
        log.warning("task.made_file_unread", error_type=type(unread).__name__)
        return None
    if file.artifact_id is not None:
        return file
    look = await look_at(file.name, file.type, data)
    return file.model_copy(update=look.model_dump())


def _file(conversation_id: str, written: FileCard) -> MadeFile:
    path = f"{session_artifacts(conversation_id)}/{written.path}"
    name = PurePosixPath(written.path).name
    return MadeFile(id=_id(path), name=name, type=type_named(name), workspace_path=path)


def _artifact(card: ArtifactCard, artifact_id: str) -> MadeFile:
    return MadeFile(
        id=_id(artifact_id),
        name=card.title,
        type="text/plain",
        render=RenderMode.TEXT,
        artifact_id=artifact_id,
        artifact=card.kind,
    )


def _image(image: ImageData) -> MadeFile:
    return MadeFile(
        id=_id(image.url),
        name=MADE_IMAGE_NAME,
        type=type_named(MADE_IMAGE_NAME),
        image_url=image.url,
    )


def _id(place: str) -> str:
    return f"{MADE_FILE_MARK}.{canonical_digest(place)[:FILE_ID_CHARS]}"
