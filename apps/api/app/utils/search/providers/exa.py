"""Exa neural search (https://exa.ai) — primary free workhorse (20k req/mo)."""

import re
from typing import override

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.models.web_search_models import SearchResponse, SearchResultItem
from app.utils.search.providers.base import CredentialSearchProvider

_ENDPOINT = "https://api.exa.ai/search"
_TIMEOUT = 20.0
_MAX_HIGHLIGHT_CHARS = 800
_AUTH_HEADER = "x-api-key"
_SITE_OPERATOR_RE = re.compile(r"(?<!\S)(-)?site:(\S+)", re.IGNORECASE)
_SCHEME_PREFIX_RE = re.compile(r"^https?://", re.IGNORECASE)
_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")


def _split_site_operators(query: str) -> tuple[str, list[str], list[str]]:
    """Split site: and -site: operators into Exa domain filters and a cleaned query.

    Exa treats raw site: syntax inside query as semantic text rather than a
    strict domain filter. Moving valid domains into includeDomains and
    excludeDomains enforces exact host matching while keeping any path suffix on
    positive site: filters (e.g. github.com/org/repo/issues) in the query.
    """
    include_domains: list[str] = []
    exclude_domains: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        is_exclude = bool(match.group(1))
        raw_target = _SCHEME_PREFIX_RE.sub("", match.group(2))
        host_part, _, path_part = raw_target.partition("/")
        domain = host_part.rstrip(".").lower()
        if not _DOMAIN_RE.fullmatch(domain):
            return match.group(0)

        target_list = exclude_domains if is_exclude else include_domains
        if domain not in target_list:
            target_list.append(domain)

        cleaned_path = path_part.strip("/")
        return cleaned_path if (cleaned_path and not is_exclude) else ""

    cleaned_query = " ".join(_SITE_OPERATOR_RE.sub(_replace, query).split())
    if not cleaned_query:
        cleaned_query = query
    return cleaned_query, include_domains, exclude_domains


class _ExaResult(BaseModel):
    """One Exa result.

    A result without a url is skipped rather than failing the whole page.
    """

    model_config = ConfigDict(extra="ignore")

    url: str | None = None
    title: str | None = None
    text: str | None = None
    highlights: list[str] | None = None
    score: float | None = None
    publishedDate: str | None = None
    favicon: str | None = None


class _ExaPayload(BaseModel):
    """Exa ``/search`` response — only ``results`` is read."""

    model_config = ConfigDict(extra="ignore")

    results: list[_ExaResult] = Field(default_factory=list)


class ExaProvider(CredentialSearchProvider):
    """Exa neural search — primary free workhorse (20k req/mo)."""

    name = "exa"
    monthly_free_limit = 20_000

    @override
    async def search(self, query: str, count: int) -> SearchResponse:
        """Query Exa and map results to the shared search shape."""
        cleaned_query, include_domains, exclude_domains = _split_site_operators(query)
        request_body: dict[str, object] = {
            "query": cleaned_query,
            "type": "auto",
            "numResults": count,
            "contents": {
                "highlights": {
                    "maxCharacters": _MAX_HIGHLIGHT_CHARS,
                    "query": cleaned_query,
                }
            },
        }
        if include_domains:
            request_body["includeDomains"] = include_domains
        if exclude_domains:
            request_body["excludeDomains"] = exclude_domains

        api_key = await self._credential()
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            response = await client.post(
                _ENDPOINT,
                headers={_AUTH_HEADER: api_key},
                json=request_body,
            )
            response.raise_for_status()
            payload = _ExaPayload.model_validate(response.json())
        results = [
            SearchResultItem(
                url=item.url,
                title=item.title or "",
                content=(
                    " ... ".join(h.strip() for h in item.highlights if h and h.strip())
                    if item.highlights
                    else (item.text or "")
                ),
                score=item.score if item.score is not None else 0.5,
                published_date=item.publishedDate or "",
                favicon=item.favicon or "",
            )
            for item in payload.results
            if item.url
        ]
        return SearchResponse(results=results, provider=self.name)
