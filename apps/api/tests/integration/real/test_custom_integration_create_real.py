"""Creating a custom integration stores its row and its creator's link together, or neither."""

from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.services.integrations.custom_crud import insert_custom_integration
from tests.connector_factories import make_connector_doc, make_connector_spec

pytestmark = pytest.mark.usefixtures("real_redis")


async def test_a_failed_link_leaves_no_integration_row_behind(
    make_user: Callable[[], Awaitable[str]],
) -> None:
    user_id = await make_user()
    doc = make_connector_doc(str(uuid4()), user_id, make_connector_spec("cli"))

    with (
        patch(
            "app.services.integrations.custom_crud.add_user_integration",
            AsyncMock(side_effect=RuntimeError("link refused")),
        ),
        pytest.raises(RuntimeError, match="link refused"),
    ):
        await insert_custom_integration(user_id, doc)

    assert await integration_repository.get_custom(doc.integration_id) is None


async def test_a_created_integration_is_in_its_creators_workspace(
    make_user: Callable[[], Awaitable[str]],
) -> None:
    user_id = await make_user()
    doc = make_connector_doc(str(uuid4()), user_id, make_connector_spec("cli"))

    await insert_custom_integration(user_id, doc)

    assert await integration_repository.get_custom(doc.integration_id) is not None
    assert await user_integration_repository.get_for_user(user_id, doc.integration_id) is not None
