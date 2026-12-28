"""What site an address is on, its registrable domain, and the placeholder a task names a credential by.

One reading of each for every caller: the browser's saved logins, a secret's
site, the agent's captions, where a bot check is put to the user, and the
placeholder a secret is masked from.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

import tldextract

#: <secret>name</secret>, read as Browser-Use reads it (<secret>(.*?)</secret>) but never across
#: two placeholders, so a whole-text match is one placeholder or none.
PLACEHOLDER = re.compile(r"<secret>((?:(?!</secret>).)*)</secret>")

_WWW = "www."
# Bundled Public Suffix List snapshot, private section included (github.io is a suffix
# to browsers): never fetched at runtime, so the answer is fixed per release.
_PUBLIC_SUFFIXES = tldextract.TLDExtract(
    suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True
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


def registrable_domain(host: str, *, private_suffixes: bool = True) -> str | None:
    """Return the domain a host sits under one level below its public suffix (accounts.shopify.com -> shopify.com), or None for a bare suffix or an IP.

    Without private_suffixes a hosting platform's tenant reads as the platform (ada.github.io -> github.io).
    """
    parts = _PUBLIC_SUFFIXES(host, include_psl_private_domains=private_suffixes)
    return parts.top_domain_under_public_suffix or None


def on_site(host: str, site: str) -> bool:
    """Whether host is site itself or one of its subdomains, never a lookalike (notgithub.com)."""
    return host == site or host.endswith(f".{site}")
