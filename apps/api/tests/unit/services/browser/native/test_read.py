import pytest

from app.schemas.browser import BrowserTaskSecret
from app.services.browser.jev.secrets import RunSecrets
from app.services.browser.metering import MeterFn
from app.services.browser.native import read
from app.services.browser.native.driver.page import ActionOutcome
from app.services.browser.native.read import read_page
from tests.unit.services.browser.native.conftest import FakeDriver, native_browser

_SECRETS = RunSecrets({"pw": BrowserTaskSecret(value="hunter22", site="shop.test")})


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> list[MeterFn]:
    """Stand in for the small text model; record which meter it was built on."""
    built: list[MeterFn] = []

    def build(meter: MeterFn) -> str:
        built.append(meter)
        return "text-model"

    monkeypatch.setattr(read, "build_text_model", build)
    return built


async def test_a_read_runs_extract_on_the_runs_text_model(reader: list[MeterFn]) -> None:
    driver = FakeDriver()
    driver.outcomes["extract"] = ActionOutcome(error=None, content="Total: $20")
    browser = native_browser(driver)
    assert await read_page(browser, "what is the total?") == "Total: $20"
    assert driver.acted == [
        (
            "extract",
            {"query": "what is the total?", "extract_links": False, "start_from_char": 0},
            None,
        )
    ]
    assert driver.readers == ["text-model"]
    assert reader == [browser.meter]


async def test_a_read_masks_secrets_in_what_it_returns(reader: list[MeterFn]) -> None:
    driver = FakeDriver()
    driver.outcomes["extract"] = ActionOutcome(error=None, content="pw is hunter22")
    answer = await read_page(native_browser(driver, secrets=_SECRETS), "q")
    assert answer == "pw is <secret>pw</secret>"


async def test_a_read_with_no_content_returns_empty(reader: list[MeterFn]) -> None:
    assert await read_page(native_browser(FakeDriver()), "q") == ""


async def test_a_failed_read_says_why_with_secrets_masked(reader: list[MeterFn]) -> None:
    driver = FakeDriver()
    driver.outcomes["extract"] = ActionOutcome(error="timeout at hunter22", content=None)
    answer = await read_page(native_browser(driver, secrets=_SECRETS), "q")
    assert answer == "The page could not be read: timeout at <secret>pw</secret>"
