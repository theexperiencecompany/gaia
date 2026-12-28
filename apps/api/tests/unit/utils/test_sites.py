"""One reading of what site an address is on, and of a secret's placeholder."""

import pytest

from app.utils.sites import PLACEHOLDER, host_of, on_site, registrable_domain, site_of

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("address", "host"),
    [
        ("https://sub.Example.com/path", "sub.example.com"),
        ("example.com", "example.com"),
        ("github.com/login", "github.com"),
        ("localhost:3000/x", "localhost"),
        # A URL whose scheme carries no host names no site.
        ("about:blank", None),
        ("mailto:ada@mail.test", None),
        ("", None),
        (None, None),
        ("https://", None),
        ("https://[::1", None),  # unparseable (unbalanced IPv6 bracket)
    ],
)
def test_host_of(address: str | None, host: str | None) -> None:
    assert host_of(address) == host


def test_a_written_www_names_the_whole_site() -> None:
    assert (site_of("https://WWW.Example.com/x"), site_of("www.example.com")) == (
        "example.com",
        "example.com",
    )
    assert site_of("https://") is None


def test_a_site_covers_itself_and_its_subdomains_never_a_lookalike() -> None:
    assert on_site("github.com", "github.com")
    assert on_site("gist.github.com", "github.com")
    assert not on_site("notgithub.com", "github.com")
    assert not on_site("github.com.evil.test", "github.com")


def test_a_placeholder_is_read_as_browser_use_reads_it_and_never_spans_two() -> None:
    # Browser-Use fills any name between the tags, spaces included.
    assert PLACEHOLDER.findall('{"text": "<secret>my pass</secret> <secret>pin</secret>"}') == [
        "my pass",
        "pin",
    ]
    assert PLACEHOLDER.fullmatch("<secret>a</secret> and <secret>b</secret>") is None


@pytest.mark.parametrize(
    ("host", "domain"),
    [
        ("accounts.shopify.com", "shopify.com"),
        ("admin.shopify.com", "shopify.com"),
        ("shop.example.co.uk", "example.co.uk"),
        # github.io is a public suffix: each user's pages are their own domain.
        ("ada.github.io", "ada.github.io"),
        ("co.uk", None),
        ("127.0.0.1", None),
        ("localhost", None),
    ],
)
def test_registrable_domain_is_one_label_under_the_public_suffix(
    host: str, domain: str | None
) -> None:
    assert registrable_domain(host) == domain


def test_a_hosting_platforms_own_domain_is_read_past_its_tenants() -> None:
    assert registrable_domain("ada.github.io", private_suffixes=False) == "github.io"
    assert registrable_domain("shop.example.co.uk", private_suffixes=False) == "example.co.uk"
