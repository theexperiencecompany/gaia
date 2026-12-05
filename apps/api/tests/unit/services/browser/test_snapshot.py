from dataclasses import replace

import pytest

from app.constants.browser import (
    BROWSER_ELEMENTS_MAX_CHARS,
    BROWSER_FIELD_VALUE_CHARS,
    BROWSER_MAX_FIELD_VALUES,
    BROWSER_MAX_TABS,
    SNAPSHOT_END_MARKER,
    SNAPSHOT_MARKER,
)
from app.schemas.browser import BrowserSecret
from app.services.browser.driver.page import FieldValue, Tab
from app.services.browser.secrets import RunSecrets
from app.services.browser.snapshot import render_snapshot, take_snapshot
from tests.unit.services.browser.conftest import PAGE, FakeDriver, live_browser

_NO_SECRETS = RunSecrets({})


def _lines(snapshot: str) -> list[str]:
    return snapshot.splitlines()


def test_a_snapshot_sits_between_its_markers_with_title_url_and_elements() -> None:
    lines = _lines(render_snapshot(replace(PAGE, elements="[1]<a>Home</a>"), _NO_SECRETS))
    assert lines[0] == SNAPSHOT_MARKER
    assert lines[1] == "Title: Cart"
    assert lines[2] == "URL: https://shop.test/cart"
    assert lines[-3] == (
        "Elements ([n] is the number to act on; indented lines belong to the element above):"
    )
    assert lines[-2] == "[1]<a>Home</a>"
    assert lines[-1] == SNAPSHOT_END_MARKER


def test_a_page_with_no_elements_says_it_may_still_be_loading() -> None:
    snapshot = render_snapshot(replace(PAGE, elements=""), _NO_SECRETS)
    assert "(no interactive elements: the page may still be loading)" in _lines(snapshot)


def test_one_tab_gets_no_tabs_line() -> None:
    tabs = (Tab(tab_id="AB12", url="https://shop.test/cart", title="Cart"),)
    snapshot = render_snapshot(replace(PAGE, tabs=tabs), _NO_SECRETS)
    assert not any(line.startswith("Tabs:") for line in _lines(snapshot))


def test_two_tabs_get_a_tabs_line() -> None:
    tabs = (
        Tab(tab_id="AB12", url="https://shop.test/cart", title="Cart"),
        Tab(tab_id="CD34", url="https://docs.test/", title="Docs"),
    )
    snapshot = render_snapshot(replace(PAGE, tabs=tabs), _NO_SECRETS)
    assert _lines(snapshot)[3] == "Tabs: AB12 Cart (current); CD34 Docs"


def test_several_tabs_are_listed_by_id_with_the_current_one_marked() -> None:
    tabs = (
        Tab(tab_id="AB12", url="https://shop.test/cart", title="Cart"),
        Tab(tab_id="CD34", url="https://docs.test/", title=""),
        Tab(tab_id="EF56", url="https://news.test/", title="N" * 50),
    )
    snapshot = render_snapshot(replace(PAGE, tabs=tabs), _NO_SECRETS)
    assert _lines(snapshot)[3] == (
        f"Tabs: AB12 Cart (current); CD34 https://docs.test/; EF56 {'N' * 40}"
    )


def test_tabs_past_the_cap_are_not_listed() -> None:
    tabs = tuple(
        Tab(tab_id=f"T{n:03}", url=f"https://t{n}.test/", title=f"t{n}")
        for n in range(BROWSER_MAX_TABS + 1)
    )
    snapshot = render_snapshot(replace(PAGE, tabs=tabs), _NO_SECRETS)
    tabs_line = _lines(snapshot)[3]
    assert f"T{BROWSER_MAX_TABS - 1:03}" in tabs_line
    assert f"T{BROWSER_MAX_TABS:03}" not in tabs_line


def test_scroll_line_says_screens_above_and_below() -> None:
    snapshot = render_snapshot(replace(PAGE, screens_above=0.0, screens_below=2.5), _NO_SECRETS)
    assert _lines(snapshot)[3] == "Scroll: 0.0 screens above, 2.5 below"


def test_no_scroll_line_when_the_page_did_not_say_either_side() -> None:
    for above, below in ((None, 1.0), (1.0, None)):
        snapshot = render_snapshot(
            replace(PAGE, screens_above=above, screens_below=below), _NO_SECRETS
        )
        assert not any(line.startswith("Scroll:") for line in _lines(snapshot))


def test_closed_dialogs_and_filled_fields_are_said() -> None:
    page = replace(
        PAGE,
        dialogs=("Leave site?",),
        field_values=(FieldValue(label="Name", value="Ada"), FieldValue(label="Plan", value="Pro")),
    )
    lines = _lines(render_snapshot(page, _NO_SECRETS))
    assert lines[3] == "Dialog closed: Leave site?"
    assert lines[4] == "Filled now: Name = Ada; Plan = Pro"


def test_no_filled_now_line_when_nothing_is_filled() -> None:
    snapshot = render_snapshot(PAGE, _NO_SECRETS)
    assert not any(line.startswith("Filled now") for line in _lines(snapshot))


def test_elements_past_the_cap_are_cut_at_a_whole_line_saying_how_much() -> None:
    line = "x" * 99
    elements = "\n".join([line] * (BROWSER_ELEMENTS_MAX_CHARS // 100 + 5))
    snapshot = render_snapshot(replace(PAGE, elements=elements), _NO_SECRETS)
    lines = _lines(snapshot)
    assert lines[-3] == line
    assert len(snapshot) < len(elements)
    assert lines[-2].startswith("[") and "more lines of elements not shown" in lines[-2]


@pytest.mark.parametrize("line_chars", [98, 99])
def test_elements_past_the_cap_keep_every_line_that_fits_and_count_the_rest(
    line_chars: int,
) -> None:
    numbered = [f"{n:04d}".ljust(line_chars, "x") for n in range(450)]
    fitting = BROWSER_ELEMENTS_MAX_CHARS // (line_chars + 1)

    snapshot = render_snapshot(replace(PAGE, elements="\n".join(numbered)), _NO_SECRETS)

    lines = _lines(snapshot)
    assert lines[-3] == numbered[fitting - 1]
    shown_after = f"[{450 - fitting} more lines of elements not shown: scroll or read the page]"
    assert lines[-2] == shown_after


def test_filled_fields_past_the_cap_are_counted_not_listed() -> None:
    values = tuple(
        FieldValue(label=f"f{n}", value="v") for n in range(BROWSER_MAX_FIELD_VALUES + 3)
    )
    snapshot = render_snapshot(replace(PAGE, field_values=values), _NO_SECRETS)
    assert f"f{BROWSER_MAX_FIELD_VALUES} = v" not in snapshot
    assert "(and 3 more fields)" in snapshot


def test_elements_at_the_cap_are_whole() -> None:
    elements = "x" * BROWSER_ELEMENTS_MAX_CHARS
    snapshot = render_snapshot(replace(PAGE, elements=elements), _NO_SECRETS)
    assert _lines(snapshot)[-2] == elements


def test_a_secret_on_the_page_is_masked_to_its_placeholder() -> None:
    secrets = RunSecrets({"pw": BrowserSecret(value="hunter22", site="shop.test")})
    page = replace(PAGE, url="https://shop.test/?p=hunter22", elements="[1]<input value=hunter22>")
    snapshot = render_snapshot(page, secrets)
    assert "hunter22" not in snapshot
    assert "<secret>pw</secret>" in snapshot


async def test_take_snapshot_reads_the_page_and_marks_the_browser_snapshotted() -> None:
    driver = FakeDriver(page=replace(PAGE, elements="[7]<a>Help</a>"))
    browser = live_browser(driver)
    snapshot = await take_snapshot(browser)
    assert browser.snapshotted
    assert "[7]<a>Help</a>" in snapshot


async def test_a_browser_without_its_secrets_values_shows_no_field_value() -> None:
    """A1: a reattached browser holds no secret values, so Filled now and the elements showed one."""
    page = replace(
        PAGE,
        elements="[1]<input value=sk-live-9f3a />",
        field_values=(FieldValue(label="API key", value="sk-live-9f3a"),),
    )
    browser = live_browser(FakeDriver(page=page))
    browser.record.secret_names = ["key"]
    snapshot = await take_snapshot(browser)
    assert "sk-live-9f3a" not in snapshot
    assert "API key = " in snapshot


def test_a_field_value_cut_inside_a_secret_keeps_no_prefix_of_it() -> None:
    """A2: the value was cut before it was masked, so the cut half of a secret stayed."""
    secret = "s" * BROWSER_FIELD_VALUE_CHARS + "tail"
    secrets = RunSecrets({"key": BrowserSecret(value="p" + secret, site="shop.test")})
    page = replace(PAGE, field_values=(FieldValue(label="Key", value="p" + secret),))
    snapshot = render_snapshot(page, secrets)
    assert "p" + "s" * 10 not in snapshot


def test_a_field_value_of_exactly_the_cap_is_shown_whole() -> None:
    value = "v" * (BROWSER_FIELD_VALUE_CHARS - 3) + "hun"
    secrets = RunSecrets({"pw": BrowserSecret(value="hunter22", site="shop.test")})
    page = replace(PAGE, field_values=(FieldValue(label="Note", value=value),))
    assert f"Note = {value}" in render_snapshot(page, secrets)
