from __future__ import annotations

import pytest

from app.browser_host.wire import PageLoad
from app.config.settings import settings
from app.constants.browser import SECURITY_WARNING_UNNAMED, SERVER_ERROR_STATUS
from app.services.browser.run_rules import (
    as_written,
    out_of_time,
    refused,
    time_warning,
    unreachable,
    users_site,
)

pytestmark = pytest.mark.unit

_ERROR_PAGE = "chrome-error://chromewebdata/"


def _load(url: str = "https://shop.test/", error_code: str = "", status: int = 200) -> PageLoad:
    return PageLoad(url=url, error_code=error_code, status=status)


def test_a_browser_error_page_is_unreachable_for_its_own_error_code() -> None:
    load = _load(_ERROR_PAGE, error_code="ERR_CONNECTION_REFUSED")
    assert unreachable(load) == "ERR_CONNECTION_REFUSED"


def test_a_browser_error_page_without_a_code_is_a_security_warning() -> None:
    assert unreachable(_load(_ERROR_PAGE)) == SECURITY_WARNING_UNNAMED


def test_a_server_error_status_is_unreachable_from_the_first_5xx() -> None:
    assert unreachable(_load(status=SERVER_ERROR_STATUS)) == f"HTTP {SERVER_ERROR_STATUS}"
    assert unreachable(_load(status=SERVER_ERROR_STATUS - 1)) is None


@pytest.mark.parametrize("status", [403, 429])
def test_a_site_that_will_not_serve_this_browser_refused_it(status: int) -> None:
    assert refused(_load(status=status)) == f"[shop.test answered HTTP {status}]"


@pytest.mark.parametrize("status", [0, 200, 401, 404, 500])
def test_a_page_served_missing_or_behind_a_sign_in_is_not_refused(status: int) -> None:
    assert refused(_load(status=status)) is None


def test_a_url_the_user_wrote_comes_back_as_they_wrote_it() -> None:
    said = ("open http://Shop.Test/Cart, please",)
    assert as_written("https://shop.test/cart/", said) == "http://Shop.Test/Cart"


def test_a_url_the_user_never_wrote_comes_back_unchanged() -> None:
    assert as_written("https://other.test/", ("open http://shop.test/",)) == "https://other.test/"


def test_a_written_url_matches_through_surrounding_blanks_and_slashes() -> None:
    assert as_written("  shop.test//  ", ("go to https://shop.test",)) == "https://shop.test"


def test_a_site_the_user_named_is_theirs_with_or_without_www() -> None:
    said = ("buy it on Shop.test",)
    assert users_site("https://www.shop.test/cart", said)
    assert users_site("https://shop.test/cart", said)


def test_a_site_the_user_never_named_is_not_theirs() -> None:
    assert not users_site("https://other.test/", ("buy it on shop.test",))


def test_a_url_with_no_host_is_not_the_users_site() -> None:
    assert not users_site("not a url", ("not a url",))


def test_a_run_is_out_of_time_exactly_at_its_cap() -> None:
    cap = settings.BROWSER_RUN_CAP_SECONDS
    assert out_of_time(100.0, 100.0 + cap)
    assert not out_of_time(100.0, 100.0 + cap - 1)


def test_a_run_is_warned_from_four_fifths_of_its_cap_with_the_minutes_spent_and_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "BROWSER_RUN_CAP_SECONDS", 45 * 60)

    assert time_warning(100.0, 100.0 + 36 * 60 - 1) is None
    warned = time_warning(100.0, 100.0 + 36 * 60)

    assert warned is not None
    assert "for 36 minutes and is stopped in about 9." in warned


def test_a_run_at_its_cap_is_stopped_not_warned() -> None:
    cap = float(settings.BROWSER_RUN_CAP_SECONDS)

    assert time_warning(0.0, cap - 1) is not None
    assert time_warning(0.0, cap) is None


def test_a_written_url_is_matched_in_lower_case_only_after_its_slashes_are_trimmed() -> None:
    assert as_written("shop.testX", ("go to https://shop.testx",)) == "https://shop.testx"
