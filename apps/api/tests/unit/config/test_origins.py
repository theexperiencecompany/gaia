"""Which Origin headers count as one of this deployment's own pages."""

import pytest

from app.config.origins import is_allowed_origin
from app.config.settings import settings


@pytest.fixture
def selfhost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ENV", "selfhost")
    monkeypatch.setattr(settings, "AUTH_MODE", "local")
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://gaia.example.com/")


@pytest.mark.usefixtures("selfhost")
@pytest.mark.parametrize(
    ("origin", "allowed"),
    [
        ("https://gaia.example.com", True),
        ("https://gaia.example.com.evil.example", False),
        ("http://localhost:4242", False),
        ("null", False),
        (None, False),
    ],
)
def test_an_instance_allows_only_its_own_pages(origin: str | None, allowed: bool) -> None:
    assert is_allowed_origin(origin) is allowed


@pytest.mark.parametrize(
    ("origin", "allowed"),
    [("http://localhost:4242", True), ("http://localhost:4242.evil.example", False)],
)
def test_local_development_allows_any_localhost_port(origin: str, allowed: bool) -> None:
    assert is_allowed_origin(origin) is allowed
