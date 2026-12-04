"""One reading of what site an address is on, and of a secret's placeholder."""

import pytest

from app.utils.sites import (
    PLACEHOLDER,
    UserSites,
    host_of,
    on_site,
    registrable_domain,
    site_of,
    task_hosts,
    written_hosts,
    written_urls,
)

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
    ("page", "named"),
    [
        # Written in the task, bare or with a scheme, in any case; "www." names the whole site.
        ("https://booking.com/hotels", True),
        ("https://secure.booking.com/pay", True),
        ("https://news.ycombinator.com/item?id=1", True),
        # The page the run starts on, and the site a secret was given for.
        ("https://shop.test/cart", True),
        ("https://bank.test/login", True),
        # Anything else, and a host that only ends in the same letters.
        ("https://ads.test/x", False),
        ("https://notbooking.com/", False),
        # An email's domain is someone's address, not a site to open.
        ("https://mail.test/", False),
        ("about:blank", False),
        (None, False),
    ],
)
def test_a_page_is_on_a_named_site_only_when_the_task_named_it(
    page: str | None, named: bool
) -> None:
    sites = UserSites(
        "Compare prices on WWW.Booking.com and https://news.ycombinator.com/ then mail ada@mail.test",
        "https://www.shop.test/",
        ["bank.test"],
    )

    assert sites.named(page) is named


def test_a_task_that_names_no_site_names_none() -> None:
    assert UserSites("find a cheap flight", None, ()).named("https://flights.test/") is False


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


def test_task_hosts_adds_the_hosts_of_written_urls_once_each() -> None:
    task = (
        "Compare http://10.1.2.3/report with https://localhost:8443/x, "
        "http://[fd00::5]/s and github.com/a then https://GitHub.com/b"
    )
    assert task_hosts(task) == ["github.com", "10.1.2.3", "localhost", "fd00::5"]


def test_task_hosts_reads_bare_ipv6_addresses_but_not_times_or_versions() -> None:
    task = (
        "Open fd00::5/admin and [FE80::1]:8080 at 10:30 or 10:30:45, "
        "not v1::2 or deadbeef::cafe::1, then 2001:db8::1."
    )
    assert task_hosts(task) == ["fd00::5", "fe80::1", "2001:db8::1"]


def test_an_address_that_begins_a_longer_host_name_is_not_read_on_its_own() -> None:
    assert task_hosts("Open 10.0.0.5.example.com, then 10.0.0.6.") == [
        "10.0.0.5.example.com",
        "10.0.0.6",
    ]


def test_a_url_written_in_prose_loses_its_closing_punctuation_but_keeps_its_own() -> None:
    text = (
        "Open (http://10.1.2.3), then https://en.wikipedia.org/wiki/Foo_(bar). "
        "And [http://[fd00::5]]!"
    )
    assert written_urls(text) == [
        "http://10.1.2.3",
        "https://en.wikipedia.org/wiki/Foo_(bar)",
        "http://[fd00::5]",
    ]


def test_task_hosts_reads_bare_addresses_but_not_versions_inside_words() -> None:
    task = "Open 10.0.0.5/admin and localhost:3000, not v1.2.3.4 or mail@10.0.0.9"
    assert task_hosts(task) == ["10.0.0.5", "localhost"]


def test_written_hosts_reads_every_host_lowercased_in_order() -> None:
    task = "Open https://Docs.Lab.HeyGaia.io/runbooks, then GitHub.com, never ada@mail.test"
    assert written_hosts(task) == ["docs.lab.heygaia.io", "github.com"]
