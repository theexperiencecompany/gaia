"""Every collection's move, in one place: the specs transfer and verify both run."""

from gaia_db_migration.mapping.automation import AUTOMATION_SPECS
from gaia_db_migration.mapping.briefings import BRIEFING_SPECS
from gaia_db_migration.mapping.content import CONTENT_SPECS
from gaia_db_migration.mapping.conversations import CONVERSATION_SPECS
from gaia_db_migration.mapping.identity import USER_SPECS
from gaia_db_migration.mapping.integrations import INTEGRATION_SPECS
from gaia_db_migration.mapping.leaf import LEAF_SPECS
from gaia_db_migration.mapping.productivity import PRODUCTIVITY_SPECS
from gaia_db_migration.spec import CollectionSpec

SPECS: tuple[CollectionSpec, ...] = (
    *USER_SPECS,
    *CONVERSATION_SPECS,
    *PRODUCTIVITY_SPECS,
    *AUTOMATION_SPECS,
    *BRIEFING_SPECS,
    *INTEGRATION_SPECS,
    *CONTENT_SPECS,
    *LEAF_SPECS,
)
