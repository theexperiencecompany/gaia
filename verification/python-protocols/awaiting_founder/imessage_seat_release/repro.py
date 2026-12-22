"""Reproduce the model's traces on the real service: a failed Photon release strands a seat nothing tracks.

Run from the repo root:
  uv run --frozen --package gaia python verification/python-protocols/awaiting_founder/imessage_seat_release/repro.py
Real: PlatformLinkService helpers register_pending_imessage_number, _clear_pending_imessage_registration,
_release_imessage_number and reap_abandoned_imessage_registrations. Stubbed at seams: Photon's
unregister (a set of seats that raises AppError while Photon is "down"), the pending-registration
repository (in memory, copying record()'s documented behaviour: one row per user, a new number
replaces the old one) and the linked-account read.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.constants.platform_links import Platform
from app.models.platform_models import PendingPlatformRegistrationDocument
from app.services import platform_link_service as service
from app.utils.errors import create_error

USER = "507f1f77bcf86cd799439011"
FIRST, SECOND = "+15550000001", "+15550000002"


class Photon:
    """The shared pool: the numbers holding a seat, and whether the API answers."""

    def __init__(self) -> None:
        self.seats: set[str] = set()
        self.up = True

    async def unregister(self, number: str) -> bool:
        if not self.up:
            raise create_error(message="Photon unreachable", status_code=502)
        self.seats.discard(number)
        return True


class PendingRows:
    """One row per user and platform, replaced on record() as the SQL does."""

    def __init__(self) -> None:
        self.row: PendingPlatformRegistrationDocument | None = None

    async def get_for_user(self, *_: object) -> PendingPlatformRegistrationDocument | None:
        return self.row

    async def record(
        self, *, user_id: str, platform: Platform, platform_user_id: str, created_at: datetime
    ) -> PendingPlatformRegistrationDocument:
        self.row = PendingPlatformRegistrationDocument(
            user_id=user_id,
            platform=platform,
            platform_user_id=platform_user_id,
            created_at=created_at,
        )
        return self.row

    async def delete_for_user(self, *_: object) -> int:
        had, self.row = self.row is not None, None
        return int(had)

    async def delete_by_platform_user_id(self, *_: object) -> int:
        return await self.delete_for_user()

    async def find_older_than(
        self, _platform: str, cutoff: datetime
    ) -> list[PendingPlatformRegistrationDocument]:
        return [self.row] if self.row is not None and self.row.created_at < cutoff else []


async def _never_linked(*_: object) -> bool:
    return False


async def scenario(name: str, act: Callable[[Photon], Awaitable[None]]) -> bool:
    photon, rows = Photon(), PendingRows()
    with (
        patch.object(service, "unregister_shared_user", photon.unregister),
        patch.object(service, "pending_platform_registration_repository", rows),
        patch.object(service, "_is_linked_number", _never_linked),
    ):
        photon.seats.add(FIRST)
        await rows.record(
            user_id=USER,
            platform=Platform.IMESSAGE,
            platform_user_id=FIRST,
            created_at=datetime.now(UTC),
        )
        photon.up = False
        await act(photon)
        photon.up = True
        swept = await service.reap_abandoned_imessage_registrations(
            datetime.now(UTC) + timedelta(days=30)
        )
    tracked = {rows.row.platform_user_id} if rows.row else set()
    stranded = photon.seats - tracked
    print(
        f"{name}: sweep released {swept}; seats still held: {sorted(photon.seats)}; "
        f"tracked by a pending record: {sorted(tracked)}; stranded: {sorted(stranded)}"
    )
    return FIRST in stranded


async def swap_numbers(photon: Photon) -> None:
    """Mistype FIRST, then retry with SECOND while Photon is unreachable (start_platform_connect)."""
    photon.seats.add(SECOND)
    await service.register_pending_imessage_number(USER, SECOND)


async def link_from_other_number(_photon: Photon) -> None:
    """Register FIRST, then text /auth from SECOND (link_account's last step)."""
    await service._clear_pending_imessage_registration(USER, SECOND)


async def main() -> None:
    swap = await scenario("swap numbers (connect twice)", swap_numbers)
    land = await scenario("link from another number", link_from_other_number)
    if swap and land:
        print("REPRODUCED: both paths drop the only record of a seat whose release failed")
        sys.exit(1)
    print("not reproduced")


if __name__ == "__main__":
    asyncio.run(main())
