"""The shared PostHog client is built from the configured project."""

from unittest.mock import MagicMock

import pytest

from app.config import posthog


def test_the_client_uses_the_configured_project_and_reports_exceptions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = MagicMock()
    monkeypatch.setattr(posthog, "Posthog", client)
    monkeypatch.setattr(posthog.settings, "POSTHOG_PROJECT_TOKEN", "phc_test")
    monkeypatch.setattr(posthog.settings, "POSTHOG_HOST", "https://eu.posthog.example")

    assert posthog.init_posthog().loader_func() is client.return_value

    client.assert_called_once_with(
        "phc_test", host="https://eu.posthog.example", enable_exception_autocapture=True
    )


def test_building_the_client_without_a_project_token_names_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(posthog, "Posthog", MagicMock())
    monkeypatch.setattr(posthog.settings, "POSTHOG_PROJECT_TOKEN", "phc_test")
    provider = posthog.init_posthog()
    monkeypatch.setattr(posthog.settings, "POSTHOG_PROJECT_TOKEN", None)

    with pytest.raises(RuntimeError, match=r"^POSTHOG_PROJECT_TOKEN is not set$"):
        provider.loader_func()
