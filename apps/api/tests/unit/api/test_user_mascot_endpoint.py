"""PUT /api/v1/user/mascot and the mascot on GET /api/v1/user/me."""

from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
import pytest

from app.constants.mascot import MascotEyeColour, MascotEyeStyle, MascotEyewear, MascotSkin
from app.models.mascot_models import Mascot, MascotDocument
from app.services.user_mascot import get_mascot
from shared.py.analytics import UserId
from shared.py.analytics.catalog.settings import SettingsMascotUpdated
from tests.helpers import captured_wide_event

MASCOT_URL = "/api/v1/user/mascot"
FAKE_USER_ID = "507f1f77bcf86cd799439011"
SAVED: dict[str, object] = {
    "name": "Momo",
    "skin": "koi-pond",
    "eye_style": "smooth",
    "eye_colour": "amber",
    "eyewear": "monocle",
}
MOMO = Mascot(
    name="Momo",
    skin=MascotSkin.KOI_POND,
    eye_style=MascotEyeStyle.SMOOTH,
    eye_colour=MascotEyeColour.AMBER,
    eyewear=MascotEyewear.MONOCLE,
)


def _stored(**changed: object) -> MascotDocument:
    return MascotDocument.model_validate({"user_id": FAKE_USER_ID, **MOMO.model_dump(), **changed})


async def _put(client: AsyncClient, body: dict[str, object], before: MascotDocument | None):
    with (
        patch(
            "app.services.user_mascot.user_mascot_repository.get",
            AsyncMock(side_effect={FAKE_USER_ID: before}.get),
        ),
        patch("app.services.user_mascot.user_mascot_repository.save") as save,
        patch("app.services.user_mascot.capture") as capture,
    ):
        async with captured_wide_event() as live:
            response = await client.put(MASCOT_URL, json=body)
            return response, save, capture, dict(live)


async def test_a_first_gaia_is_stored_echoed_and_reported_without_its_name(client: AsyncClient):
    response, save, capture, event = await _put(client, SAVED, before=None)

    assert response.status_code == 200
    assert {k: v for k, v in response.json().items() if v is not None} == SAVED
    save.assert_awaited_once_with(FAKE_USER_ID, MOMO)
    capture.assert_called_once_with(
        UserId(FAKE_USER_ID),
        SettingsMascotUpdated(
            is_first=True,
            is_renamed=True,
            skin="koi-pond",
            accessory_count=1,
            eye_style="smooth",
            has_eye_colour=True,
        ),
    )
    assert (event["user"], event["operation"]) == ({"id": FAKE_USER_ID}, "update_mascot")
    assert event["audit"] == [{"msg": "mascot updated", "actor": FAKE_USER_ID, "skin": "koi-pond"}]
    assert "Momo" not in str(event)


@pytest.mark.parametrize(("was_called", "is_renamed"), [("Momo", False), ("GAIA", True)])
async def test_a_later_save_says_whether_the_name_changed(
    client: AsyncClient, was_called: str, is_renamed: bool
):
    _, _, capture, _ = await _put(client, SAVED, before=_stored(name=was_called))

    reported = capture.call_args.args[1]
    assert (reported.is_first, reported.is_renamed) == (False, is_renamed)


@pytest.mark.parametrize(
    "wrong",
    [
        {"name": "   "},
        {"name": "M" * 25},
        {"name": "Mo\nmo"},
        {"name": "Mo\x00mo"},
        {"skin": "tartan"},
        {"headwear": "monocle"},
        {"hat": "beret"},
    ],
)
async def test_a_gaia_outside_the_rules_is_refused_and_not_stored(
    client: AsyncClient, wrong: dict[str, object]
):
    response, save, capture, _ = await _put(client, {**SAVED, **wrong}, before=None)

    assert response.status_code == 422
    save.assert_not_awaited()
    capture.assert_not_called()


async def test_spaces_around_a_name_are_dropped(client: AsyncClient):
    response, _, _, _ = await _put(client, {**SAVED, "name": "  Momo "}, before=None)

    assert response.json()["name"] == "Momo"


@pytest.mark.parametrize(("stored", "theirs"), [(_stored(), MOMO), (None, None)])
async def test_the_gaia_read_back_is_the_users_own(
    stored: MascotDocument | None, theirs: Mascot | None
):
    with patch(
        "app.services.user_mascot.user_mascot_repository.get", AsyncMock(return_value=stored)
    ) as read:
        assert await get_mascot(FAKE_USER_ID) == theirs

    read.assert_awaited_once_with(FAKE_USER_ID)
