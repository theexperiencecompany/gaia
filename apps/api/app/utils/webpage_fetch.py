"""Webpage fetching with automatic engine failover.

A URL is rendered to markdown by the first engine that succeeds:
    httpx (fast direct HTTP) -> Crawl4AI (headless Chromium for JS/SPAs) -> Firecrawl (managed fallback)
Static and SSR pages return in ~200-400ms via httpx; JS-only shells, bot blocks,
and failed HTTP fetches fail over automatically to headless rendering. The chain
result is cached, so repeated fetches of the same URL never re-hit any engine.

Full page content is returned untruncated; callers decide on any length limits.
"""

from abc import ABC, abstractmethod
import asyncio
from collections import OrderedDict
from collections.abc import Mapping, Sequence
import html as html_lib
import json
import re
import time
from typing import TypedDict, cast, override
from urllib.parse import parse_qsl, urljoin, urlparse

from bs4 import BeautifulSoup, Tag
from defusedxml import ElementTree as DefusedET
from firecrawl import FirecrawlApp
import html2text
import httpx

from app.constants.cache import WEBPAGE_FETCH_CACHE_TTL
from app.constants.files import PDF_MIME
from app.constants.providers import CredentialProviderName
from app.constants.search import (
    CRAWL4AI_PAGE_TIMEOUT_MS,
    CRAWL4AI_SINGLE_TOTAL_TIMEOUT_SECONDS,
)
from app.decorators.caching import Cacheable
from app.services.providers.provider_credentials_service import (
    ProviderConfig,
    resolve as resolve_firecrawl_config,
)
from app.services.run_timings import current_run_timings
from app.utils.configured import configured
from app.utils.crawl4ai_utils import CrawlBatchParams, batch_fetch_with_crawl4ai
from app.utils.exceptions import FetchError
from app.utils.local_document_parser import extract_pdf_pages
from app.utils.url_safety import assert_public_http_url, checked_transport, open_public_http_url
from shared.py.wide_events import log

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}
_WIKIMEDIA_DOMAINS = (
    "wikipedia.org",
    "wikimedia.org",
    "wiktionary.org",
    "wikidata.org",
    "wikisource.org",
    "wikiquote.org",
)
_WIKIMEDIA_HEADERS = {
    **_BROWSER_HEADERS,
    "User-Agent": "GAIA-Assistant/1.0 (+https://heygaia.io)",
}
_HTTPX_TIMEOUT = 15.0
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_MAX_PDF_RESPONSE_BYTES = 10 * 1024 * 1024
_PDF_MAGIC = b"%PDF-"
_FIRECRAWL_BLOCK_MARKERS = ("401", "403", "500", "blocked", "bot", "timeout")
_NON_CONTENT_TAGS = ["script", "style", "nav", "footer", "aside", "iframe", "noscript", "head"]
_JS_SHELL_MARKERS = (
    "enable javascript",
    "javascript is required",
    "javascript must be enabled",
    "you need to enable javascript",
    "just a moment...",
    "checking your browser",
    "verifying your browser",
    "verify you are human",
    "checking if the site connection is secure",
    "attention required! | cloudflare",
    "ddos-guard",
    "please enable cookies",
    "access denied",
    "cf-browser-verification",
    "please turn javascript on",
)
_JS_SHELL_MAX_CHARS = 400
_LOADING_STUB_TEXTS = frozenset({"loading", "loading...", "please wait", "please wait..."})
_SPA_ROOT_IDS = frozenset({"root", "__next", "app", "__nuxt"})
_SPA_ROOT_TAGS = frozenset({"app-root"})
_SPA_SHELL_MAX_CHARS = 250

_BOT_WALL_TRACKED_ENGINES = frozenset({"httpx", "crawl4ai"})
_BOT_WALL_MAX_RUNS = 256
_BOT_WALL_MAX_DOMAINS_PER_RUN = 128
_BOT_WALL_FALLBACK_TTL_SECONDS = 120.0
_BOT_WALL_ERROR_MARKERS = (
    "blocked shell",
    "js-only",
    "cloudflare",
    "anti-bot",
    "bot-wall",
    "bot wall",
    "verifying your browser",
    "checking your browser",
    "verify you are human",
    "just a moment",
    "attention required",
    "ddos-guard",
    "cf-browser-verification",
    "captcha",
    "access denied",
    "http 403",
    "403 forbidden",
    "status 403",
    "status code 403",
    "client error '403",
    "http 429",
    "429 too many requests",
    "client error '429",
)
_BOT_WALL_ESCALATION_SUFFIX = (
    'load browser_open via retrieve_tools(exact_tool_names=["browser_open"]) '
    "or try an open mirror/PDF/public API"
)


class _DomainBotWallMemory:
    """Bounded per-run record of domains that bot-walled individual fetch engines."""

    __slots__ = ("_entries", "_max_domains", "_ttl_seconds")

    def __init__(
        self,
        *,
        max_domains: int = _BOT_WALL_MAX_DOMAINS_PER_RUN,
        ttl_seconds: float | None = None,
    ) -> None:
        # host -> (blocked_engine_names, updated_monotonic)
        self._entries: OrderedDict[str, tuple[set[str], float]] = OrderedDict()
        self._max_domains = max_domains
        self._ttl_seconds = ttl_seconds

    def is_blocked(self, host: str, engine: str) -> bool:
        """Return True if host is currently remembered as bot-walled for engine."""
        if not host or engine not in _BOT_WALL_TRACKED_ENGINES:
            return False
        entry = self._entries.get(host)
        if entry is None:
            return False
        engines, updated_at = entry
        if self._ttl_seconds is not None and (time.monotonic() - updated_at) > self._ttl_seconds:
            self._entries.pop(host, None)
            return False
        self._entries.move_to_end(host)
        return engine in engines

    def mark_blocked(self, host: str, engine: str) -> None:
        """Record that host bot-walled engine for the remainder of this scope."""
        if not host or engine not in _BOT_WALL_TRACKED_ENGINES:
            return
        now = time.monotonic()
        entry = self._entries.get(host)
        if entry is None or (
            self._ttl_seconds is not None and (now - entry[1]) > self._ttl_seconds
        ):
            engines: set[str] = {engine}
        else:
            engines = entry[0]
            engines.add(engine)
        self._entries[host] = (engines, now)
        self._entries.move_to_end(host)
        while len(self._entries) > self._max_domains:
            self._entries.popitem(last=False)


# Automatic per-run isolation keyed by the active RunTimings object (shared across
# asyncio.gather tasks within one run, isolated across concurrent users/runs).
_run_bot_wall_memories: OrderedDict[tuple[int, float], _DomainBotWallMemory] = OrderedDict()
# Short-TTL bounded fallback for unscoped utility calls outside any active run scope.
_fallback_bot_wall_memory = _DomainBotWallMemory(
    max_domains=_BOT_WALL_MAX_DOMAINS_PER_RUN,
    ttl_seconds=_BOT_WALL_FALLBACK_TTL_SECONDS,
)


def _active_bot_wall_memory() -> _DomainBotWallMemory:
    """Return the bot-wall memory bound to the current run, or the bounded fallback."""
    timings = current_run_timings()
    if timings is not None:
        run_key = (id(timings), timings.started)
        memory = _run_bot_wall_memories.get(run_key)
        if memory is None:
            memory = _DomainBotWallMemory()
            _run_bot_wall_memories[run_key] = memory
            while len(_run_bot_wall_memories) > _BOT_WALL_MAX_RUNS:
                _run_bot_wall_memories.popitem(last=False)
        else:
            _run_bot_wall_memories.move_to_end(run_key)
        return memory
    return _fallback_bot_wall_memory


def _is_bot_wall_error(exc: Exception) -> bool:
    """Return True when a fetch failure indicates an anti-bot or JS-challenge wall."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status in {403, 429}:
            return True
        if status == 503:
            server = (exc.response.headers.get("server") or "").lower()
            if (
                "cf-mitigated" in exc.response.headers
                or "cloudflare" in server
                or "ddos-guard" in server
            ):
                return True
        return False

    if isinstance(exc, FetchError):
        if exc.status_code in {403, 429}:
            return True
        message = exc.message.lower()
    else:
        message = str(exc).lower()

    return any(marker in message for marker in _BOT_WALL_ERROR_MARKERS)


_YOUTUBE_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"})
_YOUTU_BE_HOSTS = frozenset({"youtu.be", "www.youtu.be"})
_YOUTUBE_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_WATCH_HEADERS = {
    **_BROWSER_HEADERS,
    "Accept-Language": "en-US,en;q=0.9",
    "Cookie": "CONSENT=YES+cb",
}
_YT_PLAYER_RESPONSE_RE = re.compile(r"ytInitialPlayerResponse\s*=\s*")
_YT_INNERTUBE_API_KEY_RE = re.compile(r'"INNERTUBE_API_KEY"\s*:\s*"([^"]+)"')
_YT_INNERTUBE_PLAYER_URL = "https://www.youtube.com/youtubei/v1/player"
_YT_ANDROID_CLIENT = {"clientName": "ANDROID", "clientVersion": "20.10.38"}
_TRANSCRIPT_PARAGRAPH_WINDOW_SECONDS = 30.0
_TRANSCRIPT_PARAGRAPH_MAX_CHARS = 400
_TRANSCRIPT_UNAVAILABLE_NOTE = "[Transcript unavailable on this video]"


class _YtCaptionTrack(TypedDict, total=False):
    baseUrl: object
    languageCode: object
    kind: object


class _YtCaptionsRenderer(TypedDict, total=False):
    captionTracks: object


class _YtCaptions(TypedDict, total=False):
    playerCaptionsTracklistRenderer: object


class _YtVideoDetails(TypedDict, total=False):
    title: object
    author: object
    lengthSeconds: object
    shortDescription: object


class _YtPlayerResponse(TypedDict, total=False):
    captions: object
    videoDetails: object


class _Json3Segment(TypedDict, total=False):
    utf8: object


class _Json3Event(TypedDict, total=False):
    segs: object
    tStartMs: object


class _Json3Payload(TypedDict, total=False):
    events: object


def _xml_attr(attrib: Mapping[str, str], name: str, default: str = "0") -> str:
    return attrib.get(name, default)


def _tag_attr(tag: Tag, name: str) -> object:
    return tag.get(name)


def _extract_youtube_video_id(url: str) -> str | None:
    """Return the 11-char YouTube video ID if url points to a YouTube video, else None."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path_parts = [part for part in parsed.path.split("/") if part]
    candidate = ""
    if host in _YOUTUBE_HOSTS:
        if path_parts == ["watch"]:
            candidate = next((val for key, val in parse_qsl(parsed.query) if key == "v"), "")
        elif len(path_parts) >= 2 and path_parts[0] in {"shorts", "embed", "live"}:
            candidate = path_parts[1]
    elif host in _YOUTU_BE_HOSTS and path_parts:
        candidate = path_parts[0]
    return candidate if _YOUTUBE_VIDEO_ID_RE.fullmatch(candidate) else None


def _extract_yt_initial_player_response(page_html: str) -> _YtPlayerResponse | None:
    """Extract the ytInitialPlayerResponse JSON object from YouTube watch HTML."""
    match = _YT_PLAYER_RESPONSE_RE.search(page_html)
    if not match:
        return None
    start = match.end()
    if start >= len(page_html) or page_html[start] != "{":
        return None
    try:
        parsed, _ = json.JSONDecoder().raw_decode(page_html, start)
    except json.JSONDecodeError:
        return None
    return cast("_YtPlayerResponse", parsed) if isinstance(parsed, dict) else None


def _pick_caption_track(tracks: Sequence[object]) -> _YtCaptionTrack | None:
    """Pick the best caption track: manual English, auto-generated English, then first available."""
    valid: list[_YtCaptionTrack] = []
    for raw_track in tracks:
        if not isinstance(raw_track, dict):
            continue
        track: _YtCaptionTrack = cast(_YtCaptionTrack, raw_track)
        base_url = track.get("baseUrl")
        if isinstance(base_url, str) and bool(base_url):
            valid.append(track)
    if not valid:
        return None
    for track in valid:
        lang = str(track.get("languageCode") or "").lower()
        if lang.startswith("en") and track.get("kind") != "asr":
            return track
    for track in valid:
        lang = str(track.get("languageCode") or "").lower()
        if lang.startswith("en"):
            return track
    return valid[0]


def _format_timestamp(seconds: float) -> str:
    """Format a non-negative offset in seconds as M:SS or H:MM:SS."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _format_duration(length_seconds: object) -> str:
    """Format videoDetails.lengthSeconds as M:SS, H:MM:SS, or unknown."""
    if isinstance(length_seconds, (int, float)) and not isinstance(length_seconds, bool):
        return _format_timestamp(float(length_seconds))
    if isinstance(length_seconds, str) and length_seconds.isdigit():
        return _format_timestamp(float(length_seconds))
    return "unknown"


def _format_transcript_cues(cues: list[tuple[float, str]]) -> str:
    """Group timestamped caption cues into readable timestamped paragraphs."""
    if not cues:
        return ""
    paragraphs: list[str] = []
    para_start = cues[0][0]
    para_parts: list[str] = []
    para_chars = 0

    for start, text in cues:
        if para_parts and (
            start - para_start >= _TRANSCRIPT_PARAGRAPH_WINDOW_SECONDS
            or para_chars + len(text) + 1 > _TRANSCRIPT_PARAGRAPH_MAX_CHARS
        ):
            paragraphs.append(f"[{_format_timestamp(para_start)}] {' '.join(para_parts)}")
            para_start = start
            para_parts = []
            para_chars = 0
        para_parts.append(text)
        para_chars += len(text) + 1

    if para_parts:
        paragraphs.append(f"[{_format_timestamp(para_start)}] {' '.join(para_parts)}")
    return "\n\n".join(paragraphs)


def _parse_json3_captions(raw: str) -> list[tuple[float, str]]:
    """Parse YouTube json3 caption JSON into (start_seconds, text) cues."""
    try:
        data: object = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []
    payload: _Json3Payload = cast(_Json3Payload, data)
    events = payload.get("events")
    if not isinstance(events, list):
        return []

    cues: list[tuple[float, str]] = []
    for raw_event in events:
        if not isinstance(raw_event, dict):
            continue
        event: _Json3Event = cast(_Json3Event, raw_event)
        segs = event.get("segs")
        if not isinstance(segs, list):
            continue
        parts: list[str] = []
        for raw_seg in segs:
            if isinstance(raw_seg, dict):
                seg: _Json3Segment = cast(_Json3Segment, raw_seg)
                utf8 = seg.get("utf8")
                if isinstance(utf8, str):
                    parts.append(utf8)
        piece = "".join(parts)
        cleaned = " ".join(html_lib.unescape(piece).split())
        if not cleaned:
            continue
        t_start_ms = event.get("tStartMs", 0)
        start_s = float(t_start_ms) / 1000.0 if isinstance(t_start_ms, (int, float)) else 0.0
        cues.append((start_s, cleaned))
    return cues


def _parse_xml_captions(raw: str) -> list[tuple[float, str]]:
    """Parse YouTube timedtext XML (both srv1 text and srv3 p elements) into cues."""
    try:
        root = DefusedET.fromstring(raw)
    except DefusedET.ParseError:
        return []

    cues: list[tuple[float, str]] = []
    # Format 1: <transcript><text start="1.23" dur="2.0">...</text></transcript>
    for elem in root.iter("text"):
        cleaned = " ".join(html_lib.unescape("".join(elem.itertext())).split())
        if not cleaned:
            continue
        try:
            start_s = float(_xml_attr(elem.attrib, "start", "0"))
        except ValueError:
            start_s = 0.0
        cues.append((start_s, cleaned))
    if cues:
        return cues

    # Format 3: <timedtext format="3"><body><p t="4220" d="1180"><s>...</s></p></body></timedtext>
    for elem in root.iter("p"):
        cleaned = " ".join(html_lib.unescape("".join(elem.itertext())).split())
        if not cleaned:
            continue
        try:
            start_s = float(_xml_attr(elem.attrib, "t", "0")) / 1000.0
        except ValueError:
            start_s = 0.0
        cues.append((start_s, cleaned))
    return cues


def _parse_caption_payload(payload: str) -> str:
    """Parse YouTube caption JSON3 or timedtext XML into formatted transcript markdown."""
    stripped = payload.strip()
    if not stripped:
        return ""
    cues = (
        _parse_json3_captions(stripped)
        if stripped.startswith("{")
        else _parse_xml_captions(stripped)
    )
    return _format_transcript_cues(cues)


def _caption_tracks_from_player_response(player_response: _YtPlayerResponse) -> Sequence[object]:
    """Read captions.playerCaptionsTracklistRenderer.captionTracks defensively."""
    raw_captions = player_response.get("captions")
    if not isinstance(raw_captions, dict):
        return ()
    captions: _YtCaptions = cast(_YtCaptions, raw_captions)
    raw_renderer = captions.get("playerCaptionsTracklistRenderer")
    if not isinstance(raw_renderer, dict):
        return ()
    renderer: _YtCaptionsRenderer = cast(_YtCaptionsRenderer, raw_renderer)
    tracks = renderer.get("captionTracks")
    return tracks if isinstance(tracks, list) else ()


async def _fetch_caption_track_text(client: httpx.AsyncClient, base_url: str) -> str:
    """Fetch and parse one YouTube caption track URL through the SSRF guard."""
    try:
        async with open_public_http_url(
            base_url, lambda hop: client.stream("GET", hop)
        ) as response:
            response.raise_for_status()
            body, _, encoding = await _read_response_bytes(response, url=base_url)
    except (httpx.HTTPError, FetchError, ValueError) as e:
        log.warning("youtube caption fetch failed", error=str(e), error_type=type(e).__name__)
        return ""
    return _parse_caption_payload(body.decode(encoding or "utf-8", errors="replace"))


async def _fetch_innertube_caption_tracks(
    client: httpx.AsyncClient,
    page_html: str,
    *,
    video_id: str,
) -> Sequence[object]:
    """Fallback to Innertube ANDROID player API when web timedtext returns an empty body."""
    key_match = _YT_INNERTUBE_API_KEY_RE.search(page_html)
    if not key_match:
        return ()
    innertube_url = f"{_YT_INNERTUBE_PLAYER_URL}?key={key_match.group(1)}"
    request_payload = {
        "context": {"client": _YT_ANDROID_CLIENT},
        "videoId": video_id,
    }
    try:
        async with open_public_http_url(
            innertube_url, lambda hop: client.stream("POST", hop, json=request_payload)
        ) as response:
            response.raise_for_status()
            body, _, encoding = await _read_response_bytes(response, url=innertube_url)
        data: object = json.loads(body.decode(encoding or "utf-8", errors="replace"))
    except (httpx.HTTPError, FetchError, ValueError, json.JSONDecodeError) as e:
        log.warning("youtube innertube fetch failed", error=str(e), error_type=type(e).__name__)
        return ()
    return (
        _caption_tracks_from_player_response(cast("_YtPlayerResponse", data))
        if isinstance(data, dict)
        else ()
    )


async def _extract_youtube_markdown(
    client: httpx.AsyncClient,
    page_html: str,
    *,
    video_id: str,
) -> str | None:
    """Extract YouTube video metadata and transcript from watch HTML, or None to fall through."""
    player_response: _YtPlayerResponse | None = _extract_yt_initial_player_response(page_html)
    if not player_response:
        return None
    raw_details = player_response.get("videoDetails")
    if not isinstance(raw_details, dict) or not raw_details:
        return None
    video_details: _YtVideoDetails = cast(_YtVideoDetails, raw_details)

    title = str(video_details.get("title") or "").strip() or f"YouTube Video ({video_id})"
    author = str(video_details.get("author") or "").strip() or "unknown"
    duration = _format_duration(video_details.get("lengthSeconds"))
    description = str(video_details.get("shortDescription") or "").strip()
    canonical_url = f"https://www.youtube.com/watch?v={video_id}"

    transcript = ""
    tracks = _caption_tracks_from_player_response(player_response)
    track: _YtCaptionTrack | None = _pick_caption_track(tracks)
    if track is not None:
        transcript = await _fetch_caption_track_text(client, str(track["baseUrl"]))
        if not transcript:
            # YouTube web timedtext URLs can return HTTP 200 with an empty body without a
            # Proof-of-Origin token; retry via the ANDROID Innertube player endpoint.
            innertube_tracks = await _fetch_innertube_caption_tracks(
                client, page_html, video_id=video_id
            )
            innertube_track: _YtCaptionTrack | None = _pick_caption_track(innertube_tracks)
            if innertube_track is not None:
                transcript = await _fetch_caption_track_text(
                    client, str(innertube_track["baseUrl"])
                )

    sections = [
        f"# {title}",
        f"Channel: {author} | Duration: {duration} | URL: {canonical_url}",
    ]
    if description:
        sections.append(f"\n## Description\n{description}")
    sections.append(f"\n## Transcript\n{transcript or _TRANSCRIPT_UNAVAILABLE_NOTE}")
    return "\n".join(sections)


def _looks_like_js_shell(soup: BeautifulSoup, markdown: str) -> bool:
    """Return True when raw HTTP returned a JS-required/bot-wall stub that needs browser rendering."""
    lowered = markdown.lower()
    if len(markdown) <= _JS_SHELL_MAX_CHARS and any(m in lowered for m in _JS_SHELL_MARKERS):
        return True
    if len(markdown) < _SPA_SHELL_MAX_CHARS and soup.find("script") is not None:
        if any(soup.find(id=root_id) is not None for root_id in _SPA_ROOT_IDS):
            return True
    return False


def _elapsed_ms(start: float) -> float:
    return round((time.monotonic() - start) * 1000, 1)


async def _ensure_url_allowed(url: str) -> None:
    """SSRF guard for the agent-controlled fetch URL (delegates to the shared policy).

    Raises FetchError if the URL isn't HTTP(S) or resolves to a non-public
    address (loopback, private, link-local incl. cloud metadata, or reserved).
    """
    try:
        await assert_public_http_url(url)
    except ValueError as e:
        raise FetchError(str(e), url=url) from e


class WebpageFetcher(ABC):
    """One webpage-fetching engine. fetch returns markdown or raises FetchError."""

    name: str

    @abstractmethod
    def is_configured(self) -> bool:
        """Whether this engine has what it needs to run."""

    @abstractmethod
    async def fetch(self, url: str) -> str:
        """Render url to markdown, raising FetchError on failure."""


class Crawl4aiFetcher(WebpageFetcher):
    """Headless-Chromium fetcher (primary; free, renders JS)."""

    name = "crawl4ai"

    @override
    def is_configured(self) -> bool:
        """Return True unconditionally — no external credentials required."""
        return True

    @override
    async def fetch(self, url: str) -> str:
        """Render the page with crawl4ai and return its markdown."""
        contents, errors = await batch_fetch_with_crawl4ai(
            [url],
            CrawlBatchParams(
                page_timeout_ms=CRAWL4AI_PAGE_TIMEOUT_MS,
                total_timeout_seconds=CRAWL4AI_SINGLE_TOTAL_TIMEOUT_SECONDS,
                semaphore_count=1,
                context_name="webpage_fetch",
                thorough=True,
            ),
        )
        content = contents.get(url, "")
        stripped = content.strip()
        if stripped:
            lowered = stripped.lower()
            if (
                len(stripped) <= _JS_SHELL_MAX_CHARS
                and any(m in lowered for m in _JS_SHELL_MARKERS)
            ) or lowered in _LOADING_STUB_TEXTS:
                raise FetchError("crawl4ai returned a JS-only or blocked shell", url=url)
            return content
        raise FetchError(errors.get(url, "crawl4ai returned no content"), url=url)


class FirecrawlFetcher(WebpageFetcher):
    """Managed scraper fallback (free credits; good against bot-walls)."""

    name = "firecrawl"

    def __init__(self, api_key: str | None) -> None:
        # Resolved per fetch chain by default_fetchers: credential store →
        # env (resolve applies the env fallback itself).
        self._api_key = api_key
        self._client: FirecrawlApp | None = None

    @override
    def is_configured(self) -> bool:
        """Report whether a Firecrawl API key is configured.

        The resolved key, not the env var: a key saved in the credential store
        reaches this fetcher through default_fetchers and would otherwise be
        reported unconfigured.
        """
        return bool(self._api_key)

    def _get_client(self) -> FirecrawlApp:
        if self._client is None:
            self._client = FirecrawlApp(api_key=configured(self._api_key, "FIRECRAWL_API_KEY"))
        return self._client

    @override
    async def fetch(self, url: str) -> str:
        """Scrape the page via Firecrawl, retrying once through the stealth proxy."""
        client = self._get_client()
        try:
            document = await asyncio.to_thread(client.scrape, url, formats=["markdown"])
        except Exception as e:
            # Retry once through the stealth proxy when the failure looks like a block.
            if not any(marker in str(e).lower() for marker in _FIRECRAWL_BLOCK_MARKERS):
                raise FetchError(f"firecrawl error: {e}", url=url) from e
            document = await asyncio.to_thread(
                client.scrape, url, formats=["markdown"], proxy="stealth"
            )
        markdown = cast("str | None", getattr(document, "markdown", None))
        if markdown:
            return markdown
        raise FetchError("firecrawl returned no markdown", url=url)


async def _extract_pdf_markdown(data: bytes, url: str) -> str:
    """Extract clean page text from raw PDF bytes off the event loop."""
    try:
        pages = await asyncio.to_thread(extract_pdf_pages, data)
    except Exception as e:
        raise FetchError(f"failed to extract PDF text: {e}", url=url) from e
    markdown = "\n\n".join(page.strip() for page in pages if page.strip()).strip()
    if not markdown:
        raise FetchError("PDF contained no extractable text", url=url)
    return markdown


def _raise_for_binary_content_type(content_type: str, *, url: str) -> None:
    """Reject binary media responses with an actionable hint for images."""
    if content_type.startswith("image/"):
        raise FetchError(
            f"binary image content-type '{content_type}' cannot be decoded as text; "
            "download it to ./scratch/ via bash and inspect with read() to view the pixels directly",
            url=url,
        )
    if content_type.startswith(("audio/", "video/")):
        raise FetchError(
            f"binary content-type '{content_type}' cannot be decoded as text",
            url=url,
        )


def _sanitize_images(soup: BeautifulSoup, base_url: str) -> None:
    """Strip inline data-URI images and normalize surviving image URLs to HTTP(S)."""
    for img in soup.find_all("img"):
        raw_src = _tag_attr(img, "src")
        src = raw_src.strip() if isinstance(raw_src, str) else ""
        if not src or src.lower().startswith("data:"):
            img.decompose()
            continue
        resolved = urljoin(base_url, src)
        if not resolved.startswith(("http://", "https://")):
            img.decompose()
            continue
        img["src"] = resolved
        raw_alt = _tag_attr(img, "alt")
        if isinstance(raw_alt, str):
            img["alt"] = " ".join(raw_alt.split())


async def _read_response_bytes(response: httpx.Response, *, url: str) -> tuple[bytes, bool, str]:
    """Stream response bytes while detecting PDF magic and enforcing content/size limits."""
    content_type = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
    _raise_for_binary_content_type(content_type, url=url)
    is_pdf = content_type == PDF_MIME
    chunks: list[bytes] = []
    prefix = bytearray()
    total = 0
    async for chunk in response.aiter_bytes():
        if not is_pdf and len(prefix) < len(_PDF_MAGIC):
            prefix.extend(chunk[: len(_PDF_MAGIC) - len(prefix)])
            if len(prefix) >= len(_PDF_MAGIC):
                is_pdf = bytes(prefix).startswith(_PDF_MAGIC)
                if not is_pdf and content_type == "application/octet-stream":
                    raise FetchError(
                        f"binary content-type '{content_type}' cannot be decoded as text",
                        url=url,
                    )
        total += len(chunk)
        max_bytes = _MAX_PDF_RESPONSE_BYTES if is_pdf else _MAX_RESPONSE_BYTES
        if total > max_bytes:
            raise FetchError("response exceeded size limit", url=url)
        chunks.append(chunk)
    body = b"".join(chunks)
    is_pdf = is_pdf or body.startswith(_PDF_MAGIC)
    if not is_pdf and content_type == "application/octet-stream":
        raise FetchError(
            f"binary content-type '{content_type}' cannot be decoded as text",
            url=url,
        )
    return body, bool(is_pdf), cast(str, response.encoding)


def _headers_for_url(url: str, *, is_youtube: bool) -> dict[str, str]:
    """Choose compliant request headers for url (Wikimedia requires an identifying User-Agent)."""
    if is_youtube:
        return _YOUTUBE_WATCH_HEADERS
    host = (urlparse(url).hostname or "").lower()
    if any(host == domain or host.endswith(f".{domain}") for domain in _WIKIMEDIA_DOMAINS):
        return _WIKIMEDIA_HEADERS
    return _BROWSER_HEADERS


class HttpxFetcher(WebpageFetcher):
    """Keyless last-resort fetcher (httpx + BeautifulSoup + html2text + PDF extraction)."""

    name = "httpx"

    @override
    def is_configured(self) -> bool:
        """Return True unconditionally — pure-Python, no external service."""
        return True

    @override
    async def fetch(self, url: str) -> str:
        """Fetch the page over HTTP and convert its main content, YouTube video, or PDF to markdown."""
        video_id = _extract_youtube_video_id(url)
        fetch_url = f"https://www.youtube.com/watch?v={video_id}" if video_id else url
        headers = _headers_for_url(fetch_url, is_youtube=video_id is not None)

        async with httpx.AsyncClient(
            transport=checked_transport(),
            timeout=_HTTPX_TIMEOUT,
            follow_redirects=False,
            headers=headers,
        ) as client:
            try:
                async with open_public_http_url(
                    fetch_url, lambda hop: client.stream("GET", hop)
                ) as response:
                    response.raise_for_status()
                    body, is_pdf, encoding = await _read_response_bytes(response, url=url)
                    final_url = str(response.url) or url
            except ValueError as e:
                raise FetchError(str(e), url=url) from e

            if is_pdf:
                return await _extract_pdf_markdown(body, url)

            html = body.decode(encoding, errors="replace")

            if video_id is not None:
                youtube_markdown = await _extract_youtube_markdown(client, html, video_id=video_id)
                if youtube_markdown is not None:
                    return youtube_markdown

        soup = BeautifulSoup(html, "lxml")
        has_spa_script = soup.find("script") is not None
        has_spa_root = any(soup.find(id=root_id) is not None for root_id in _SPA_ROOT_IDS) or any(
            soup.find(tag_name) is not None for tag_name in _SPA_ROOT_TAGS
        )
        for tag in soup(_NON_CONTENT_TAGS):
            tag.decompose()
        _sanitize_images(soup, final_url)
        node = (
            soup.find("main")
            or soup.find("article")
            or soup.find(id="content")
            or soup.find(id="main-content")
            or soup.find(class_="content")
            or soup.body
        )

        converter = html2text.HTML2Text()
        converter.ignore_links = False
        converter.ignore_images = False
        converter.body_width = 0
        markdown = converter.handle(str(node) if node else str(soup)).strip()
        if not markdown:
            raise FetchError("httpx returned empty content", url=url)
        if _looks_like_js_shell(soup, markdown) or (
            has_spa_script and has_spa_root and len(markdown) < _SPA_SHELL_MAX_CHARS
        ):
            raise FetchError("httpx returned a JS-only or blocked shell", url=url)
        return markdown


async def default_fetchers() -> list[WebpageFetcher]:
    """Return the fetch waterfall: fast HTTP first, then headless browser and managed scraper.

    The Firecrawl key resolves per chain through the credential store (with
    the service's env fallback), so a key configured in Settings works without
    a restart and wins over the environment.
    """
    config: ProviderConfig | None = await resolve_firecrawl_config(CredentialProviderName.FIRECRAWL)
    firecrawl_api_key = config.api_key if config else None
    return [HttpxFetcher(), Crawl4aiFetcher(), FirecrawlFetcher(firecrawl_api_key)]


async def _fetch_first_success(url: str, fetchers: list[WebpageFetcher] | None = None) -> str:
    """Try each configured engine in order, returning the first success.

    Remembers domains that bot-walled httpx or crawl4ai within the active run
    so subsequent URLs on the same domain skip wasted round-trips and escalate
    immediately. Records every engine attempt (outcome, latency, content
    length) in a single webpage_fetch wide-event field, keyed by host.
    """
    fetchers = fetchers if fetchers is not None else await default_fetchers()
    host = (urlparse(url).hostname or "").lower()
    bot_wall_memory = _active_bot_wall_memory()
    attempts: list[dict[str, object]] = []
    errors: list[str] = []
    skipped_bot_wall_engines: list[str] = []

    for fetcher in fetchers:
        if not fetcher.is_configured():
            attempts.append({"engine": fetcher.name, "outcome": "unconfigured"})
            continue
        if host and bot_wall_memory.is_blocked(host, fetcher.name):
            attempts.append({"engine": fetcher.name, "outcome": "skipped_bot_wall"})
            skipped_bot_wall_engines.append(fetcher.name)
            continue
        start = time.monotonic()
        try:
            content = await fetcher.fetch(url)
        except Exception as e:
            attempts.append(
                {
                    "engine": fetcher.name,
                    "outcome": "error",
                    "error_type": type(e).__name__,
                    "latency_ms": _elapsed_ms(start),
                }
            )
            if host and _is_bot_wall_error(e):
                bot_wall_memory.mark_blocked(host, fetcher.name)
            errors.append(f"{fetcher.name}: {e}")
            log.warning(
                "fetch failed", name=fetcher.name, error=str(e), error_type=type(e).__name__
            )
            continue
        attempts.append(
            {
                "engine": fetcher.name,
                "outcome": "hit",
                "content_length": len(content),
                "latency_ms": _elapsed_ms(start),
            }
        )
        log.set(webpage_fetch={"host": host, "engine_used": fetcher.name, "attempts": attempts})
        return content

    log.set(webpage_fetch={"host": host, "engine_used": None, "attempts": attempts})
    if skipped_bot_wall_engines and not errors:
        skipped = ", ".join(skipped_bot_wall_engines)
        raise FetchError(
            f"domain '{host}' is blocked by anti-bot protection ({skipped} skipped); "
            f"{_BOT_WALL_ESCALATION_SUFFIX}",
            url=url,
        )
    raise FetchError("; ".join(errors) or "all fetchers failed", url=url)


@Cacheable(key_pattern="webpage:{url}", ttl=WEBPAGE_FETCH_CACHE_TTL, namespace="web")
async def fetch_webpage(url: str) -> str:
    """Fetch one URL to markdown, failing over across engines (cached)."""
    await _ensure_url_allowed(url)
    return await _fetch_first_success(url)


async def fetch_with_httpx(url: str) -> str:
    """Fetch a URL using only the httpx engine (deep-research fallback path)."""
    await _ensure_url_allowed(url)
    return await HttpxFetcher().fetch(url)
