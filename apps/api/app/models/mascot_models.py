"""The user's own GAIA: the name they gave it and how it looks."""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.constants.mascot import (
    MASCOT_NAME_MAX_LENGTH,
    MascotCompanion,
    MascotEarwear,
    MascotEyeColour,
    MascotEyeStyle,
    MascotEyewear,
    MascotGag,
    MascotHeadwear,
    MascotNeckwear,
    MascotSkin,
)
from app.models.document_models import OwnedDocument

#: One line of text: no control character, so no newline and no NUL, which Postgres refuses.
MascotName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=MASCOT_NAME_MAX_LENGTH,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]


class Mascot(BaseModel):
    """A user's own GAIA, saved whole: an accessory left out is not worn."""

    model_config = ConfigDict(extra="forbid")

    name: MascotName = Field(..., description="What the user calls their GAIA")
    skin: MascotSkin
    eye_style: MascotEyeStyle
    eye_colour: MascotEyeColour | None = Field(
        default=None, description="Left out, its eyes take the colour of its skin"
    )
    headwear: MascotHeadwear | None = None
    eyewear: MascotEyewear | None = None
    earwear: MascotEarwear | None = None
    neckwear: MascotNeckwear | None = None
    companion: MascotCompanion | None = None
    gag: MascotGag | None = None

    @property
    def accessory_count(self) -> int:
        """How many accessories it wears."""
        worn = (
            self.headwear,
            self.eyewear,
            self.earwear,
            self.neckwear,
            self.companion,
            self.gag,
        )
        return sum(accessory is not None for accessory in worn)


class MascotDocument(Mascot, OwnedDocument):
    """A user's own GAIA as stored in user_mascots; a user with no row has not met theirs yet."""

    model_config = ConfigDict(extra="ignore")

    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None
