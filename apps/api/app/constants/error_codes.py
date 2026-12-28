"""Machine-readable API error codes (mirrored in web errorCodes.ts)."""

# 401 — GAIA session missing/invalid/expired; client shows the login modal.
NOT_AUTHENTICATED = "NOT_AUTHENTICATED"

# 503 — the session could not be checked against its store; it may still be valid, so retry.
SESSION_CHECK_UNAVAILABLE = "session_check_unavailable"

# 403 — authenticated but the integration has no active connection.
INTEGRATION_NOT_CONNECTED = "INTEGRATION_NOT_CONNECTED"

# 401 — local login presented a wrong email/password.
INVALID_CREDENTIALS = "invalid_credentials"

# 400 — the emailed sign-in code is wrong, expired, used, or out of tries.
EMAIL_CODE_INVALID = "email_code_invalid"

# 429 — this address was mailed too many sign-in codes; the desktop app offers Google.
EMAIL_CODE_LIMIT = "email_code_limit"

# 403 — self-host signup is invite-only and no invite was presented.
REGISTRATION_CLOSED = "registration_closed"

# 403 — a self-host's first signup presented no SETUP_TOKEN, or a wrong one.
SETUP_TOKEN_INVALID = "setup_token_invalid"  # nosec B105 -- an error code, not a credential

# 403 — the self-host invite link is unknown, used, revoked or expired.
INVITE_INVALID = "invite_invalid"

# 409 — an instance administrator account cannot be removed.
CANNOT_REMOVE_ADMIN = "cannot_remove_admin"

# 503 — a removed member's automation could not all be stopped; removing again retries.
MEMBER_OFFBOARDING_INCOMPLETE = "member_offboarding_incomplete"

# 409 — briefs cannot be turned off while workflows deliver to the brief; body names them.
BRIEF_DELIVERY_WORKFLOWS_EXIST = "brief_delivery_workflows_exist"

# 409 — a workflow cannot send its results to the brief while the user has briefs off.
BRIEFS_OFF = "briefs_off"

# 409 — a standing-instructions save raced another write; body carries current_revision.
INSTRUCTIONS_CONFLICT = "INSTRUCTIONS_CONFLICT"

# 401 — the bot request's X-Bot-API-Key is missing or wrong (bot misconfigured).
BOT_API_KEY_INVALID = "BOT_API_KEY_INVALID"

# 401 — the platform account is not linked to a GAIA user; the bot offers /auth.
# Both bot codes are mirrored in libs/shared/ts/src/bots/utils/failure-reasons.ts.
BOT_ACCOUNT_NOT_LINKED = "BOT_ACCOUNT_NOT_LINKED"

# 409 — a user-facing feature flag is killed for everyone; the choice cannot be changed now.
FEATURE_KILLED = "FEATURE_KILLED"

# 404 — a self-hosted instance sends no support request to GAIA's support team.
GAIA_SUPPORT_UNAVAILABLE = "gaia_support_unavailable"
# 400 — Cloudflare Turnstile rejected the public contact form's token.
TURNSTILE_VERIFICATION_FAILED = "turnstile_verification_failed"
# 503 — the Turnstile token could not be checked (secret unset, siteverify down or slow).
TURNSTILE_UNAVAILABLE = "turnstile_unavailable"
# 422 — a public contact request with no session and no email to reply to.
CONTACT_EMAIL_REQUIRED = "contact_email_required"
# 404 — the conversation does not exist or belongs to another user (never told apart).
CONVERSATION_NOT_FOUND = "CONVERSATION_NOT_FOUND"
TEMPORARY_CHAT_ENDED = "temporary_chat_ended"
NOT_A_TEMPORARY_CHAT = "not_a_temporary_chat"

# 503 — MAINTENANCE_MODE is on; clients show the upgrade screen and retry later.
MAINTENANCE = "MAINTENANCE"

# 400 — the public link-preview route only previews https links to hosts on its allowlist.
LINK_PREVIEW_NOT_ALLOWED = "link_preview_not_allowed"

# 504 — the page did not answer within the public link-preview route's short timeout.
LINK_PREVIEW_TIMEOUT = "link_preview_timeout"

# 410 — a connected app's consent request is unknown, already decided, or past its ten minutes.
CONSENT_REQUEST_EXPIRED = "consent_request_expired"

# 422 — the user approved a connected app for more access than it asked for.
ACCESS_NOT_OFFERED = "access_not_offered"

# 404 — the grant is not one of the user's live connected apps.
CONNECTED_APP_NOT_FOUND = "connected_app_not_found"

# Notifications cannot be turned on for one more phone: the account is at its limit.
TOO_MANY_PHONES = "too_many_phones"

# 403 — the account is locked while it waits to be erased; clients show the restore screen.
ACCOUNT_BEING_DELETED = "ACCOUNT_BEING_DELETED"
# 409 — erasing has started, so the account can no longer be restored.
ACCOUNT_ERASURE_STARTED = "account_erasure_started"
# 404 — account deletion is switched off for this user.
ACCOUNT_DELETION_UNAVAILABLE = "account_deletion_unavailable"
# The reminder to snooze never fired for this user, or its notification is no longer kept.
REMINDER_NOT_FIRED = "reminder_not_fired"
