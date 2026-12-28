"""Catalog lookups: a guessed name, a provider's connectors, and the surface a request names."""

from types import SimpleNamespace

import pytest
from tests.connector_factories import make_connector_spec
from tests.helpers import present

from app.config.oauth_config import get_integration_by_id
from app.services.integrations import catalog_lookup
from app.services.integrations.catalog_lookup import (
    catalog_connectors_for_provider,
    catalog_connectors_named,
    is_shipped,
    preferred_surface,
    request_words,
    resolve_catalog_connector,
    sibling_surfaces,
    surface_rank,
)


def _surface(integration_id: str, name: str, *, available: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        id=integration_id,
        name=name,
        provider_key="acme",
        available=available,
        connector_config=None,
    )


@pytest.fixture
def siblings(monkeypatch: pytest.MonkeyPatch) -> list[SimpleNamespace]:
    """Serve the provider's surfaces, the first being what the agent asked for."""
    surfaces: list[SimpleNamespace] = []
    monkeypatch.setattr(
        catalog_lookup,
        "get_integration_by_id",
        lambda integration_id: next((s for s in surfaces if s.id == integration_id), None),
    )
    monkeypatch.setattr(catalog_lookup, "integrations_for_provider", lambda _: surfaces)
    return surfaces


def test_request_words_are_the_lowercase_alphanumeric_words() -> None:
    assert request_words("Connect the GitHub-CLI v2!") == {"connect", "the", "github", "cli", "v2"}
    assert request_words(None) == set()


@pytest.mark.parametrize(
    ("integration_id", "name", "request_text", "named"),
    [
        ("acme-cli", "Zed", "acme cli", 2),
        ("zed", "Acme Command Line", "acme command line", 3),
        ("acme-cli", "Acme", "use the acme cli please", 2),
        ("acme-cli", "Zed", "something unrelated", 0),
    ],
)
def test_a_surface_counts_as_named_when_the_request_holds_every_word_of_its_id_or_name(
    integration_id: str, name: str, request_text: str, named: int
) -> None:
    rank = surface_rank(integration_id, name, request_words(request_text))

    assert rank[0] == -named


def test_the_surface_named_by_more_words_ranks_first() -> None:
    words = request_words("the github cli")

    assert surface_rank("github-cli", "GitHub CLI", words) < surface_rank("github", "GitHub", words)


def test_with_nothing_named_a_cli_that_signs_in_outranks_a_key_only_surface() -> None:
    words = request_words("something unrelated")

    assert surface_rank("doppler-cli", "Doppler CLI", words) < surface_rank(
        "aws-cli", "AWS CLI", words
    )


@pytest.mark.parametrize(
    ("asked_for", "request_text", "better"),
    [
        ("github", "Connect the GitHub CLI", "github-cli"),
        ("github", "Connect GitHub", None),
        ("github-cli", "Connect GitHub", "github"),
        ("github", None, None),
    ],
)
def test_the_preferred_surface_is_the_sibling_the_request_means(
    asked_for: str, request_text: str | None, better: str | None
) -> None:
    surface = preferred_surface(asked_for, request_text)

    assert (surface.id if surface else None) == better


def test_an_unknown_integration_has_no_preferred_surface() -> None:
    assert preferred_surface("no-such-integration", "Connect GitHub CLI") is None


@pytest.mark.parametrize(
    ("asked", "sibling", "request_text", "preferred"),
    [
        (("acme", "Acme"), ("octo-9", "Octocat Tool"), "the octocat tool", "octo-9"),
        (("acme", "Acme"), ("octocat-tool", "Zed"), "the octocat tool", "octocat-tool"),
        (("acme", "Octocat Tool"), ("octocat", "Zed"), "the octocat tool", None),
        (("octocat-tool", "Zed"), ("octocat", "Zed"), "the octocat tool", None),
    ],
)
def test_id_and_name_each_name_a_surface_on_their_own(
    siblings: list[SimpleNamespace],
    asked: tuple[str, str],
    sibling: tuple[str, str],
    request_text: str,
    preferred: str | None,
) -> None:
    siblings.extend([_surface(*asked), _surface(*sibling)])

    surface = preferred_surface(asked[0], request_text)

    assert (surface.id if surface else None) == preferred


def test_a_surface_that_is_not_available_is_never_preferred(
    siblings: list[SimpleNamespace],
) -> None:
    siblings.extend([_surface("acme", "Acme"), _surface("acme-cli", "Acme CLI", available=False)])

    assert preferred_surface("acme", "the acme cli") is None


@pytest.mark.parametrize(
    ("word", "ids"),
    [
        ("AWS", ["aws-cli"]),
        ("amazonaws", ["aws-cli"]),
        ("doppler", ["doppler-cli"]),
        ("flyio", ["flyctl"]),
        ("Fly.io", ["flyctl"]),
        ("com", []),
    ],
)
def test_a_guessed_name_finds_the_catalog_connectors_by_id_or_provider(
    word: str, ids: list[str]
) -> None:
    assert [i.id for i in catalog_connectors_named(word)] == ids


@pytest.mark.parametrize(
    ("word", "resolved"),
    [
        ("openai", "openai-api"),
        ("amazonaws", "aws-cli"),
        ("doppler", "doppler-cli"),
        ("nothing", None),
    ],
)
def test_a_providers_bare_name_means_its_one_connector(word: str, resolved: str | None) -> None:
    found = resolve_catalog_connector(word)
    assert (found.id if found else None) == resolved


def test_a_providers_catalog_connectors_leave_out_its_other_surfaces() -> None:
    github = get_integration_by_id("github")
    assert github is not None

    assert [i.id for i in catalog_connectors_for_provider(github.provider_key)] == ["github-cli"]


def test_a_provider_with_no_catalog_connector_has_none() -> None:
    assert catalog_connectors_for_provider("no-such-provider.test") == []


def test_the_sibling_surfaces_of_an_integration_are_its_providers_others() -> None:
    assert [i.id for i in sibling_surfaces("github-cli")] == ["github"]
    assert [i.id for i in sibling_surfaces("github")] == ["github-cli"]


def test_an_unknown_integration_has_no_sibling_surfaces() -> None:
    assert sibling_surfaces("no-such-integration") == []


def test_only_a_spec_gaia_wrote_counts_as_shipped() -> None:
    shipped = present(present(get_integration_by_id("github-cli")).connector_config)

    assert is_shipped(shipped)
    assert not is_shipped(make_connector_spec("rest", provider_domain="acme.dev"))
