"""The analytics catalog's closed vocabularies name exactly the app's own enums' values."""

from enum import StrEnum
from typing import get_args

import pytest

from app.constants.briefing import BriefChannel, DailyBriefDays
from app.constants.workflows import WorkflowDelivery
from app.models.connected_app_models import (
    ConnectedAppAccess,
    ConnectedAppRegistration,
    ConnectedAppRevokeReason,
)
from shared.py.analytics.catalog.connected_apps import (
    ConnectedAppAccessName,
    ConnectedAppRegistrationName,
    ConnectedAppRevokeReasonName,
)
from shared.py.analytics.catalog.settings import BriefChannelName, DailyBriefDaysName
from shared.py.analytics.catalog.workflows import WorkflowDeliveryMode


@pytest.mark.parametrize(
    ("catalog", "registry"),
    [
        (WorkflowDeliveryMode, WorkflowDelivery),
        (DailyBriefDaysName, DailyBriefDays),
        (BriefChannelName, BriefChannel),
        (ConnectedAppRevokeReasonName, ConnectedAppRevokeReason),
        (ConnectedAppAccessName, ConnectedAppAccess),
        (ConnectedAppRegistrationName, ConnectedAppRegistration),
    ],
    ids=[
        "delivery",
        "daily_days",
        "brief_channel",
        "connected_app_revoke_reason",
        "connected_app_access",
        "connected_app_registration",
    ],
)
def test_the_catalog_names_every_value_and_nothing_else(
    catalog: object, registry: type[StrEnum]
) -> None:
    assert set(get_args(catalog)) == {member.value for member in registry}
