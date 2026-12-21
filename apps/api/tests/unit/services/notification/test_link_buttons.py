"""A link a message carries is a button every surface attaches, labelled by what it opens."""

import pytest

from app.constants.notifications import LinkPurpose
from app.models.notification.notification_models import (
    ActionConfig,
    ActionStyle,
    ActionType,
    NotificationAction,
    RedirectConfig,
)
from app.models.tell_models import TellLink
from app.services.notification.link_buttons import link_button

pytestmark = pytest.mark.unit


def _shape(action: NotificationAction) -> dict[str, object]:
    return action.model_dump(exclude={"id"})


def test_an_app_link_is_a_primary_in_app_redirect_that_closes_the_notification() -> None:
    button = link_button(TellLink(purpose=LinkPurpose.OPEN_TODO, url="/todos?todoId=t1"))

    assert _shape(button) == _shape(
        NotificationAction(
            type=ActionType.REDIRECT,
            label="View todo",
            style=ActionStyle.PRIMARY,
            config=ActionConfig(
                redirect=RedirectConfig(
                    url="/todos?todoId=t1", open_in_new_tab=False, close_notification=True
                )
            ),
        )
    )


def test_the_live_browser_opens_outside_the_app() -> None:
    button = link_button(TellLink(purpose=LinkPurpose.LIVE_BROWSER, url="https://live.test/s1"))

    assert button.label == "Open the browser"
    assert button.config.redirect is not None
    assert button.config.redirect.open_in_new_tab is True


def test_a_reconnect_button_names_its_app() -> None:
    button = link_button(
        TellLink(purpose=LinkPurpose.RECONNECT, url="/integrations?connect=gmail", name="Gmail")
    )

    assert button.label == "Reconnect Gmail"
