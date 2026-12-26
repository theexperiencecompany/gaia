"""Minting the "What stopped you?" link fails loudly when nothing was stored."""

from unittest.mock import AsyncMock, patch

import pytest

from app.db.repositories.errors import RepositoryError
from app.db.repositories.why_left import WhyLeftRepository

USER_ID = "6812f0b3c9a14e2b7d5a91cc"


async def test_a_link_that_was_not_stored_is_an_error_naming_the_user() -> None:
    with (
        patch.object(WhyLeftRepository, "_one", new=AsyncMock(return_value=None)),
        pytest.raises(RepositoryError, match=f"no answer token for user '{USER_ID}'"),
    ):
        await WhyLeftRepository().token_for(USER_ID)
