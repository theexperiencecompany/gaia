"""What site an address is on, which sites a task named, and the placeholder a task names a credential by.

One reading of each for every caller: the browser's saved logins, a secret's
site, the agent's captions, where a bot check is put to the user, and the two
typists (Jev and Browser-Use) that must agree on which placeholder they fill.
"""

from __future__ import annotations

from collections.abc import Iterable
import ipaddress
import re
from urllib.parse import urlsplit

import tldextract

#: <secret>name</secret>, read as Browser-Use reads it (<secret>(.*?)</secret>) but never across
#: two placeholders, so a whole-text match is one placeholder or none.
PLACEHOLDER = re.compile(r"<secret>((?:(?!</secret>).)*)</secret>")

#: A host as a task writes it, with or without a scheme: labels joined by dots, ending in a TLD.
_WRITTEN_HOST = re.compile(
    r"(?<![\w.@-])((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63})(?![\w-])", re.I
)
_WWW = "www."
# Bundled Public Suffix List snapshot, private section included (github.io is a suffix
# to browsers): never fetched at runtime, so the answer is fixed per release.
_PUBLIC_SUFFIXES = tldextract.TLDExtract(
    suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True
)
#: A web address written out with its scheme, up to whitespace or a quoting character.
_WRITTEN_URL = re.compile(r"https?://[^\s<>\"'`]+", re.I)
#: An IPv4 address or localhost written on its own: not inside a word, a version, an email or a longer host.
_WRITTEN_ADDRESS = re.compile(
    r"(?<![\w.@/-])((?:\d{1,3}\.){3}\d{1,3}|localhost)(?![\w-]|\.[\w-])", re.I
)
#: Something written like an IPv6 address, maybe bracketed: two colons or more, hex between.
#: Only one that parses as IPv6 is an address, so a time (10:30:45) never is.
_WRITTEN_IPV6 = re.compile(
    r"(?<![\w:.@/\[-])\[?([0-9a-f]*:[0-9a-f:]*:[0-9a-f]*)(?:\]|(?![\w:]))", re.I
)
#: A URL's scheme (https:, about:, mailto:); what follows a site's colon is its port, digits.
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:(?!\d)", re.I)


def host_of(address: str | None) -> str | None:
    """Return the lowercased host of a URL or a bare site ("github.com/login"), or None when it names none."""
    if not address:
        return None
    try:
        host = urlsplit(address if _SCHEME.match(address) else f"https://{address}").hostname
    except ValueError:
        return None
    return host or None


def site_of(address: str | None) -> str | None:
    """Return the site an address is on: its host, a written "www." naming the whole site."""
    host = host_of(address)
    return host.removeprefix(_WWW) if host is not None else None


def registrable_domain(host: str) -> str | None:
    """Return the domain a host sits under one level below its public suffix (accounts.shopify.com -> shopify.com), or None for a bare suffix or an IP."""
    return _PUBLIC_SUFFIXES(host).top_domain_under_public_suffix or None


def written_hosts(text: str) -> list[str]:
    """Return every host a text writes, with or without a scheme, lowercased, in order."""
    return [match.group(1).lower() for match in _WRITTEN_HOST.finditer(text)]


#: Punctuation prose puts right after a URL, never the URL's own last character.
_TRAILING_PROSE = ".,;:!?'\""
#: Closers a URL keeps only when it opened them itself (Foo_(bar), [fd00::5]).
_CLOSERS = {")": "(", "]": "["}


def _url_as_written(url: str) -> str:
    """Drop what prose put after a URL: trailing punctuation, and a closer the URL never opened.

    Never empties it: every match starts with a scheme's "://", which none of these end.
    """
    while url[-1] in _TRAILING_PROSE or _unopened_closer(url):
        url = url[:-1]
    return url


def _unopened_closer(url: str) -> bool:
    last = url[-1]
    return last in _CLOSERS and url.count(last) > url.count(_CLOSERS[last])


def written_urls(text: str) -> list[str]:
    """Return every http(s) URL a text writes out with its scheme, in order, without the prose around it."""
    return [_url_as_written(match.group(0)) for match in _WRITTEN_URL.finditer(text)]


def bare_hosts(text: str) -> list[str]:
    """Return the hosts a text names outside its written URLs, once each: names, IP addresses and localhost."""
    pieces = _WRITTEN_URL.split(text)
    names = (host for piece in pieces for host in written_hosts(piece))
    addresses = (
        match.group(1).lower() for piece in pieces for match in _WRITTEN_ADDRESS.finditer(piece)
    )
    ipv6 = (
        match.group(1).lower()
        for piece in pieces
        for match in _WRITTEN_IPV6.finditer(piece)
        if _is_ipv6(match.group(1))
    )
    return list(dict.fromkeys([*names, *addresses, *ipv6]))


def _is_ipv6(written: str) -> bool:
    try:
        ipaddress.IPv6Address(written)
    except ValueError:
        return False
    return True


def task_hosts(text: str) -> list[str]:
    """Return every host a text names, once each: its bare hosts, then the hosts of its written URLs."""
    from_urls = (host_of(url) for url in written_urls(text))
    return list(dict.fromkeys([*bare_hosts(text), *(h for h in from_urls if h)]))


def on_site(host: str, site: str) -> bool:
    """Whether host is site itself or one of its subdomains, never a lookalike (notgithub.com)."""
    return host == site or host.endswith(f".{site}")


class UserSites:
    """The sites a task named: written in its text, the page it starts on, or a secret's site."""

    def __init__(self, task: str, start_url: str | None, secret_sites: Iterable[str]) -> None:
        self._sites = frozenset(
            site for site in map(site_of, [*written_hosts(task), start_url, *secret_sites]) if site
        )

    def named(self, url: str | None) -> bool:
        """Whether the page at url is on a site the user named."""
        site = site_of(url)
        return site is not None and any(on_site(site, named) for named in self._sites)
