"""The proxy's table of sandbox commands: anything it does not name is refused."""

from __future__ import annotations

import pytest

from app.browser_host.cdp_policy import CdpRule, rule_for

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "method",
    ["Network.getCookies", "", None, 7, ["Page.navigate"]],
    ids=["unnamed", "empty", "none", "number", "list"],
)
def test_a_method_the_table_does_not_name_is_refused(method: object) -> None:
    assert rule_for(method) is CdpRule.REFUSE


def test_a_named_method_keeps_its_rule() -> None:
    assert rule_for("Input.dispatchMouseEvent") is CdpRule.POINTER
