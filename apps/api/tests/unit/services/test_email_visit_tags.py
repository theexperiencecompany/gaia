"""Links back to GAIA say which email they are in; every other link stays as it was written."""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.constants.email import EmailKind
from app.services.email.visit_tags import tag_visits

WIN_BACK = "utm_source=gaia&amp;utm_medium=email&amp;utm_campaign=win_back"


@pytest.fixture(autouse=True)
def cloud() -> Iterator[None]:
    hosts = SimpleNamespace(
        FRONTEND_URL="https://heygaia.io", SHORTLINK_BASE_URL="https://heygaia.link"
    )
    with patch("app.services.email.visit_tags.settings", hosts):
        yield


@pytest.mark.parametrize(
    ("written", "sent"),
    [
        ("https://heygaia.io/login", f"https://heygaia.io/login?{WIN_BACK}"),
        ("https://heygaia.link/abc", f"https://heygaia.link/abc?{WIN_BACK}"),
        ("https://heygaia.io", f"https://heygaia.io?{WIN_BACK}"),
        (
            "https://heygaia.io/settings?tab=a%20b&amp;empty=#plan",
            f"https://heygaia.io/settings?tab=a%20b&amp;empty=&amp;{WIN_BACK}#plan",
        ),
        (
            "https://heygaia.io/c?utm_campaign=launch",
            "https://heygaia.io/c?utm_campaign=launch&amp;utm_source=gaia&amp;utm_medium=email",
        ),
    ],
)
def test_a_link_to_a_gaia_page_names_the_email(written: str, sent: str) -> None:
    html = '<p>Hi</p>\n<a\n  style="color: red"\n  href="{}"\n>Open</a>'

    assert tag_visits(html.format(written), EmailKind.WIN_BACK, None) == html.format(sent)


def test_a_step_is_named_too_on_every_link() -> None:
    link = '<a href="https://heygaia.io/c{}">Open</a>'
    tags = "?utm_source=gaia&amp;utm_medium=email&amp;utm_campaign=getting_started&amp;utm_content=first_win"

    assert tag_visits(link.format("") * 2, EmailKind.GETTING_STARTED, "first_win") == (
        link.format(tags) * 2
    )


@pytest.mark.parametrize(
    "html",
    [
        '<a href="https://api.heygaia.io/api/v1/notifications/unsubscribe?token=a.b">Stop</a>',
        '<a href="https://heygaia.io/api/v1/notifications/unsubscribe?token=a.b">Self-hosted</a>',
        '<a href="https://discord.heygaia.io">Another site</a>',
        '<a href="https://cal.com/founder?from=https://heygaia.io">Another site</a>',
        '<a href="mailto:hey@heygaia.io">Write</a>',
        '<img src="https://heygaia.io/logo.png">',
        '<link href="https://heygaia.io/fonts.css">',
        "https://heygaia.io in the text",
    ],
)
def test_everything_else_stays_as_written(html: str) -> None:
    assert tag_visits(html, EmailKind.BRIEF, None) == html
