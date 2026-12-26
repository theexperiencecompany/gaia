"""The unsubscribe link in GAIA's email: what each way of using it stops, and what its page says."""

from collections.abc import Iterator
from html import unescape
import re
from typing import get_args
from unittest.mock import AsyncMock, MagicMock, patch

from httpx import AsyncClient, Response
from itsdangerous import URLSafeSerializer
import pytest

from app.config.settings import settings
from app.constants.email import EmailTopic
from app.services.notification.unsubscribe import _SALT, build_unsubscribe_url
from shared.py.analytics import UserId
from shared.py.analytics.catalog.notifications import NotificationUnsubscribed, UnsubscribedTopic
from shared.py.analytics.catalog.settings import SettingsEmailTopicsToggled

ENDPOINT = "app.api.v1.endpoints.notification"
PATH = "/api/v1/notifications/unsubscribe"
USER_ID = "507f1f77bcf86cd799439011"
SECRET = "unit-test-unsubscribe"  # pragma: allowlist secret


@pytest.fixture(autouse=True)
def signed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "EMAIL_UNSUBSCRIBE_SECRET", SECRET)
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://app.test")


@pytest.fixture
def stop_email() -> Iterator[AsyncMock]:
    with (
        patch(f"{ENDPOINT}.stop_email", new_callable=AsyncMock) as stop,
        patch(f"{ENDPOINT}.schedule_account_sync") as sync,
    ):
        yield stop
    assert sync.call_args_list == [((USER_ID,),)] * stop.await_count


@pytest.fixture
def captured() -> Iterator[MagicMock]:
    with (
        patch("app.services.notification.opt_out.capture") as capture,
        patch(f"{ENDPOINT}.capture", new=capture),
    ):
        yield capture


def link(topic: EmailTopic) -> str:
    return PATH + "?" + build_unsubscribe_url(USER_ID, topic).split("?", 1)[1]


def old_link(signed: object = USER_ID) -> str:
    """Return a link from before topics: its token signs the user and nothing else."""
    return f"{PATH}?token={URLSafeSerializer(SECRET, salt=_SALT).dumps(signed)}"


def said(page: Response) -> list[str]:
    """Return the page's words in reading order: title, text, buttons, then the way to Settings."""
    body = re.sub(r"<style>.*?</style>", "", page.text, flags=re.S).split("<body>")[1]
    words = (line.strip() for line in re.sub(r"<[^>]+>", "\n", body).split("\n"))
    return [unescape(line) for line in words if line]


STILL_IN_GAIA = "They'll still be waiting for you in GAIA."
STILL_SENT = "I'll still send receipts, support replies and anything your account needs."
BACK_ON = "Changed your mind? Turn it back on in Settings"


@pytest.mark.parametrize(
    ("topic", "asks", "says"),
    [
        (
            EmailTopic.BRIEFS,
            ["Stop getting briefs by email?", STILL_IN_GAIA, "Stop brief emails"],
            ["Done. No more brief emails.", STILL_IN_GAIA],
        ),
        (
            EmailTopic.UPDATES,
            [
                "Stop getting results and reminders by email?",
                STILL_IN_GAIA,
                "Stop these emails",
            ],
            ["Done. No more results or reminders by email.", STILL_IN_GAIA],
        ),
        (
            EmailTopic.TIPS,
            [
                "Stop getting tips and check-ins?",
                "That's ideas for what to hand me, badges, and a nudge when you've been away.",
                "Stop tips and check-ins",
            ],
            ["Done. No more tips or check-ins.", "Everything else stays on."],
        ),
        (
            EmailTopic.NEWS,
            [
                "Stop getting news and offers?",
                "That's what's new in GAIA, and a deal now and then.",
                "Stop news and offers",
            ],
            ["Done. No more news or offers.", "Everything else stays on."],
        ),
    ],
)
async def test_the_page_says_what_stops_before_and_after(
    client: AsyncClient,
    stop_email: AsyncMock,
    captured: MagicMock,
    topic: EmailTopic,
    asks: list[str],
    says: list[str],
) -> None:
    url = link(topic)
    page = await client.get(url)
    done = await client.post(url)

    assert said(page) == [*asks, "Stop all email"]
    assert said(done) == [*says, "Stop all email", BACK_ON]
    for shown in (page, done):
        assert f'action="?{url.split("?", 1)[1]}"' in shown.text
        assert 'src="https://app.test/images/logos/logo.webp"' in shown.text


async def test_the_page_of_an_all_email_link_says_what_still_comes(
    client: AsyncClient, stop_email: AsyncMock, captured: MagicMock
) -> None:
    assert said(await client.get(old_link())) == [
        "Stop all email from GAIA?",
        STILL_SENT,
        "Stop all email",
    ]
    assert said(await client.post(old_link())) == [
        "Done. No more email from GAIA.",
        STILL_SENT,
        BACK_ON,
    ]


@pytest.mark.parametrize("topic", EmailTopic)
async def test_opening_the_link_only_asks(
    client: AsyncClient, stop_email: AsyncMock, topic: EmailTopic
) -> None:
    page = await client.get(link(topic))

    assert page.status_code == 200
    assert page.text.count("<button") == 2
    assert 'value="topic"' in page.text
    assert 'value="all"' in page.text
    assert page.text.count('class="main"') == 1
    stop_email.assert_not_awaited()


@pytest.mark.parametrize("topic", EmailTopic)
async def test_a_mail_apps_one_click_stops_only_that_sort_of_email(
    client: AsyncClient, stop_email: AsyncMock, captured: MagicMock, topic: EmailTopic
) -> None:
    with patch(f"{ENDPOINT}.log") as log:
        done = await client.post(link(topic), data={"List-Unsubscribe": "One-Click"})

    assert done.status_code == 200
    log.set.assert_any_call(
        user={"id": USER_ID}, operation="unsubscribe_email_one_click", topic=topic
    )
    stop_email.assert_awaited_once_with(USER_ID, topic)
    captured.assert_called_once_with(UserId(USER_ID), NotificationUnsubscribed(topic=topic.value))


async def test_after_one_sort_stops_the_page_offers_the_rest_and_the_way_back(
    client: AsyncClient, stop_email: AsyncMock, captured: MagicMock
) -> None:
    done = await client.post(link(EmailTopic.TIPS), data={"stop": "topic"})

    assert "No more tips or check-ins." in done.text
    assert done.text.count('<button class="other"') == 1
    assert 'value="all"' in done.text
    assert 'href="https://app.test/settings/notifications"' in done.text


async def test_stop_all_email_stops_all_of_it(
    client: AsyncClient, stop_email: AsyncMock, captured: MagicMock
) -> None:
    done = await client.post(link(EmailTopic.TIPS), data={"stop": "all"})

    stop_email.assert_awaited_once_with(USER_ID, None)
    captured.assert_called_once_with(UserId(USER_ID), NotificationUnsubscribed(topic="all"))
    assert "No more email from GAIA." in done.text
    assert "<button" not in done.text


async def test_a_link_from_before_topics_still_stops_everything(
    client: AsyncClient, stop_email: AsyncMock, captured: MagicMock
) -> None:
    page = await client.get(old_link())
    assert "Stop all email from GAIA?" in page.text
    assert page.text.count("<button") == 1

    await client.post(old_link())

    stop_email.assert_awaited_once_with(USER_ID, None)


@pytest.mark.parametrize(
    "url",
    [
        f"{PATH}?token=made-up",
        old_link([USER_ID, "no_such_topic"]),
        old_link({"user": USER_ID}),
        old_link()[:-1],
    ],
    ids=["made-up", "unknown-topic", "wrong-shape", "cut-short"],
)
async def test_a_broken_link_stops_nothing_and_says_where_to_go(
    client: AsyncClient, stop_email: AsyncMock, url: str
) -> None:
    for reply in (await client.get(url), await client.post(url)):
        assert reply.status_code == 400
        assert said(reply) == [
            "This link doesn't work",
            "It may have been cut short. You can also choose what I email you in Settings.",
            "Open Settings",
        ]
        assert 'href="https://app.test/settings/notifications"' in reply.text
    stop_email.assert_not_awaited()


async def test_a_link_signed_for_something_that_is_not_a_user_stops_nothing(
    client: AsyncClient, stop_email: AsyncMock
) -> None:
    assert (await client.post(old_link("system"))).status_code == 500
    stop_email.assert_not_awaited()


def test_every_topic_can_be_reported_as_stopped() -> None:
    assert set(get_args(UnsubscribedTopic)) == {topic.value for topic in EmailTopic} | {"all"}


async def test_the_switches_read_and_write_one_sort_at_a_time(
    client: AsyncClient, captured: MagicMock
) -> None:
    get = AsyncMock(return_value=MagicMock(email_topic_prefs={EmailTopic.TIPS: False}))
    preferences = "/api/v1/notifications/preferences/email-topics"
    with (
        patch("app.services.notification.channel_preferences.user_repository.get", new=get),
        patch(f"{ENDPOINT}.user_repository.set_email_topics", new_callable=AsyncMock) as save,
        patch(f"{ENDPOINT}.schedule_account_sync") as sync,
        patch(f"{ENDPOINT}.log") as log,
    ):
        stored = await client.get(preferences)
        saved = await client.put(preferences, json={"tips": False, "updates": True})
        await client.put(preferences, json={"news": False})

    assert stored.json() == {"updates": True, "tips": False, "news": True}
    assert saved.json() == {"updates": True, "tips": False, "news": True}
    # The signed-in user of every test client.
    [me] = {call.args[0] for call in get.await_args_list}
    assert [call.args for call in save.await_args_list] == [
        (me, {EmailTopic.UPDATES: True, EmailTopic.TIPS: False}),
        (me, {EmailTopic.NEWS: False}),
    ]
    assert sync.call_args_list == [((me,),), ((me,),)]
    assert [call.args for call in captured.call_args_list] == [
        (
            UserId(me),
            SettingsEmailTopicsToggled(topics_enabled=["updates"], topics_disabled=["tips"]),
        ),
        (UserId(me), SettingsEmailTopicsToggled(topics_enabled=[], topics_disabled=["news"])),
    ]
    log.set.assert_any_call(user={"id": me}, operation="get_email_topics")
    log.set.assert_any_call(user={"id": me}, operation="update_email_topics")
