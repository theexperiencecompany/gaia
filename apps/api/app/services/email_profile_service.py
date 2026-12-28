"""Resolve an email address to a person preview (name, photo, bio).

Powers link previews for email anchors in chat markdown. Sources, merged
field-wise in priority order (the same surface Gmail itself draws from):

1. Saved Google contacts (People API people:searchContacts) — saved names and photos.
2. Other contacts (otherContacts:search) — anyone the user has ever emailed.
3. Gravatar public profile — name, avatar, and bio for addresses with one.
4. Domain favicon — for company addresses with no personal photo.

Cached per (user, email) in Redis, since contact lookups are user-specific
and must never share the global URL-metadata cache.
"""

import asyncio
from collections.abc import Iterable, Sequence
import hashlib
from typing import cast

import httpx
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.constants.email import (
    DOMAIN_FAVICON_SIZE,
    EMAIL_PROFILE_CACHE_KEY_TEMPLATE,
    EMAIL_PROFILE_CACHE_TTL_SECONDS,
    FREEMAIL_DOMAINS,
    GOOGLE_CONTACTS_SOURCE_NAME,
    GRAVATAR_CONNECT_TIMEOUT_SECONDS,
    GRAVATAR_PROFILE_URL_TEMPLATE,
    GRAVATAR_SOURCE_NAME,
    GRAVATAR_TIMEOUT_SECONDS,
    OTHER_CONTACTS_READ_MASK,
    OTHER_CONTACTS_SEARCH_ENDPOINT,
    PEOPLE_GET_ENDPOINT_TEMPLATE,
    PEOPLE_SEARCH_ENDPOINT,
    PEOPLE_SEARCH_READ_MASK,
    PEOPLE_SEARCH_WARMUP_DELAY_SECONDS,
)
from app.constants.integrations import GOOGLE_FAVICON_URL
from app.db.redis import get_cache, set_cache
from app.models.composio_schemas.google_people import (
    GooglePeopleSearchResponseData,
    GooglePerson,
    GooglePersonPhoto,
)
from app.models.search_models import URLResponse
from app.services.composio.proxy_client import ProxyRequest, proxy_request
from app.utils.email_utils import normalize_email
from shared.py.wide_events import log

_GMAIL_TOOLKIT = "GMAIL"
_GRAVATAR_TIMEOUT = httpx.Timeout(
    GRAVATAR_TIMEOUT_SECONDS, connect=GRAVATAR_CONNECT_TIMEOUT_SECONDS
)


class _ProfileFields(BaseModel):
    """One source's contribution to an email preview.

    Every field is optional because each source knows only part of the picture —
    a domain favicon has no name, Gravatar has no ``website_name`` of its own.
    None means "no opinion", which is what ``_merge_profiles`` falls through on.
    """

    title: str | None = None
    description: str | None = None
    favicon: str | None = None
    website_name: str | None = None


class _GravatarName(BaseModel):
    model_config = ConfigDict(extra="ignore")

    formatted: str | None = None


class _GravatarEntry(BaseModel):
    """The fields of a Gravatar profile entry a preview reads."""

    model_config = ConfigDict(extra="ignore", alias_generator=to_camel)

    display_name: str | None = None
    name: _GravatarName | None = None
    about_me: str | None = None
    thumbnail_url: str | None = None


class _GravatarProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    entry: list[_GravatarEntry] = Field(default_factory=list)


def _first_value(values: Iterable[str | None]) -> str | None:
    """First non-empty value across a People API field's entries."""
    return next((value for value in values if value), None)


def _pick_photo(photos: list[GooglePersonPhoto]) -> str | None:
    """Best real photo: prefer the Google account (PROFILE) photo, skip monograms.

    default=true marks Google's generated letter avatars — returning None
    instead lets the merge fall through to a source with an actual photo.
    """
    real = [photo for photo in photos if photo.url and not photo.default]
    for photo in real:
        source = photo.metadata.source if photo.metadata else None
        if source is not None and source.type == "PROFILE":
            return photo.url
    return real[0].url if real else None


def _person_to_profile(person: GooglePerson, email: str) -> _ProfileFields | None:
    """Map a People API person to profile fields, if it matches the email."""
    # Unmutated: any placeholder for a missing value never equals a normalized address.
    emails = {
        (entry.value or "").strip().lower()  # pragma: no mutate
        for entry in person.email_addresses
    }
    if email not in emails:
        return None
    name = _first_value(entry.display_name for entry in person.names)
    photo = _pick_photo(person.photos)
    if not name and not photo:
        return None
    return _ProfileFields(
        title=name,
        description=_first_value(entry.value for entry in person.biographies),
        favicon=photo,
        website_name=GOOGLE_CONTACTS_SOURCE_NAME,
    )


async def _people_search(
    user_id: str, endpoint: str, query: str, read_mask: str
) -> GooglePeopleSearchResponseData | None:
    """One People API search call via the Composio Gmail proxy, or None.

    Any failure (Gmail not connected, missing scope, provider error) degrades
    silently to the next source — previews must never surface errors.
    """
    try:
        result = await proxy_request(
            ProxyRequest(
                user_id=user_id,
                toolkit=_GMAIL_TOOLKIT,
                method="GET",
                endpoint=endpoint,
                query={"query": query, "readMask": read_mask},
            )
        )
    except Exception as exc:
        log.debug(
            "email_profile people search failed",
            endpoint=endpoint,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return None
    return None if result is None else GooglePeopleSearchResponseData.model_validate(result)


async def _search_google_people(
    user_id: str, endpoint: str, email: str, read_mask: str
) -> _ProfileFields | None:
    """Search one People API surface for the email, with Google's warmup retry.

    Both contact-search endpoints return empty after a period of inactivity
    until a warmup (empty-query) request is sent; retry once after warming up.
    """
    data = await _people_search(user_id, endpoint, email, read_mask)
    if data is None:
        return None
    if not data.results:
        await _people_search(user_id, endpoint, "", read_mask)
        await asyncio.sleep(PEOPLE_SEARCH_WARMUP_DELAY_SECONDS)
        data = (
            await _people_search(user_id, endpoint, email, read_mask)
            or GooglePeopleSearchResponseData()
        )

    for result in data.results:
        person = result.person
        profile = _person_to_profile(person, email)
        if profile is not None:
            profile.favicon = await _fetch_profile_photo(user_id, person) or profile.favicon
            return profile
    return None


async def _fetch_profile_photo(user_id: str, person: GooglePerson) -> str | None:
    """Fetch a saved contact's full photo list and pick the real one.

    searchContacts only returns the contact-card photo, which for contacts without
    an explicit picture is a generated gradient/monogram not flagged as default.
    people.get on the same resource also returns PROFILE-source photos — the
    person's actual Google account picture — which _pick_photo prefers.
    """
    # Unmutated: any placeholder for a missing name fails the people/ check the same way.
    resource_name = person.resource_name or ""  # pragma: no mutate
    if not resource_name.startswith("people/"):
        return None
    try:
        full = await proxy_request(
            ProxyRequest(
                user_id=user_id,
                toolkit=_GMAIL_TOOLKIT,
                method="GET",
                endpoint=PEOPLE_GET_ENDPOINT_TEMPLATE.format(resource_name=resource_name),
                query={"personFields": "photos"},
            )
        )
    except Exception as exc:
        log.debug(
            "email_profile people.get failed",
            resource_name=resource_name,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return None
    return _pick_photo(GooglePerson.model_validate(full or {}).photos)


async def _fetch_gravatar_profile(email: str) -> _ProfileFields | None:
    """Fetch the public Gravatar profile for an email, if one exists."""
    email_hash = hashlib.sha256(email.encode("utf-8")).hexdigest()
    try:
        async with httpx.AsyncClient(timeout=_GRAVATAR_TIMEOUT, follow_redirects=True) as client:
            response = await client.get(
                GRAVATAR_PROFILE_URL_TEMPLATE.format(email_hash=email_hash),
                headers={"User-Agent": "GAIA"},
            )
        if response.status_code != httpx.codes.OK:
            return None
        entries = _GravatarProfile.model_validate(response.json()).entry
    except (httpx.HTTPError, ValueError) as exc:
        log.debug(
            "email_profile gravatar lookup failed", error=str(exc), error_type=type(exc).__name__
        )
        return None

    if not entries:
        return None
    entry = entries[0]
    name = entry.display_name or (entry.name.formatted if entry.name else None)
    return _ProfileFields(
        title=name,
        description=entry.about_me,
        favicon=entry.thumbnail_url,
        website_name=GRAVATAR_SOURCE_NAME,
    )


def _domain_favicon_profile(email: str) -> _ProfileFields | None:
    """Company-domain favicon as a last-resort avatar (never for freemail)."""
    domain = email.split("@", 1)[1]
    if domain in FREEMAIL_DOMAINS:
        return None
    return _ProfileFields(
        favicon=GOOGLE_FAVICON_URL.format(domain=domain, size=DOMAIN_FAVICON_SIZE)
    )


def _merge_profiles(profiles: Sequence[_ProfileFields | None]) -> _ProfileFields:
    """First non-empty value per field across sources, in priority order."""
    merged = _ProfileFields()
    for profile in profiles:
        if profile is None:
            continue
        # `or None` so an empty string never wins a field and never reaches the
        # response as "" where the dict version left the key unset.
        merged.title = merged.title or profile.title or None
        merged.description = merged.description or profile.description or None
        merged.favicon = merged.favicon or profile.favicon or None
        merged.website_name = merged.website_name or profile.website_name or None
    return merged


async def fetch_email_profile(user_id: str, raw_value: str) -> URLResponse:
    """Resolve an email (or mailto: URL) to preview metadata for the user.

    Always returns a URLResponse; when no source knows the address, all
    fields except url are None and the frontend shows its fallback.
    """
    email = normalize_email(raw_value)
    if email is None:
        return URLResponse(url=raw_value)

    cache_key = EMAIL_PROFILE_CACHE_KEY_TEMPLATE.format(user_id=user_id, email=email)
    # This key only ever stores what the write below puts there — a URLResponse minus its url.
    cached = cast("dict[str, object] | None", await get_cache(cache_key))
    if cached:
        return URLResponse.model_validate({**cached, "url": raw_value})

    contacts, other_contacts, gravatar = await asyncio.gather(
        _search_google_people(user_id, PEOPLE_SEARCH_ENDPOINT, email, PEOPLE_SEARCH_READ_MASK),
        _search_google_people(
            user_id, OTHER_CONTACTS_SEARCH_ENDPOINT, email, OTHER_CONTACTS_READ_MASK
        ),
        _fetch_gravatar_profile(email),
    )
    profile = _merge_profiles([contacts, other_contacts, gravatar, _domain_favicon_profile(email)])
    response = URLResponse(
        title=profile.title,
        description=profile.description,
        favicon=profile.favicon,
        website_name=profile.website_name,
        website_image=None,
        url=raw_value,
    )
    await set_cache(
        cache_key, response.model_dump(exclude={"url"}), EMAIL_PROFILE_CACHE_TTL_SECONDS
    )
    return response


async def fetch_email_profiles(user_id: str, raw_values: list[str]) -> dict[str, URLResponse]:
    """Resolve several emails concurrently, keyed by the original input."""
    results = await asyncio.gather(
        *(fetch_email_profile(user_id, value) for value in raw_values),
        return_exceptions=True,
    )
    return {
        raw_value: result
        for raw_value, result in zip(raw_values, results)
        if isinstance(result, URLResponse)
    }
