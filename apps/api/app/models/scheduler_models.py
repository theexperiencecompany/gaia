"""Why a task GAIA switched off is off."""

from enum import StrEnum


class DeactivationReason(StrEnum):
    """Why GAIA switched a task off.

    An automatic resume only touches tasks carrying the reason it owns, so a task
    the user switched off themselves (no reason) is never silently re-enabled.
    """

    USER_DORMANT = "user_dormant"
    INTEGRATION_EXPIRED = "integration_expired"
    SUBSCRIPTION_LAPSED = "subscription_lapsed"
    #: Set only when a run actually tries and finds the integration missing —
    #: unlike INTEGRATION_EXPIRED (a live connection dying, via Composio
    #: webhook). Not predicted from declared steps at authoring time.
    INTEGRATION_NEVER_CONNECTED = "integration_never_connected"
    #: A stored schedule that breaks the recurring-schedule rule; only the user can fix it.
    INVALID_SCHEDULE = "invalid_schedule"
    #: The owner is no user (the template owner, or a deleted account): it never resumes.
    OWNER_NOT_FOUND = "owner_not_found"
    #: A self-host administrator removed the owner; nothing resumes it automatically.
    MEMBER_REMOVED = "member_removed"
    #: Its trigger type was retired; it moved to the successor and runs once its owner switches it on.
    TRIGGER_RETIRED = "trigger_retired"
