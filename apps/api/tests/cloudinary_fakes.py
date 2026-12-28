"""One Cloudinary account in memory, behind the calls GAIA makes to its SDK."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
import io
from unittest.mock import MagicMock, patch

CLOUD = "gaia-cloud"


def asset_url(resource_type: str, public_id: str) -> str:
    extension = "" if resource_type == "raw" else ".png"
    return f"https://res.cloudinary.com/{CLOUD}/{resource_type}/upload/v17/{public_id}{extension}"


@dataclass
class FakeCloudinary:
    """The account's assets by resource type and public id: one is found only under its own type, as for real."""

    assets: dict[tuple[str, str], datetime] = field(default_factory=dict)
    down: bool = False
    #: Public ids Cloudinary refuses to destroy.
    keeps: set[str] = field(default_factory=set)

    def names(self) -> set[str]:
        return {public_id for _, public_id in self.assets}

    def upload(
        self, file: io.BytesIO, *, resource_type: str, public_id: str, overwrite: bool
    ) -> dict[str, str]:
        del file, overwrite
        self.assets[resource_type, public_id] = datetime.now(UTC)
        return {"secure_url": asset_url(resource_type, public_id)}

    def destroy(
        self, public_id: str, *, resource_type: str = "image", invalidate: bool = False
    ) -> dict[str, str]:
        del invalidate
        if self.down or public_id in self.keeps:
            raise OSError("cloudinary is down")
        gone = self.assets.pop((resource_type, public_id), None)
        return {"result": "not found" if gone is None else "ok"}

    @contextmanager
    def behind_the_sdk(self) -> Generator[None]:
        """Have the app's Cloudinary calls reach this account, which is configured."""
        with (
            patch("app.services.blob_store.cloudinary.uploader", self),
            patch("app.services.blob_store.require_cloudinary", lambda: None),
            patch(
                "app.services.blob_store.cloudinary.config",
                lambda: MagicMock(cloud_name=CLOUD),
            ),
        ):
            yield
