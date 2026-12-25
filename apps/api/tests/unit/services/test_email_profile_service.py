"""Unit tests for email_profile_service (email -> person preview resolution).

Sources (Google contacts, Gravatar, domain favicon) degrade silently and
merge field-wise in priority order; results are cached per (user, email).
"""

from collections.abc import Awaitable, Callable
import hashlib
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx

from app.constants.email import (
    DOMAIN_FAVICON_SIZE,
    EMAIL_PROFILE_CACHE_KEY_TEMPLATE,
    GOOGLE_CONTACTS_SOURCE_NAME,
    GRAVATAR_PROFILE_URL_TEMPLATE,
    GRAVATAR_SOURCE_NAME,
    OTHER_CONTACTS_READ_MASK,
    OTHER_CONTACTS_SEARCH_ENDPOINT,
    PEOPLE_GET_ENDPOINT_TEMPLATE,
    PEOPLE_SEARCH_ENDPOINT,
    PEOPLE_SEARCH_READ_MASK,
)
from app.constants.integrations import GOOGLE_FAVICON_URL
from app.models.composio_schemas.google_people import GooglePerson, GooglePersonPhoto
from app.models.search_models import URLResponse
from app.services.composio.proxy_client import ProxyRequest
from app.services.email_profile_service import (
    _domain_favicon_profile,
    _fetch_gravatar_profile,
    _merge_profiles,
    _person_to_profile,
    _pick_photo,
    _ProfileFields,
    _search_google_people,
    fetch_email_profile,
    fetch_email_profiles,
)
from tests.helpers import present

_MOD = "app.services.email_profile_service"
USER_ID = "507f1f77bcf86cd799439011"
EMAIL = "alice@example.com"


def _person(**overrides: object) -> dict:
    data: dict[str, object] = {
        "resourceName": "people/c123",
        "emailAddresses": [{"value": EMAIL}],
        "names": [{"displayName": "Alice Example"}],
        "photos": [{"url": "https://photos.example/avatar.jpg"}],
    }
    data.update(overrides)
    return data


def _search_result(person: dict) -> dict:
    return {"results": [{"person": person}]}


def _proxy_side_effect(search_payload: dict, get_payload: dict):
    async def fake_proxy_request(request: ProxyRequest) -> dict:
        endpoint = request.endpoint
        if "search" in str(endpoint):
            return search_payload
        return get_payload

    return fake_proxy_request


@pytest.fixture
def mock_http():
    """All network seams: People API proxy, Gravatar fetcher, Redis cache."""
    with (
        patch(f"{_MOD}.proxy_request", new_callable=AsyncMock) as m_proxy,
        patch(f"{_MOD}._fetch_gravatar_profile", new_callable=AsyncMock) as m_gravatar,
        patch(f"{_MOD}.get_cache", new_callable=AsyncMock) as m_get,
        patch(f"{_MOD}.set_cache", new_callable=AsyncMock) as m_set,
    ):
        m_proxy.return_value = {}
        m_gravatar.return_value = None
        m_get.return_value = None
        yield SimpleNamespace(proxy=m_proxy, gravatar=m_gravatar, get=m_get, set=m_set)


class TestFetchEmailProfile:
    async def test_invalid_email_returns_bare_url_response(self, mock_http):
        response = await fetch_email_profile(USER_ID, "not-an-email")

        assert response.url == "not-an-email"
        assert response.title is None
        assert response.favicon is None
        assert response.website_name is None
        mock_http.set.assert_not_awaited()

    async def test_serves_from_cache(self, mock_http):
        mock_http.get.return_value = {"title": "Cached Alice", "favicon": "https://x/f.png"}

        response = await fetch_email_profile(USER_ID, "mailto:alice@example.com")

        assert response.url == "mailto:alice@example.com"
        assert response.title == "Cached Alice"
        assert response.favicon == "https://x/f.png"
        mock_http.proxy.assert_not_awaited()
        mock_http.set.assert_not_awaited()

    async def test_resolves_google_contact_and_caches(self, mock_http):
        person = _person()
        mock_http.proxy.side_effect = _proxy_side_effect(
            _search_result(person),
            {
                "photos": [
                    {
                        "url": "https://photos.example/real.jpg",
                        "metadata": {"source": {"type": "PROFILE"}},
                    }
                ]
            },
        )

        response = await fetch_email_profile(USER_ID, EMAIL)

        assert response.url == EMAIL
        assert response.title == "Alice Example"
        assert response.favicon == "https://photos.example/real.jpg"
        assert response.website_name == GOOGLE_CONTACTS_SOURCE_NAME
        mock_http.set.assert_awaited_once()
        key, value, ttl = mock_http.set.await_args.args
        assert key == EMAIL_PROFILE_CACHE_KEY_TEMPLATE.format(user_id=USER_ID, email=EMAIL)
        assert "url" not in value
        assert value["title"] == "Alice Example"
        assert ttl == 24 * 60 * 60

    async def test_searches_both_people_surfaces_through_the_users_gmail_proxy(self, mock_http):
        """Saved contacts and other-contacts are each one GET through the user's Gmail connection, per the People API contract."""
        mock_http.proxy.side_effect = _proxy_side_effect(_search_result(_person()), {})

        await fetch_email_profile(USER_ID, EMAIL)

        search_requests = [
            call.args[0]
            for call in mock_http.proxy.await_args_list
            if call.args[0].endpoint in (PEOPLE_SEARCH_ENDPOINT, OTHER_CONTACTS_SEARCH_ENDPOINT)
        ]
        assert sorted(search_requests, key=lambda r: r.endpoint) == [
            ProxyRequest(
                user_id=USER_ID,
                toolkit="GMAIL",
                method="GET",
                endpoint=OTHER_CONTACTS_SEARCH_ENDPOINT,
                query={"query": EMAIL, "readMask": OTHER_CONTACTS_READ_MASK},
            ),
            ProxyRequest(
                user_id=USER_ID,
                toolkit="GMAIL",
                method="GET",
                endpoint=PEOPLE_SEARCH_ENDPOINT,
                query={"query": EMAIL, "readMask": PEOPLE_SEARCH_READ_MASK},
            ),
        ]

    async def test_full_photo_list_is_fetched_with_people_get_for_the_matched_contact(
        self, mock_http
    ):
        mock_http.proxy.side_effect = _proxy_side_effect(
            _search_result(_person(resourceName="people/c123")), {}
        )

        await fetch_email_profile(USER_ID, EMAIL)

        get_requests = [
            call.args[0]
            for call in mock_http.proxy.await_args_list
            if call.args[0].endpoint not in (PEOPLE_SEARCH_ENDPOINT, OTHER_CONTACTS_SEARCH_ENDPOINT)
        ]
        # Both search surfaces match the same person, so each fetches its photos.
        assert (
            get_requests
            == [
                ProxyRequest(
                    user_id=USER_ID,
                    toolkit="GMAIL",
                    method="GET",
                    endpoint=PEOPLE_GET_ENDPOINT_TEMPLATE.format(resource_name="people/c123"),
                    query={"personFields": "photos"},
                )
            ]
            * 2
        )

    async def test_freemail_domain_never_gets_domain_favicon(self, mock_http):
        mock_http.proxy.return_value = {}
        mock_http.gravatar.return_value = None

        response = await fetch_email_profile(USER_ID, "alice@gmail.com")

        assert response.favicon is None
        assert response.website_name is None

    async def test_company_domain_falls_back_to_favicon(self, mock_http):
        mock_http.proxy.return_value = {}
        mock_http.gravatar.return_value = None

        response = await fetch_email_profile(USER_ID, "alice@acme-corp.com")

        assert response.favicon == GOOGLE_FAVICON_URL.format(
            domain="acme-corp.com", size=DOMAIN_FAVICON_SIZE
        )
        assert response.website_name is None
        assert response.title is None

    async def test_gravatar_contributes_when_contacts_miss(self, mock_http):
        mock_http.proxy.return_value = {}
        mock_http.gravatar.return_value = URLResponse(
            title="Gravatar Alice",
            description="Public bio",
            favicon="https://gravatar.example/a.jpg",
            website_name=GRAVATAR_SOURCE_NAME,
            url="",
        )

        response = await fetch_email_profile(USER_ID, EMAIL)

        assert response.title == "Gravatar Alice"
        assert response.description == "Public bio"
        assert response.website_name == GRAVATAR_SOURCE_NAME

    async def test_empty_search_triggers_warmup_retry(self, mock_http):
        """A cold Google search endpoint must be warmed up (empty query) and retried before giving up."""
        calls = {"n": 0}

        async def fake_proxy_request(request: ProxyRequest) -> dict:
            calls["n"] += 1
            if calls["n"] <= 2:
                return {"results": []}
            return _search_result(_person())

        mock_http.proxy.side_effect = fake_proxy_request
        with patch(f"{_MOD}.PEOPLE_SEARCH_WARMUP_DELAY_SECONDS", 0):
            response = await fetch_email_profile(USER_ID, EMAIL)

        assert response.title == "Alice Example"
        assert calls["n"] >= 4

    async def test_proxy_failure_degrades_to_fallback(self, mock_http):
        mock_http.proxy.side_effect = RuntimeError("composio down")
        mock_http.gravatar.return_value = None

        response = await fetch_email_profile(USER_ID, EMAIL)

        assert response.url == EMAIL
        assert response.title is None


class TestFetchEmailProfiles:
    async def test_gather_keyed_by_original_input(self, mock_http):
        mock_http.proxy.return_value = {}
        mock_http.gravatar.return_value = None

        results = await fetch_email_profiles(USER_ID, ["alice@example.com", "bob@example.com"])

        assert set(results) == {"alice@example.com", "bob@example.com"}
        assert results["alice@example.com"].url == "alice@example.com"
        assert results["bob@example.com"].url == "bob@example.com"

    async def test_cache_hits_are_keyed_per_email(self, mock_http):
        mock_http.get.side_effect = lambda key, **kwargs: (
            {"title": "Alice"} if key.endswith("alice@example.com") else None
        )

        results = await fetch_email_profiles(USER_ID, ["alice@example.com", "bob@example.com"])

        assert results["alice@example.com"].title == "Alice"
        assert results["bob@example.com"].title is None


def _cold_search(
    search_payloads: list[dict | None],
) -> tuple[list[ProxyRequest], Callable[[ProxyRequest], Awaitable[dict | None]]]:
    """Answer each People search call in turn, and people.get with nothing."""
    requests: list[ProxyRequest] = []
    payloads = iter(search_payloads)

    async def fake_proxy_request(request: ProxyRequest) -> dict | None:
        requests.append(request)
        if request.endpoint == PEOPLE_SEARCH_ENDPOINT:
            return next(payloads)
        return {}

    return requests, fake_proxy_request


class TestSearchWarmupRetry:
    """Google's contact search returns empty until warmed up; the retry must repeat the original query."""

    async def test_a_cold_search_is_warmed_up_then_retried_with_the_same_request(self, mock_http):
        requests, fake = _cold_search([{"results": []}, {"results": []}, _search_result(_person())])
        mock_http.proxy.side_effect = fake

        with patch(f"{_MOD}.PEOPLE_SEARCH_WARMUP_DELAY_SECONDS", 0):
            profile = await _search_google_people(
                USER_ID, PEOPLE_SEARCH_ENDPOINT, EMAIL, PEOPLE_SEARCH_READ_MASK
            )

        assert profile is not None
        assert profile.title == "Alice Example"
        searches = [r for r in requests if r.endpoint == PEOPLE_SEARCH_ENDPOINT]
        assert [present(r.query)["query"] for r in searches] == [EMAIL, "", EMAIL]
        assert searches[2] == ProxyRequest(
            user_id=USER_ID,
            toolkit="GMAIL",
            method="GET",
            endpoint=PEOPLE_SEARCH_ENDPOINT,
            query={"query": EMAIL, "readMask": PEOPLE_SEARCH_READ_MASK},
        )

    async def test_a_retry_that_fails_finds_no_one_instead_of_raising(self, mock_http):
        requests, fake = _cold_search([{"results": []}, {"results": []}, None])
        mock_http.proxy.side_effect = fake

        with patch(f"{_MOD}.PEOPLE_SEARCH_WARMUP_DELAY_SECONDS", 0):
            profile = await _search_google_people(
                USER_ID, PEOPLE_SEARCH_ENDPOINT, EMAIL, PEOPLE_SEARCH_READ_MASK
            )

        assert profile is None
        assert len(requests) == 3


class TestPersonToProfile:
    def test_matches_email_and_extracts_fields(self):
        profile = _person_to_profile(
            GooglePerson.model_validate(
                {
                    "names": [{"displayName": "Alice Example"}],
                    "emailAddresses": [{"value": "ALICE@example.com "}],
                    "biographies": [{"value": "Works at X"}],
                    "photos": [{"url": "https://x/a.jpg"}],
                }
            ),
            EMAIL,
        )

        assert profile is not None
        assert profile.title == "Alice Example"
        assert profile.description == "Works at X"
        assert profile.favicon == "https://x/a.jpg"
        assert profile.website_name == GOOGLE_CONTACTS_SOURCE_NAME

    def test_returns_none_when_email_does_not_match(self):
        assert (
            _person_to_profile(
                GooglePerson.model_validate(
                    _person(emailAddresses=[{"value": "other@example.com"}])
                ),
                EMAIL,
            )
            is None
        )

    def test_returns_none_without_name_or_photo(self):
        assert (
            _person_to_profile(
                GooglePerson.model_validate({"emailAddresses": [{"value": EMAIL}]}), EMAIL
            )
            is None
        )

    def test_prefers_real_photo_over_monogram(self):
        photos = [
            GooglePersonPhoto(url="https://x/monogram.jpg", default=True),
            GooglePersonPhoto(url="https://x/real.jpg"),
        ]

        assert _pick_photo(photos) == "https://x/real.jpg"

    def test_pick_photo_prefers_profile_source(self):
        photos = [
            GooglePersonPhoto(url="https://x/real.jpg"),
            GooglePersonPhoto.model_validate(
                {"url": "https://x/profile.jpg", "metadata": {"source": {"type": "PROFILE"}}}
            ),
        ]

        assert _pick_photo(photos) == "https://x/profile.jpg"

    def test_pick_photo_empty(self):
        assert _pick_photo([]) is None
        assert _pick_photo([GooglePersonPhoto(default=True, url="https://x/m.jpg")]) is None


class TestMergeProfiles:
    def test_first_non_empty_field_wins_in_priority_order(self):
        merged = _merge_profiles(
            cast(
                "list[_ProfileFields | None]",  # URLResponse stands in for the same fields
                [
                    None,
                    URLResponse(title="Second", favicon="https://second/f.png", url=""),
                    URLResponse(title="First", description="d", url=""),
                ],
            )
        )

        assert merged.title == "Second"
        assert merged.description == "d"
        assert merged.favicon == "https://second/f.png"

    def test_empty_string_never_wins_a_field(self):
        merged = _merge_profiles(
            cast("list[_ProfileFields | None]", [URLResponse(title="", favicon="", url="")])
        )

        assert merged.title is None
        assert merged.favicon is None


class TestDomainFaviconProfile:
    def test_none_for_freemail(self):
        assert _domain_favicon_profile("alice@gmail.com") is None

    def test_favicon_for_company_domain(self):
        profile = _domain_favicon_profile("alice@acme-corp.com")

        assert profile is not None
        assert profile.favicon == GOOGLE_FAVICON_URL.format(
            domain="acme-corp.com", size=DOMAIN_FAVICON_SIZE
        )


_GRAVATAR_URL = GRAVATAR_PROFILE_URL_TEMPLATE.format(
    email_hash=hashlib.sha256(EMAIL.encode("utf-8")).hexdigest()
)


class TestFetchGravatarProfile:
    @respx.mock
    async def test_a_public_profile_maps_onto_the_preview_fields(self) -> None:
        respx.get(_GRAVATAR_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "entry": [
                        {
                            "displayName": "Alice G",
                            "name": {"formatted": "Alice Gravatar"},
                            "aboutMe": "Builds things",
                            "thumbnailUrl": "https://gravatar.example/a.jpg",
                        }
                    ]
                },
            )
        )

        profile = await _fetch_gravatar_profile(EMAIL)

        assert profile is not None
        assert profile.title == "Alice G"
        assert profile.description == "Builds things"
        assert profile.favicon == "https://gravatar.example/a.jpg"
        assert profile.website_name == GRAVATAR_SOURCE_NAME

    @respx.mock
    async def test_without_a_display_name_the_formatted_name_is_the_title(self) -> None:
        respx.get(_GRAVATAR_URL).mock(
            return_value=httpx.Response(200, json={"entry": [{"name": {"formatted": "Alice G"}}]})
        )

        profile = await _fetch_gravatar_profile(EMAIL)

        assert profile is not None
        assert profile.title == "Alice G"

    @respx.mock
    async def test_an_email_without_a_gravatar_has_no_profile(self) -> None:
        respx.get(_GRAVATAR_URL).mock(return_value=httpx.Response(404))

        assert await _fetch_gravatar_profile(EMAIL) is None

    @respx.mock
    async def test_a_profile_with_no_entries_has_no_profile(self) -> None:
        respx.get(_GRAVATAR_URL).mock(return_value=httpx.Response(200, json={"entry": []}))

        assert await _fetch_gravatar_profile(EMAIL) is None
