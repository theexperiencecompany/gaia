"""The single list of paths that stay free when the paywall is deny-by-default.

EntitlementMiddleware blocks every authenticated request whose caller is not
on PRO. That is only safe because the handful of surfaces a lapsed user still
needs — to see who they are, to pay, to log out, to let a provider call us back —
are enumerated here and nowhere else. A second copy of this list would drift and
silently open a paid surface, which is the exact bug the middleware exists to
prevent.

Matching is a plain startswith on request.url.path, so an entry frees a
whole subtree. Keep entries as specific as the surface actually needs: every
extra character is a route that can never be monetised. The two liveness
aliases that are themselves prefixes of everything live in FREE_EXACT_PATHS
and are matched whole.
"""

import re

from app.constants.connected_apps import AUTHORIZATION_SERVER_PATHS
from app.constants.mcp import MCP_OAUTH_CALLBACK_PATH
from app.constants.nurture import WHY_LEFT_PATH

# The health router also answers on these two; as prefixes they would free every path,
# so they are compared for equality. The OAuth endpoints run before any session exists,
# and /authorize carries the API cookie: gated, a free user would get a 402, not consent.
FREE_EXACT_PATHS: frozenset[str] = (
    frozenset({"/", "/api/v1/", "/favicon.ico"})
    | AUTHORIZATION_SERVER_PATHS
    | {
        # What a signed-out visitor sees of the marketplace; adding an app beside it stays paid.
        "/api/v1/integrations/config",
        "/api/v1/integrations/community",
        "/api/v1/integrations/apps",
        "/api/v1/integrations/apps/categories",
        "/api/v1/integrations/public-pages",
        "/api/v1/integrations/search",
        "/api/v1/integrations/marketplace",
        "/api/v1/workflows/community",  # the use-case pages' published workflows
    }
)

# Open to a signed-out visitor too, one item each; {} is exactly one path segment, so what
# sits below (adding the app, POST /integrations/public/{id}/add) stays paid.
FREE_PATH_TEMPLATES: tuple[str, ...] = (
    "/api/v1/integrations/marketplace/{}",
    "/api/v1/integrations/public/{}",
    "/api/v1/integrations/public/{}/workflows",
    "/api/v1/workflows/public/{}",
    # Pictures in briefs people were already sent, signed by the token in their address.
    "/api/v1/briefings/editions/{}/{}",
    "/api/v1/briefings/stamps/{}",
    # Shared files on the content host, authorised by their own link.
    "/api/v1/usercontent/{}",
    "/api/v1/usercontent/{}/thumb.jpg",
)
_FREE_TEMPLATE = re.compile("|".join(t.replace("{}", "[^/]+") for t in FREE_PATH_TEMPLATES))

# Ordered roughly by "why is this free": infrastructure, auth, payment, public,
# self-authenticating callbacks. Each entry carries the reason it must stay open.
FREE_PATH_PREFIXES: tuple[str, ...] = (
    # ── Infrastructure / observability ──────────────────────────────────────
    "/health",  # liveness probe — Swarm restarts the task if this 402s
    "/ping",  # readiness probe, same reason
    "/metrics",  # Prometheus scrape; the scraper has no user session at all
    "/docs",  # Swagger UI (covers /docs/oauth2-redirect)
    "/redoc",  # ReDoc UI
    "/openapi.json",  # schema both doc UIs fetch
    "/static",  # mounted static assets (favicons, email images)
    "/api/v1/ping",  # v1-prefixed readiness probe
    # Identity: the web shell renders the paywall modal *inside* the authenticated layout,
    # so it needs the session user before it can show the wall — a 402 here would loop
    # (paywall opens -> layout refetches -> 402 -> paywall).
    "/api/v1/user/me",  # GET (session bootstrap) + PATCH (profile)
    "/api/v1/user/name",  # profile chores: no spend, and the wall shows the name
    "/api/v1/user/timezone",  # the wall and receipts render in the user's zone
    "/api/v1/user/holo-card",  # public card lookup by id, plus the owner's colour
    #                             pick: a profile chore like name and timezone
    "/api/v1/user/mascot",  # the phone has people dress their GAIA before the plans
    "/api/v1/user/first-steps",  # activation checklist state, refetched on every route
    #                               change — a 402 during the cache window would show a
    #                               just-paid user the paywall
    "/api/v1/user/logout",  # a lapsed user must be able to leave
    "/api/v1/user/deletion",  # and to delete their account, or take that back
    "/api/v1/oauth",  # login redirects + provider callbacks (no session yet)
    "/api/v1/mobile-auth",  # linking a phone is signing in, and the plans are sold there;
    #                         a lapsed user must also be able to unlink one they lost
    "/api/v1/dev/",  # dev-only identity router; mounted only in development
    # ── Payment: the way out of the paywall cannot itself be paywalled ─────
    "/api/v1/payments",  # plans, checkout-session, verify, status, cancel,
    #                      portal, history, invoices, webhooks/dodo (no session)
    # ── Onboarding: runs before the first subscription exists ──────────────
    "/api/v1/onboarding",  # status/phase/preferences drive the pre-pay flow
    # ── Public marketing surfaces (no session required) ────────────────────
    "/api/v1/workflows/explore",  # the public template catalogue; use-case pages read it
    "/api/v1/desktop/releases",  # public download lookup for the landing page
    "/api/v1/link-preview",  # hover previews of allowlisted links on public blog posts
    # ── Support: a blocked user must be able to tell us they are blocked ───
    "/api/v1/support",  # request submission + its rate-limit status
    # ── Self-authenticating callbacks and bridges (no user session) ────────
    "/api/v1/bot",  # internal bot API-key router; its two spend-incurring
    #                 turns gate themselves per turn against the *linked* user.
    #                 WorkOSAuthMiddleware excludes this prefix too, so
    #                 request.state.user is never populated here.
    "/api/v1/webhook",  # Composio provider webhook, signature-authenticated
    "/api/v1/platform-auth",  # Discord/Slack OAuth callbacks, no session
    "/api/v1/notifications/unsubscribe",  # HMAC-signed one-click unsubscribe
    f"{WHY_LEFT_PATH}/",  # "What stopped you?" answers: by definition from someone who did not pay
    "/api/v1/notifications/unregister-device",  # logout must always drop the push
    #                                              token, or a lapsed user keeps
    #                                              getting pushed after signing out
    MCP_OAUTH_CALLBACK_PATH,  # MCP provider callback, authenticated by state
    "/api/v1/integrations/connect-link",  # login-free single-use connect code
    "/api/v1/device/pair/start",  # device daemon pairing — authenticates with
    "/api/v1/device/pair/poll",  # the pairing code, not a user session
    "/api/v1/device/token",  # refresh-credential exchange
    "/api/v1/device/servers",  # device connect JWT, checked in-handler
    # Browser links a run hands out, each authorised by the capability in its URL (a live
    # code or takeover token, a recap or step-frame code); the browser's own task and
    # session routes beside them stay paid.
    "/api/v1/browser/live/",
    "/api/v1/browser/replays/",
    "/api/v1/browser/shots/",
    # A heygaia.link opens by its slug for anyone, signed in or not; the owner's
    # state and stop-sharing beside it spend nothing. Minting (POST /api/v1/l) stays paid.
    "/api/v1/l/",
    # Connected apps: the consent prompt and the decline let a free user see why they
    # cannot connect and send the app back a clean access_denied; approving
    # (/api/v1/connected-apps/approve) stays paid.
    "/api/v1/connected-apps/consent/",
    # A user whose Pro lapsed must still see and disconnect what can reach their GAIA.
    "/api/v1/connected-apps/grants",
)


def is_free_path(path: str) -> bool:
    """Whether path is exempt from the paid-only gate."""
    return (
        path in FREE_EXACT_PATHS
        or path.startswith(FREE_PATH_PREFIXES)
        or _FREE_TEMPLATE.fullmatch(path) is not None
    )
