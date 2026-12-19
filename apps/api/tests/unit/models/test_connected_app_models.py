"""What a connected app's access lets dispatch run."""

import pytest

from app.models.connected_app_models import ConnectedAppAccess
from app.models.execute_models import AllowedEffect

pytestmark = pytest.mark.unit


def test_only_read_and_write_access_lets_dispatch_run_a_write() -> None:
    assert ConnectedAppAccess.READ.effect is AllowedEffect.READ_ONLY
    assert ConnectedAppAccess.READ_WRITE.effect is AllowedEffect.READ_WRITE
