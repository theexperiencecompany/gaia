"""The keys references name, one constant per referenced table key."""

from gaia_db_migration.spec import KeySet

USERS = KeySet("users", ("id",))
INTEGRATIONS = KeySet("integrations", ("integration_id",))
INTEGRATION_ACCOUNTS = KeySet("user_integration_accounts", ("id",))
CONVERSATIONS = KeySet("conversations", ("conversation_id",))
CONVERSATION_OWNERS = KeySet("conversations", ("conversation_id", "user_id"))
WORKFLOWS = KeySet("workflows", ("id",))
WORKFLOW_OWNERS = KeySet("workflows", ("id", "user_id"))
WORKFLOW_RUN_OWNERS = KeySet("workflow_executions", ("execution_id", "user_id"))
TODOS = KeySet("todos", ("id",))
TODO_OWNERS = KeySet("todos", ("id", "user_id"))
REMINDER_OWNERS = KeySet("reminders", ("id", "user_id"))
APPROVAL_OWNERS = KeySet("approval_ledger", ("approval_id", "user_id"))
BRIEFING_OWNERS = KeySet("briefings", ("id", "user_id"))
ARTIFACT_OWNERS = KeySet("artifacts", ("id", "user_id"))
PROJECTS = KeySet("projects", ("id",))
SCOUT_RECIPES = KeySet("scout_recipes", ("id",))
SHORT_LINKS = KeySet("short_links", ("slug",))
