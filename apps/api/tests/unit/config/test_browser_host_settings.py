"""The browser host's own settings: a blank key is no key; Fortress's persona settings fail loud.

Compose spells an unset key ${BROWSER_HOST_KEY:-}, an empty string; read as a
key, it made every request fail authentication while the websocket URLs left
it out, so the host refused itself.
"""

import re

from pydantic import ValidationError
import pytest

from app.config.browser_host_settings import BrowserHostSettings

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(("given", "read"), [("", None), ("k" * 32, "k" * 32)])
def test_a_blank_host_key_reads_as_unset_and_a_real_one_as_itself(
    monkeypatch: pytest.MonkeyPatch, given: str, read: str | None
) -> None:
    monkeypatch.setenv("BROWSER_HOST_KEY", given)

    assert read == BrowserHostSettings().BROWSER_HOST_KEY


@pytest.mark.parametrize(("given", "read"), [("", None), ("jwt-key", "jwt-key")])
def test_a_blank_fortress_license_reads_as_unset_and_a_real_one_as_itself(
    monkeypatch: pytest.MonkeyPatch, given: str, read: str | None
) -> None:
    """Compose spells it ${TILION_LICENSE_KEY:-}: a blank one must leave Fortress on ~/.tilion or no license."""
    monkeypatch.setenv("TILION_LICENSE_KEY", given)

    key = BrowserHostSettings().TILION_LICENSE_KEY
    assert (key.get_secret_value() if key is not None else None) == read


@pytest.mark.parametrize(
    ("given", "read"), [("", None), ("http://10.0.0.1:3128", "http://10.0.0.1:3128")]
)
def test_a_blank_egress_proxy_reads_as_direct_egress_and_a_real_one_as_itself(
    monkeypatch: pytest.MonkeyPatch, given: str, read: str | None
) -> None:
    """Compose spells it ${BROWSER_HOST_EGRESS_PROXY:-}: blank must mean no proxy, not a malformed one."""
    monkeypatch.setenv("BROWSER_HOST_EGRESS_PROXY", given)

    proxy = BrowserHostSettings().BROWSER_HOST_EGRESS_PROXY
    assert (proxy.get_secret_value() if proxy is not None else None) == read


@pytest.mark.parametrize(
    ("given", "read"),
    [("", ("en-US", "en")), ("en-US, de ,de-DE", ("en-US", "de", "de-DE"))],
)
def test_fortress_languages_read_as_a_list_and_a_blank_one_as_the_personas(
    monkeypatch: pytest.MonkeyPatch, given: str, read: tuple[str, ...]
) -> None:
    monkeypatch.setenv("FORTRESS_LANGUAGES", given)

    assert read == BrowserHostSettings().FORTRESS_LANGUAGES


def test_fortress_languages_not_led_by_en_us_refuse_to_boot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Measured: led by en-IN, created contexts send an Accept-Language their JS does not report."""
    monkeypatch.setenv("FORTRESS_LANGUAGES", "en-IN,en")

    with pytest.raises(ValidationError, match="must start with en-US"):
        BrowserHostSettings()


@pytest.mark.parametrize(
    ("given", "read"), [("", "Asia/Kolkata"), ("Europe/Berlin", "Europe/Berlin")]
)
def test_a_fortress_timezone_is_a_known_zone_and_a_blank_one_the_personas(
    monkeypatch: pytest.MonkeyPatch, given: str, read: str
) -> None:
    monkeypatch.setenv("FORTRESS_TIMEZONE", given)
    assert read == BrowserHostSettings().FORTRESS_TIMEZONE

    monkeypatch.setenv("FORTRESS_TIMEZONE", "Mars/Olympus")
    with pytest.raises(ValidationError, match="Mars/Olympus. is not an IANA timezone"):
        BrowserHostSettings()


@pytest.mark.parametrize(
    ("given", "read"), [("", None), ("https://cdp.heygaia.io", "https://cdp.heygaia.io")]
)
def test_a_blank_sandbox_url_reads_as_unset_and_an_https_one_as_itself(
    monkeypatch: pytest.MonkeyPatch, given: str, read: str | None
) -> None:
    monkeypatch.setenv("BROWSER_HOST_SANDBOX_URL", given)

    assert read == BrowserHostSettings().BROWSER_HOST_SANDBOX_URL


@pytest.mark.parametrize("given", ["http://cdp.heygaia.io", "cdp.heygaia.io"])
def test_a_sandbox_url_that_would_send_a_session_token_in_the_clear_refuses_to_boot(
    monkeypatch: pytest.MonkeyPatch, given: str
) -> None:
    monkeypatch.setenv("BROWSER_HOST_SANDBOX_URL", given)

    refusal = f"BROWSER_HOST_SANDBOX_URL must be an https URL, got {given!r}"
    with pytest.raises(ValidationError, match=re.escape(refusal)):
        BrowserHostSettings()


@pytest.mark.parametrize(
    ("other", "value"), [("BROWSER_HOST_FORTRESS", "true"), ("CHROMIUM_BIN", "/usr/bin/chromium")]
)
def test_google_chrome_beside_another_browser_refuses_to_boot(
    monkeypatch: pytest.MonkeyPatch, other: str, value: str
) -> None:
    monkeypatch.delenv("CHROMIUM_BIN", raising=False)
    monkeypatch.setenv("BROWSER_HOST_GOOGLE_CHROME", "true")
    assert BrowserHostSettings().BROWSER_HOST_GOOGLE_CHROME is True

    monkeypatch.setenv(other, value)
    with pytest.raises(ValidationError, match="installs its own browser"):
        BrowserHostSettings()
