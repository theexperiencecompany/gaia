import pytest

from app.schemas.browser import BrowserTaskSecret
from app.services.browser.jev.secrets import RunSecrets
from app.services.browser.ledger import RunLedger
from app.services.browser.native import read
from app.services.browser.native.driver import ActionOutcome
from app.services.browser.native.read import read_page
from tests.unit.services.browser.native.conftest import FakeDriver, native_browser

_SECRETS = RunSecrets({"pw": BrowserTaskSecret(value="hunter22", site="shop.test")})


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> list[RunLedger]:
    """Stand in for the small text model; record which run's ledger it was built on."""
    built: list[RunLedger] = []

    def build(ledger: RunLedger) -> str:
        built.append(ledger)
        return "text-model"

    monkeypatch.setattr(read, "build_text_model", build)
    return built


async def test_a_read_runs_extract_on_the_runs_text_model(reader: list[RunLedger]) -> None:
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
    assert reader == [browser.ledger]


async def test_a_read_masks_secrets_in_what_it_returns(reader: list[RunLedger]) -> None:
    driver = FakeDriver()
    driver.outcomes["extract"] = ActionOutcome(error=None, content="pw is hunter22")
    answer = await read_page(native_browser(driver, secrets=_SECRETS), "q")
    assert answer == "pw is <secret>pw</secret>"


async def test_a_read_with_no_content_returns_empty(reader: list[RunLedger]) -> None:
    assert await read_page(native_browser(FakeDriver()), "q") == ""


async def test_a_failed_read_says_why_with_secrets_masked(reader: list[RunLedger]) -> None:
    driver = FakeDriver()
    driver.outcomes["extract"] = ActionOutcome(error="timeout at hunter22", content=None)
    answer = await read_page(native_browser(driver, secrets=_SECRETS), "q")
    assert answer == "The page could not be read: timeout at <secret>pw</secret>"
