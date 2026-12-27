"""The files an ask carries: as each was when the user was asked, and as its card shows it."""

from typing import Self

from pydantic import ConfigDict, model_validator

from app.models.openui_artifact_models import ArtifactKind
from app.models.short_link_models import RenderMode
from app.schemas.common import ResponseModel


class FileLook(ResponseModel):
    """What there is to see of a file before it is opened."""

    model_config = ConfigDict(frozen=True)

    name: str
    type: str
    size_bytes: int | None = None
    pages: int | None = None
    #: The first words in it, the cells of a table apart by tabs; None when it has none that can be read.
    glance: str | None = None
    #: How it is looked at, by what its bytes are and not by what it is called.
    render: RenderMode = RenderMode.DOWNLOAD


class AskedFile(FileLook):
    """A file a gated call sends, as it was when the user was asked about the call."""

    #: Which of the call's files it is.
    id: str
    #: Of its bytes, so another file in its place is never sent on this yes; None when nobody could read them.
    digest: str | None = None


class MadeFile(FileLook):
    """A file GAIA made, as it was when she showed it, and the one place it is kept."""

    id: str
    workspace_path: str | None = None
    artifact_id: str | None = None
    image_url: str | None = None
    artifact: ArtifactKind | None = None

    @model_validator(mode="after")
    def _it_is_in_one_place(self) -> Self:
        if [self.workspace_path, self.artifact_id, self.image_url].count(None) != 2:
            raise ValueError("a file is in the workspace, an artifact or an image")
        return self


class AskFile(FileLook):
    """A file on an ask, as its card shows it."""

    #: Known by this while the ask is open.
    id: str
    #: What GAIA made, when it is no plain file: its bytes are then the program that draws it.
    artifact: ArtifactKind | None = None
    #: It can be opened or saved; False when only its name is known.
    can_open: bool
    #: The rest can be sent without it.
    can_leave_out: bool = False


class AskFilePages(ResponseModel):
    """A file as pictures of its pages, or of the one image it is."""

    #: Each as a data URL.
    pictures: list[str]
