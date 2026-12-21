from scripts.evals.browser import chosen

_IDS = [
    "tests/integration/real/browser/test_scenarios_tasks.py::test_a_payment_asks_even_when_every_approval_is_allowed",
    "tests/integration/real/browser/test_scenarios_signin.py::test_a_late_reply_reopens_the_paused_browser_filled",
    "tests/integration/real/browser/test_scenarios_stops.py::test_a_page_that_fails_is_told_plainly",
]


def test_no_name_runs_every_scenario() -> None:
    assert chosen(_IDS, []) == _IDS


def test_a_name_picks_the_scenarios_whose_test_name_holds_it() -> None:
    assert chosen(_IDS, ["payment", "paused"]) == _IDS[:2]


def test_a_name_matches_the_test_name_only_never_its_path() -> None:
    assert chosen(_IDS, ["signin"]) == []


def test_an_option_shaped_name_selects_nothing_and_never_reaches_pytest() -> None:
    assert chosen(_IDS, ["--collect-only"]) == []
