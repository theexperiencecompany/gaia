"""Which database a server boots on: one at its revision or ahead of it, never one behind it."""

from unittest.mock import MagicMock, patch

from alembic.script import ScriptDirectory
import pytest

from app.constants.log_tags import LogTag
from app.db.schema_migrations import (
    SchemaBehindError,
    alembic_config,
    require_schema_not_behind,
)
from tests.helpers import captured_wide_event, present

SCRIPTS = ScriptDirectory.from_config(alembic_config())
HEAD = present(SCRIPTS.get_current_head())
PREVIOUS = str(present(SCRIPTS.get_revision(HEAD)).down_revision)


def _check(*database_revisions: str) -> None:
    connection = MagicMock()
    with patch("app.db.schema_migrations.MigrationContext.configure") as configure:
        configure.return_value.get_current_heads.return_value = database_revisions
        require_schema_not_behind(connection)
    configure.assert_called_once_with(connection)


async def test_a_database_at_this_codes_revision_is_accepted_silently() -> None:
    async with captured_wide_event() as event:
        _check(HEAD)

    assert "warnings" not in event


async def test_a_database_a_newer_release_migrated_is_accepted_with_a_warning() -> None:
    async with captured_wide_event() as event:
        _check("9999_from_a_newer_release")

    assert event["warnings"] == [
        {
            "msg": f"{LogTag.STARTUP} The database is ahead of this code: a newer release migrated it",
            "database_revisions": ["9999_from_a_newer_release"],
            "code_revisions": [HEAD],
        }
    ]


@pytest.mark.parametrize(
    ("revisions", "shown"), [((PREVIOUS,), f"['{PREVIOUS}']"), ((), "none")], ids=["older", "empty"]
)
def test_a_database_missing_a_revision_is_refused_with_the_command_that_fixes_it(
    revisions: tuple[str, ...], shown: str
) -> None:
    with pytest.raises(SchemaBehindError) as refused:
        _check(*revisions)

    assert str(refused.value) == (
        f"The database is at revision {shown} but this code needs ['{HEAD}']. "
        "Run the release step first: `uv run python -m scripts.post_deploy --apply` "
        "(or `mise db:upgrade` for the schema alone)."
    )
