"""A link placeholder: what a model may carry instead of a URL, and where it turns back into one.

The owner's live links are mocked at the repository seam; the same round trip over
real Postgres is in tests/integration/real/test_links_real.py.
"""

import base64
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
import re
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config.settings import settings
from app.models.short_link_models import (
    RecordTarget,
    ShortLink,
    ShortLinkTargetType,
    WorkspaceFileTarget,
)
from app.services.links import placeholders
from app.services.links.placeholders import (
    PLACEHOLDER_PREFIX,
    UNAVAILABLE_LINK,
    connect_placeholder,
    link_placeholder,
    releasable_end,
    resolve_link_placeholders,
    resolve_link_placeholders_many,
)

OWNER = "507f1f77bcf86cd799439011"
FILE = WorkspaceFileTarget(
    type=ShortLinkTargetType.WORKSPACE_FILE,
    conversation_id="conv-1",
    path="reports/Q3 plan (final).html",
)
TOKEN = link_placeholder(FILE)


@pytest.fixture
def live() -> Iterator[AsyncMock]:
    with patch(
        "app.services.links.placeholders.short_link_repository.live_by_short_ids",
        AsyncMock(return_value=[ShortLink(slug="abcdefghijk", user_id=OWNER, target=FILE)]),
    ) as read:
        yield read


@pytest.fixture
def warned() -> Iterator[MagicMock]:
    with patch.object(placeholders, "log") as log:
        yield log.warning


def _url() -> str:
    return f"{settings.SHORTLINK_BASE_URL}/abcdefghijk"


def _legacy(raw: str) -> str:
    """Return raw as the base64 token placeholders carried before short ids, still in stored replies."""
    return PLACEHOLDER_PREFIX + base64.urlsafe_b64encode(raw.encode()).rstrip(b"=").decode()


LEGACY_TOKEN = _legacy(
    '{"type":"workspace_file","conversation_id":"conv-1","path":"reports/Q3 plan (final).html"}'
)


class TestPlaceholder:
    def test_a_placeholder_names_no_url_and_survives_any_path(self) -> None:
        assert TOKEN.startswith(PLACEHOLDER_PREFIX)
        assert settings.SHORTLINK_BASE_URL not in TOKEN
        assert " " not in TOKEN and "/" not in TOKEN

    def test_a_placeholder_is_a_short_id_the_same_for_its_target_every_time(self) -> None:
        """Regression: a model miscopied 3 of a 170-character base64 token and the link vanished."""
        other = RecordTarget(type=ShortLinkTargetType.WORKFLOW_RUN, id="exec_1")

        assert re.fullmatch(rf"{PLACEHOLDER_PREFIX}[a-z2-7]{{10}}", TOKEN)
        assert link_placeholder(FILE.model_copy()) == TOKEN
        assert link_placeholder(other) != TOKEN

    async def test_it_resolves_to_its_targets_live_link_under_the_owner(
        self, live: AsyncMock
    ) -> None:
        assert await resolve_link_placeholders(OWNER, f"Here: {TOKEN}.") == f"Here: {_url()}."
        live.assert_awaited_once_with(
            OWNER, [link_placeholder(FILE).removeprefix(PLACEHOLDER_PREFIX)]
        )

    async def test_the_bubbles_of_a_whole_screen_read_the_owners_links_once(
        self, live: AsyncMock
    ) -> None:
        texts = [f"see {TOKEN} ({n})" for n in range(5)]

        resolved = await resolve_link_placeholders_many(OWNER, texts)

        assert resolved == [f"see {_url()} ({n})" for n in range(5)]
        live.assert_awaited_once()

    async def test_a_screen_without_placeholders_reads_no_links(self, live: AsyncMock) -> None:
        assert await resolve_link_placeholders_many(OWNER, ["plain", "text"]) == ["plain", "text"]
        live.assert_not_awaited()

    async def test_a_token_stored_before_the_short_id_still_resolves(self, live: AsyncMock) -> None:
        text = f"[the report]({LEGACY_TOKEN}) and {LEGACY_TOKEN}"
        assert (
            await resolve_link_placeholders(OWNER, text) == f"[the report]({_url()}) and {_url()}"
        )

    async def test_a_markdown_link_keeps_its_label(self, live: AsyncMock) -> None:
        text = f"[the report]({TOKEN})"
        assert await resolve_link_placeholders(OWNER, text) == f"[the report]({_url()})"

    async def test_a_target_no_longer_shared_says_its_link_is_unavailable(
        self, live: AsyncMock, warned: MagicMock
    ) -> None:
        live.return_value = []
        text = f"Open [the report]({TOKEN}) or {TOKEN}."
        assert await resolve_link_placeholders(OWNER, text) == (
            f"Open the report {UNAVAILABLE_LINK} or {UNAVAILABLE_LINK}."
        )
        warned.assert_called_once_with(
            "link placeholder named no live link",
            user_id=OWNER,
            token_format="short_id",
            token_length=len(TOKEN.removeprefix(PLACEHOLDER_PREFIX)),
            reason="no_live_link",
        )

    @pytest.mark.parametrize(
        "token",
        [
            # A miscopied short id names no live link.
            f"{PLACEHOLDER_PREFIX}abcdefghij",
            _legacy("nope"),
            _legacy('{"type": "workspace_file", "conversation_id": "conv-1"}'),
            _legacy('{"type": "nope", "id": "t1"}'),
            _legacy('{"type": "todo_deliverable"}'),
        ],
    )
    async def test_a_token_naming_no_live_link_shows_it_is_unavailable_and_warns_with_its_shape(
        self, live: AsyncMock, warned: MagicMock, token: str
    ) -> None:
        text = await resolve_link_placeholders(OWNER, f"Daily sales KPI snapshot:\n{token}")

        assert text.startswith(f"Daily sales KPI snapshot:\n{UNAVAILABLE_LINK}")
        warned.assert_called_once()
        assert token.removeprefix(PLACEHOLDER_PREFIX) not in repr(warned.call_args)

    async def test_without_a_user_nothing_resolves(self, live: AsyncMock) -> None:
        assert await resolve_link_placeholders(None, TOKEN) == TOKEN
        live.assert_not_awaited()


class TestReleasableEnd:
    @pytest.mark.parametrize(
        ("text", "held"),
        [
            ("plain text", ""),
            ("see g", "g"),
            ("see gaia-li", "gaia-li"),
            (f"see {TOKEN}", TOKEN),
            ("see [the report", "[the report"),
            ("see [the report]", "[the report]"),
            ("see [the report](gaia-l", "[the report](gaia-l"),
            (f"see [the report]({TOKEN}", f"[the report]({TOKEN}"),
        ],
    )
    def test_a_tail_that_may_still_be_a_placeholder_is_held(self, text: str, held: str) -> None:
        assert text[releasable_end(text) :] == held

    @pytest.mark.parametrize(
        "text",
        [
            f"see {TOKEN} now",
            f"see [the report]({TOKEN}) now",
            "see [1] and more",
            "see [docs](https://example.com",
        ],
    )
    def test_a_settled_tail_goes_out_whole(self, text: str) -> None:
        assert releasable_end(text) == len(text)


@pytest.mark.parametrize("path", ["a", "ab", "abc"])
async def test_a_legacy_token_carries_no_padding_and_resolves_whole(path: str) -> None:
    target = FILE.model_copy(update={"path": path})
    token = _legacy(target.model_dump_json())
    link = ShortLink(slug="abcdefghijk", user_id=OWNER, target=target)
    with patch(
        "app.services.links.placeholders.short_link_repository.live_by_short_ids",
        AsyncMock(return_value=[link]),
    ):
        assert await resolve_link_placeholders(OWNER, f"({token})") == f"({_url()})"


@pytest.mark.regression
@pytest.mark.parametrize(
    "dead", [{"suspended": True}, {"expires_at": datetime(2026, 1, 1, tzinfo=UTC)}]
)
async def test_a_link_that_no_longer_opens_reads_as_unavailable(
    live: AsyncMock, dead: dict[str, object]
) -> None:
    link = ShortLink(slug="abcdefghijk", user_id=OWNER, target=FILE)
    live.return_value = [link.model_copy(update=dead)]

    assert await resolve_link_placeholders(OWNER, f"See {TOKEN}") == f"See {UNAVAILABLE_LINK}"


async def test_a_link_that_expires_later_still_resolves(live: AsyncMock) -> None:
    link = ShortLink(slug="abcdefghijk", user_id=OWNER, target=FILE)
    later = datetime.now(UTC) + timedelta(days=1)
    live.return_value = [link.model_copy(update={"expires_at": later})]

    assert UNAVAILABLE_LINK not in await resolve_link_placeholders(OWNER, f"See {TOKEN}")


class TestConnectPlaceholders:
    """A connect placeholder turns into its login-free connect link where the reply is delivered."""

    async def test_resolves_to_the_live_connect_link(self) -> None:
        link = "https://heygaia.io/connect/code123"
        resolve = AsyncMock(return_value={"abcdefghij": link})
        with patch.object(placeholders, "resolve_connect_placeholders", resolve):
            text = await resolve_link_placeholders(
                OWNER, f"[connect firecrawl]({connect_placeholder('abcdefghij')})."
            )

        resolve.assert_awaited_once_with(OWNER, ["abcdefghij"])
        assert text == f"[connect firecrawl]({link})."

    async def test_one_naming_no_link_reads_unavailable(self, warned: MagicMock) -> None:
        resolve = AsyncMock(return_value={"abcdefghij": None})
        with patch.object(placeholders, "resolve_connect_placeholders", resolve):
            text = await resolve_link_placeholders(OWNER, connect_placeholder("abcdefghij"))

        assert text == UNAVAILABLE_LINK
        warned.assert_called_once()
