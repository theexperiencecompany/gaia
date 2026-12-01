"""The re-wrap script exits non-zero naming every data key it could not open, after moving the rest."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.scripts import vault_rewrap
from app.services.envelope.data_keys import RewrapReport


@pytest.mark.parametrize(
    ("report", "code"),
    [
        (RewrapReport(moved=3, unreadable=()), 0),
        (RewrapReport(moved=2, unreadable=("u7", "u9")), 1),
    ],
    ids=["every key moved", "two did not open"],
)
async def test_the_script_says_how_many_moved_and_fails_on_any_it_could_not_open(
    report: RewrapReport, code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    kek = SimpleNamespace(name="env", key_id="2")
    with (
        patch.object(vault_rewrap, "current_kek", return_value=kek),
        patch.object(vault_rewrap, "rewrap_all", AsyncMock(return_value=report)),
    ):
        assert await vault_rewrap._run(apply=True) == code

    out, err = capsys.readouterr()
    assert out == f"re-wrapped {report.moved} data key(s) under the env KEK, key 2\n"
    assert err == ("2 data key(s) did not open and were left as they are: u7, u9\n" if code else "")
