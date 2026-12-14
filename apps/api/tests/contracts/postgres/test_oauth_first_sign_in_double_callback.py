"""A new user's OAuth callback fired twice signs in once as new and once as returning, never a 500."""

from __future__ import annotations

import asyncio

import pytest

from app.services.oauth.oauth_service import store_user_info

pytestmark = pytest.mark.usefixtures("pg_engine")

EMAIL = "double.callback@example.com"


@pytest.mark.regression
async def test_double_first_sign_in_creates_one_user_and_one_new_flag() -> None:
    outcomes = await asyncio.gather(
        *(
            store_user_info("Ada", EMAIL, None, auth_method=None, external_side_effects=False)
            for _ in range(2)
        )
    )

    assert len({user_id for user_id, _ in outcomes}) == 1
    assert sorted(is_new for _, is_new in outcomes) == [False, True]
