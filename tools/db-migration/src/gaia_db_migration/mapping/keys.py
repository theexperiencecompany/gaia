"""The keys references name, one constant per referenced table key."""

from gaia_db_migration.spec import KeySet

USERS = KeySet("users", ("id",))
INTEGRATIONS = KeySet("integrations", ("integration_id",))
INTEGRATION_ACCOUNTS = KeySet("user_integration_accounts", ("id",))
CONVERSATIONS = KeySet("conversations", ("conversation_id",))
CONVERSATION_OWNERS = KeySet("conversations", ("conversation_id", "user_id"))
WORKFLOWS = KeySet("workflows", ("id",))
TODOS = KeySet("todos", ("id",))
PROJECTS = KeySet("projects", ("id",))
SCOUT_RECIPES = KeySet("scout_recipes", ("id",))
SHORT_LINKS = KeySet("short_links", ("slug",))
