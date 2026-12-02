"""The vault request schemas: what a site is, and what the user is told when it is not one."""

from pydantic import TypeAdapter, ValidationError
import pytest

from app.schemas.vault import Site

_SITE = TypeAdapter(Site)


def test_a_site_is_kept_as_its_bare_lowercase_host() -> None:
    assert _SITE.validate_python("  https://WWW.GitHub.com/login ") == "github.com"


def test_a_site_naming_no_host_is_refused_with_what_was_written() -> None:
    with pytest.raises(ValidationError) as refused:
        _SITE.validate_python("  mailto:  ")

    assert refused.value.errors()[0]["msg"] == "Value error, '  mailto:  ' names no site"
