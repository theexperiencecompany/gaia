"""What each provider answers: its credential check, its identity, one read, one write and its sign-in.

A provider is named for its API, not for the connector that reaches it, so the stripe CLI and the
stripe SDK meet one Stripe. KEYS holds the one valid secret each provider accepts.
"""

from collections.abc import Callable
import os
from pathlib import Path
import time
from urllib.parse import parse_qs

from rest_apis import REST_APIS
from sim import Json, Request, Response, Route, Service, bearer, header, ok

KEYS: dict[str, str] = {
    "github": "ghp_simtoken0123456789abcdefghijklmnopqr",
    "cloudflare": "sim_cf_0123456789abcdefghijklmnop",
    "fly": "sim_fly_0123456789abcdefghijkl",
    "aws": "AKIASIMKEY0123456789",
    "doppler": "dp.pt.simdoppler0123456789abcdefghijklmn",
    "resend": "re_simkey_0123456789abcdefghij",
    "openai": "sk-proj-simkey0123456789abcdefghij",
    "twilio": "simtwilioauthtoken0123456789abcd",
    "sendgrid": "SG.simkey0123456789.abcdefghijklmnopqrstuv",
    "postmark": "sim-postmark-0123456789abcdefghijkl",
    "digitalocean": "dop_v1_simkey0123456789abcdefghij",
    "sentry": "sntrys_simkey0123456789abcdefghij",
    "render": "rnd_simkey0123456789abcdefghij",
    "hetzner": "simhetznerkey0123456789abcdefghijklmnop",
    "dodo": "dodo_sim_key0123456789abcdefghij",
    "firecrawl": "fc-simkey0123456789abcdefghij",
    "plausible": "simplausiblekey0123456789abcdefghij",
    "kapso": "simkapsotoken0123456789abcdefghij",
    "gitlab": "glpat-simtoken0123456789abcdef",
    **{api.id: api.key for api in REST_APIS},
}
TWILIO_SID = "ACsim0123456789abcdef0123456789ab"
CONTROL_DIR = Path(os.environ.get("SIM_CONTROL_DIR", "."))


def approved(service: str) -> bool:
    """Whether the test has approved this provider's pending device sign-in."""
    return (CONTROL_DIR / f"approved-{service}").exists()


def approval(service: str) -> str | None:
    """Return what the test handed over when it approved: the grant the provider page shows the user."""
    path = CONTROL_DIR / f"approved-{service}"
    return path.read_text() if path.exists() else None


def _sigv4(req: Request, key: str) -> bool:
    return f"Credential={key}/" in req.headers.get("authorization", "")


def _basic_password(req: Request, key: str) -> bool:
    pair = req.basic()
    return pair is not None and pair[1] == key


def _refusal(status: int, body: Json) -> Response:
    return Response(status=status, body=body)


def _bearer_rest(
    name: str,
    hosts: tuple[str, ...],
    *routes: Route,
    refusal: Response | None = None,
) -> Service:
    return Service(
        name=name,
        hosts=hosts,
        key=KEYS[name],
        authenticated=bearer,
        refusal=refusal or _refusal(401, {"error": {"message": "Invalid API key"}}),
        routes=routes,
    )


# ---------------------------------------------------------------- GitHub (gh), with device sign-in
_GH_DEVICE = {
    "device_code": "simdevicecode0123456789",
    "user_code": "SIM1-2345",
    "verification_uri": "https://github.com/login/device",
    "expires_in": 900,
    "interval": 1,
}


def _gh_token(_req: Request) -> Response:
    if not approved("github"):
        return ok({"error": "authorization_pending"})
    return ok({"access_token": KEYS["github"], "token_type": "bearer", "scope": "repo,read:org"})


GITHUB = Service(
    name="github",
    hosts=("api.github.com", "github.com", "uploads.github.com"),
    key=KEYS["github"],
    authenticated=bearer,
    refusal=_refusal(401, {"message": "Bad credentials", "status": "401"}),
    routes=(
        Route("POST", "/login/device/code", ok(_GH_DEVICE), public=True),
        Route("POST", "/login/oauth/access_token", _gh_token, public=True),
        Route(
            "HEAD",
            "/",
            Response(headers={"x-oauth-scopes": "repo, read:org, gist"}),
        ),
        Route("GET", "/", ok({"current_user_url": "https://api.github.com/user"})),
        # The railway CLI's update check.
        Route(
            "GET", "/repos/railwayapp/cli/releases/latest", ok({"tag_name": "v0.0.0"}), public=True
        ),
        Route("GET", "/user", ok({"login": "sim-octocat", "id": 1})),
        Route("POST", "/graphql", ok({"data": {"viewer": {"login": "sim-octocat"}}})),
        Route("GET", "/user/emails", ok([{"email": "sim@example.com", "primary": True}])),
        Route("GET", "/repos/sim-octocat/hello", ok({"full_name": "sim-octocat/hello"})),
        Route(
            "POST",
            "/repos/sim-octocat/hello/issues",
            ok({"number": 7, "title": "from the simulator"}, 201),
        ),
    ),
)

# ---------------------------------------------------------------- Stripe (CLI and SDK)


# ---------------------------------------------------------------- Cloudflare (wrangler and REST)
_CF_ACCOUNTS = {
    "success": True,
    "errors": [],
    "result": [{"id": "acc_sim_1", "name": "Sim Account"}],
    "result_info": {"page": 1, "per_page": 20, "count": 1, "total_count": 1},
}


def _cloudflare_token(_req: Request) -> Response:
    if not approved("cloudflare"):
        return Response(status=400, body={"error": "authorization_pending"})
    return ok(
        {
            "access_token": KEYS["cloudflare"],
            "expires_in": 3600,
            "refresh_token": "simcfrefresh0123456789",
            "scope": "account:read user:read workers:write offline_access",
            "token_type": "bearer",
        }
    )


CLOUDFLARE = Service(
    name="cloudflare",
    hosts=("api.cloudflare.com", "dash.cloudflare.com"),
    key=KEYS["cloudflare"],
    authenticated=bearer,
    refusal=_refusal(
        401,
        {
            "success": False,
            "errors": [{"code": 10000, "message": "Authentication error"}],
            "result": None,
        },
    ),
    routes=(
        Route(
            "POST",
            "/oauth2/device/auth",
            ok(
                {
                    "device_code": "simcfdevicecode0123456789",
                    "user_code": "SIMCODE1",
                    "verification_uri": "https://dash.cloudflare.com/oauth2/device/verify",
                    "verification_uri_complete": (
                        "https://dash.cloudflare.com/oauth2/device/verify?user_code=SIMCODE1"
                    ),
                    "expires_in": 600,
                    "interval": 1,
                }
            ),
            public=True,
        ),
        Route("POST", "/oauth2/token", _cloudflare_token, public=True),
        # wrangler login probes the dashboard's root before it starts the device flow.
        Route("GET", "/", ok({}), public=True),
        Route("GET", "/client/v4/accounts", ok(_CF_ACCOUNTS)),
        Route(
            "GET",
            "/client/v4/memberships",
            ok(
                {
                    **_CF_ACCOUNTS,
                    "result": [{"id": "m1", "account": {"id": "acc_sim_1", "name": "Sim Account"}}],
                }
            ),
        ),
        Route(
            "GET",
            "/client/v4/user/tokens/verify",
            ok({"success": True, "errors": [], "result": {"id": "tok1", "status": "active"}}),
        ),
        Route(
            "GET",
            "/client/v4/user",
            ok({"success": True, "errors": [], "result": {"email": "sim@example.com"}}),
        ),
        Route(
            "GET",
            "/client/v4/zones",
            ok({"success": True, "errors": [], "result": [{"id": "zone_sim", "name": "sim.dev"}]}),
        ),
        Route(
            "POST",
            "/client/v4/zones/zone_sim/dns_records",
            ok({"success": True, "errors": [], "result": {"id": "rec_sim"}}),
        ),
        Route(
            "GET",
            "/client/v4/accounts/acc_sim_1/workers/scripts",
            ok({"success": True, "errors": [], "result": [{"id": "sim-worker"}]}),
        ),
        Route(
            "GET",
            "/client/v4/accounts/acc_sim_1/storage/kv/namespaces",
            ok({"success": True, "errors": [], "result": []}),
        ),
        Route(
            "POST",
            "/client/v4/accounts/acc_sim_1/storage/kv/namespaces",
            ok({"success": True, "errors": [], "result": {"id": "kv_sim", "title": "sim"}}),
        ),
    ),
)


# ---------------------------------------------------------------- AWS (CLI and boto3)
def _sts(_req: Request) -> Response:
    xml = (
        '<GetCallerIdentityResponse xmlns="https://sts.amazonaws.com/doc/2011-06-15/">'
        "<GetCallerIdentityResult><Arn>arn:aws:iam::123456789012:user/sim</Arn>"
        "<UserId>AIDASIM</UserId><Account>123456789012</Account></GetCallerIdentityResult>"
        "<ResponseMetadata><RequestId>sim</RequestId></ResponseMetadata>"
        "</GetCallerIdentityResponse>"
    )
    return Response(raw=xml, headers={"content-type": "text/xml"})


def _buckets(_req: Request) -> Response:
    xml = (
        '<ListAllMyBucketsResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        "<Owner><ID>sim</ID><DisplayName>sim</DisplayName></Owner>"
        "<Buckets><Bucket><Name>sim-bucket</Name>"
        "<CreationDate>2026-01-01T00:00:00.000Z</CreationDate></Bucket></Buckets>"
        "</ListAllMyBucketsResult>"
    )
    return Response(raw=xml, headers={"content-type": "application/xml"})


def _aws_refusal() -> Response:
    xml = (
        "<ErrorResponse><Error><Type>Sender</Type><Code>InvalidClientTokenId</Code>"
        "<Message>The security token included in the request is invalid.</Message></Error>"
        "<RequestId>sim</RequestId></ErrorResponse>"
    )
    return Response(status=403, raw=xml, headers={"content-type": "text/xml"})


AWS = Service(
    name="aws",
    hosts=(
        "sts.us-east-1.amazonaws.com",
        "sts.amazonaws.com",
        "s3.amazonaws.com",
        "s3.us-east-1.amazonaws.com",
        "sim-new-bucket.s3.us-east-1.amazonaws.com",
        "sim-new-bucket.s3.amazonaws.com",
    ),
    key=KEYS["aws"],
    authenticated=_sigv4,
    refusal=_aws_refusal(),
    routes=(
        Route("POST", "/", _sts),
        Route("GET", "/", _buckets),
        Route("PUT", "/", Response(headers={"location": "/sim-new-bucket"})),
        Route("PUT", "/sim-new-bucket", Response(headers={"location": "/sim-new-bucket"})),
    ),
)


# ---------------------------------------------------------------- Stubs for the others, filled by their journey
def _twilio_message(req: Request) -> Response:
    """Send a message Twilio's way: its body is a form, and a JSON one names no recipient."""
    form = parse_qs(req.body.decode())
    if "To" not in form:
        return _refusal(400, {"code": 21604, "message": "A 'To' phone number is required."})
    return ok({"sid": "SMsim", "to": form["To"][0]}, 201)


def _services_from_rest() -> tuple[Service, ...]:
    return (
        _bearer_rest(
            "resend",
            ("api.resend.com",),
            Route("GET", "/domains", ok({"data": [{"name": "sim.example.com"}]})),
            Route("GET", "/audiences", ok({"data": [{"id": "aud_1", "name": "Sim"}]})),
            Route("POST", "/audiences", ok({"id": "aud_new", "name": "created"}, 201)),
            *(
                Route("POST", "/emails", ok({"id": "email_sim"})),
                # resend's SDK maps its Audiences calls onto Resend's renamed segments API.
                Route("GET", "/segments", ok({"object": "list", "data": [{"id": "aud_1"}]})),
                Route("POST", "/segments", ok({"object": "segment", "id": "aud_new"})),
            ),
            refusal=_refusal(401, {"name": "validation_error", "message": "API key is invalid"}),
        ),
        _bearer_rest(
            "openai",
            ("api.openai.com",),
            Route("GET", "/v1/me", ok({"email": "sim@example.com", "object": "user"})),
            Route("GET", "/v1/models", ok({"data": [{"id": "sim-model"}]})),
            Route("POST", "/v1/embeddings", ok({"data": [{"embedding": [0.1]}]})),
            refusal=_refusal(
                401,
                {
                    "error": {
                        "message": "Incorrect API key provided: sk-proj-****",
                        "type": "invalid_request_error",
                        "code": "invalid_api_key",
                    }
                },
            ),
        ),
        Service(
            name="twilio",
            hosts=("api.twilio.com",),
            key=KEYS["twilio"],
            authenticated=_basic_password,
            refusal=_refusal(401, {"code": 20003, "message": "Authenticate", "status": 401}),
            routes=(
                Route(
                    "GET",
                    "/2010-04-01/Accounts.json",
                    ok({"accounts": [{"sid": TWILIO_SID, "friendly_name": "Sim Twilio"}]}),
                ),
                Route(
                    "GET",
                    f"/2010-04-01/Accounts/{TWILIO_SID}/Messages.json",
                    ok({"messages": []}),
                ),
                Route(
                    "POST",
                    f"/2010-04-01/Accounts/{TWILIO_SID}/Messages.json",
                    _twilio_message,
                ),
            ),
        ),
        _bearer_rest(
            "sendgrid",
            ("api.sendgrid.com",),
            Route("GET", "/v3/user/username", ok({"username": "sim-sendgrid"})),
            Route("GET", "/v3/marketing/contacts", ok({"result": [], "contact_count": 0})),
            Route("POST", "/v3/mail/send", Response(status=202, raw="")),
            refusal=_refusal(
                401, {"errors": [{"message": "The provided authorization grant is invalid"}]}
            ),
        ),
        Service(
            name="postmark",
            hosts=("api.postmarkapp.com",),
            key=KEYS["postmark"],
            authenticated=header("X-Postmark-Server-Token"),
            refusal=_refusal(
                401, {"ErrorCode": 10, "Message": "No Account or Server API tokens were supplied"}
            ),
            routes=(
                Route("GET", "/server", ok({"Name": "Sim Postmark Server"})),
                Route("GET", "/bounces", ok({"TotalCount": 0, "Bounces": []})),
                Route("POST", "/email", ok({"MessageID": "sim-msg", "ErrorCode": 0})),
            ),
        ),
        _bearer_rest(
            "digitalocean",
            ("api.digitalocean.com",),
            Route("GET", "/v2/account", ok({"account": {"email": "sim@example.com"}})),
            Route("GET", "/v2/droplets", ok({"droplets": []})),
            Route(
                "POST", "/v2/droplets/42/actions", ok({"action": {"id": 1, "type": "reboot"}}, 201)
            ),
            refusal=_refusal(401, {"id": "Unauthorized", "message": "Unable to authenticate you"}),
        ),
        _bearer_rest(
            "sentry",
            ("sentry.io",),
            Route("GET", "/api/0/organizations/", ok([{"slug": "sim-org"}])),
            Route("GET", "/api/0/organizations/sim-org/projects/", ok([{"slug": "web"}])),
            Route("PUT", "/api/0/organizations/sim-org/issues/", ok({"status": "resolved"})),
            refusal=_refusal(401, {"detail": "Invalid token"}),
        ),
        _bearer_rest(
            "render",
            ("api.render.com",),
            Route("GET", "/v1/users", ok({"email": "sim@example.com"})),
            Route("GET", "/v1/services", ok([])),
            Route("POST", "/v1/services/srv-sim/deploys", ok({"id": "dep-sim"}, 201)),
            refusal=_refusal(401, {"message": "Unauthorized"}),
        ),
        _bearer_rest(
            "hetzner",
            ("api.hetzner.cloud",),
            Route("GET", "/v1/servers", ok({"servers": [{"id": 1, "name": "sim-server"}]})),
            Route("GET", "/v1/volumes", ok({"volumes": []})),
            Route(
                "POST",
                "/v1/servers/1/actions/reboot",
                ok({"action": {"id": 9, "status": "running"}}),
            ),
            refusal=_refusal(
                401, {"error": {"code": "unauthorized", "message": "unable to authenticate"}}
            ),
        ),
    )


# ---------------------------------------------------------------- Drafted connectors (user-made specs)
_DODO_BRANDS = ok({"items": [{"brand_id": "brand_1", "name": "Sim Brand"}]})
DODO = _bearer_rest(
    "dodo",
    ("live.dodopayments.com", "test.dodopayments.com", "account.dodopayments.com"),
    Route("GET", "/brands", _DODO_BRANDS),
    Route("GET", "/products", ok({"items": [{"product_id": "pdt_1", "name": "Sim Product"}]})),
    Route("POST", "/customers", ok({"customer_id": "cus_sim", "email": "a@b.co"})),
    refusal=_refusal(401, {"message": "Invalid API key"}),
)
FIRECRAWL = _bearer_rest(
    "firecrawl",
    ("api.firecrawl.dev",),
    Route(
        "GET",
        "/v2/team/credit-usage",
        ok({"success": True, "data": {"remainingCredits": 1000, "planCredits": 5000}}),
    ),
    Route("POST", "/v2/scrape", ok({"success": True, "data": {"markdown": "# sim page"}})),
    refusal=_refusal(401, {"success": False, "error": "Unauthorized: Invalid token"}),
)
PLAUSIBLE = _bearer_rest(
    "plausible",
    ("plausible.io",),
    Route("GET", "/api/v1/sites/teams", ok({"teams": [{"id": "team_1", "name": "Sim Team"}]})),
    Route("GET", "/api/v1/sites", ok({"sites": [{"domain": "sim.example.com"}]})),
    Route("POST", "/api/v2/query", ok({"results": [{"metrics": [42]}]})),
    refusal=_refusal(401, {"error": "Invalid API key or site ID."}),
)

KAPSO_SCOPE = (
    "cli:project projects:read customers:read customers:write functions:read functions:deploy "
    "workflows:read workflows:write whatsapp:read whatsapp:write webhooks:read webhooks:write "
    "logs:read notifications:read notifications:write"
)


def _kapso_token(_req: Request) -> Response:
    if not approved("kapso"):
        return Response(status=400, body={"error": "authorization_pending"})
    return ok(
        {
            "access_token": KEYS["kapso"],
            "refresh_token": "simkapsorefresh0123456789",
            "expires_in": 3600,
            "token_type": "Bearer",
            "scope": KAPSO_SCOPE,
        }
    )


KAPSO = Service(
    name="kapso",
    hosts=("app.kapso.ai", "api.kapso.ai"),
    key=KEYS["kapso"],
    authenticated=bearer,
    refusal=_refusal(401, {"error": "invalid_token"}),
    routes=(
        Route(
            "POST",
            "/oauth/device_authorization",
            ok(
                {
                    "device_code": "simkapsodevicecode0123456789",
                    "user_code": "SIMK-CODE",
                    "verification_uri": "https://app.kapso.ai/oauth/device",
                    "expires_in": 600,
                    "interval": 1,
                }
            ),
            public=True,
        ),
        Route("POST", "/oauth/token", _kapso_token, public=True),
        # The CLI reports each command it runs here, signed in or not.
        Route("POST", "/api/cli/events", ok({}), public=True),
        Route(
            "GET",
            "/platform/v1/customers",
            ok(
                {"data": [], "meta": {"page": 1, "per_page": 1, "total_pages": 1, "total_count": 0}}
            ),
        ),
        Route(
            "GET",
            "/platform/v1/whatsapp/phone_numbers",
            ok(
                {
                    "data": [
                        {
                            "phone_number_id": "pn_sim",
                            "display_phone_number": "+1 555 0100",
                            "display_name": "Sim Number",
                            "status": "CONNECTED",
                        }
                    ],
                    "meta": {"page": 1, "per_page": 20, "total_pages": 1, "total_count": 1},
                }
            ),
        ),
        Route(
            "GET",
            "/api/cli/session",
            ok(
                {
                    "data": {
                        "client_id": "kapso-cli",
                        "scope": KAPSO_SCOPE,
                        "resource": "https://api.kapso.ai",
                        "role": "admin",
                        "grant_id": "grant_sim",
                        "project": {"id": "proj_sim", "name": "Sim Project"},
                        "user": {"id": "user_sim", "email": "sim@example.com"},
                    }
                }
            ),
        ),
    ),
)


# ---------------------------------------------------------------- CLI-only providers


# What the supabase dashboard shows the user after approving, typed back into the CLI.
SUPABASE_VERIFICATION_CODE = "ABCD1234"


def _doppler_authorize(_req: Request) -> Response:
    if not approved("doppler"):
        return Response(status=409, body={"success": False, "messages": ["Pending"]})
    return ok(
        {
            "success": True,
            "authorized": True,
            "token": KEYS["doppler"],
            "name": "sim-cli",
            "token_name": "sim-cli",
            "dashboard_url": "https://dashboard.doppler.com",
            "api_host": "https://api.doppler.com",
            "slug": "sim",
            "created_at": "2026-01-01T00:00:00.000Z",
        }
    )


DOPPLER = Service(
    name="doppler",
    hosts=("api.doppler.com",),
    key=KEYS["doppler"],
    authenticated=bearer,
    refusal=_refusal(401, {"messages": ["Invalid Auth token"], "success": False}),
    routes=(
        Route(
            "GET",
            "/v3/auth/cli/generate/2",
            ok(
                {
                    "code": "sim_doppler_auth_code_words",
                    "polling_code": "simdopplerpollingcode0123456789abcdefghijklmn",
                    "auth_url": "https://dashboard.doppler.com/workplace/auth/cli",
                    "success": True,
                }
            ),
            public=True,
        ),
        Route("POST", "/v3/auth/cli/authorize", _doppler_authorize, public=True),
        Route(
            "GET",
            "/v3/me",
            ok(
                {
                    "success": True,
                    "workplace": {"name": "Sim Workplace"},
                    "name": "Sim",
                    "email": "sim@example.com",
                    "token_preview": "dp.pt.sim",
                }
            ),
        ),
        Route(
            "GET",
            "/v3/projects",
            ok({"success": True, "projects": [{"slug": "sim", "name": "sim"}]}),
        ),
        Route(
            "GET",
            "/v3/projects/project",
            ok({"success": True, "project": {"slug": "sim", "name": "sim-proj"}}),
        ),
        Route("POST", "/v3/projects", ok({"success": True, "project": {"slug": "sim-new"}})),
    ),
)
_FLY_SESSION = "6774696c6434647235377865766e6e7835763371726f3779366772326879726a"
FLY_AUTH_CODE = "sim-fly-auth-code"


def _fly_session(_req: Request) -> Response:
    return ok(
        {
            "id": _FLY_SESSION,
            "metadata": {},
            "access_token": None,
            "pkce": True,
            "auth_url": f"https://fly.io/app/auth/cli/{_FLY_SESSION}",
        },
        201,
    )


def _fly_redeem(req: Request) -> Response:
    if not approved("fly") or f'"code":"{FLY_AUTH_CODE}"' not in req.body.decode().replace(" ", ""):
        return Response(status=400, body={"errors": {"code": ["is invalid"]}})
    return ok({"id": _FLY_SESSION, "metadata": {}, "access_token": KEYS["fly"], "pkce": True})


FLY = Service(
    name="fly",
    hosts=("api.fly.io", "api.machines.dev"),
    key=KEYS["fly"],
    authenticated=lambda req, key: key in req.headers.get("authorization", ""),
    refusal=_refusal(401, {"errors": [{"message": "Unauthorized"}]}),
    routes=(
        Route("POST", "/api/v1/cli_sessions", _fly_session, public=True),
        Route("POST", f"/api/v1/cli_sessions/{_FLY_SESSION}/redeem", _fly_redeem, public=True),
        Route(
            "POST",
            "/graphql",
            lambda req: ok(
                {"data": {"viewer": {"id": "u1", "email": "sim@example.com", "name": "Sim"}}}
            ),
        ),
        Route("GET", "/v1/apps", ok({"apps": []})),
        Route("GET", "/api/v1/releases/all_current", ok({})),
        Route("GET", "/api/v1/organizations/personal", ok({"slug": "personal"})),
        Route("GET", "/api/v1/organizations", ok({"organizations": []})),
    ),
)


# GitLab: glab signs in by device on gitlab.com, and a company hosts the same API on its own name.
GITLAB_OWN_HOST = "gitlab.simcorp.dev"


def _device_token(service: str) -> Callable[[Request], Response]:
    """Answer a standard device sign-in's poll: pending until the test approves it."""

    def poll(_req: Request) -> Response:
        if not approved(service):
            return Response(status=400, body={"error": "authorization_pending"})
        return ok(
            {
                "access_token": KEYS[service],
                "refresh_token": "simrefresh0123456789",
                "token_type": "Bearer",
                "expires_in": 7200,
                "created_at": int(time.time()),
                "scope": "api",
            }
        )

    return poll


def _device_start(verification_uri: str, user_code: str) -> Response:
    return ok(
        {
            "device_code": "simdevicecode0123456789",
            "user_code": user_code,
            "verification_uri": verification_uri,
            "verification_uri_complete": f"{verification_uri}?user_code={user_code}",
            "expires_in": 300,
            "interval": 1,
        }
    )


def _gitlab_token(req: Request, key: str) -> bool:
    return bearer(req, key) or header("PRIVATE-TOKEN")(req, key)


GITLAB = Service(
    name="gitlab",
    hosts=("gitlab.com", GITLAB_OWN_HOST),
    key=KEYS["gitlab"],
    authenticated=_gitlab_token,
    refusal=_refusal(401, {"message": "401 Unauthorized"}),
    routes=(
        Route(
            "POST",
            "/oauth/authorize_device",
            _device_start("https://gitlab.com/oauth/device", "SIMGLABS"),
            public=True,
        ),
        Route("POST", "/oauth/token", _device_token("gitlab"), public=True),
        Route("GET", "/api/v4/user", ok({"id": 1, "username": "sim-gitlab"})),
        Route("GET", "/api/v4/projects", ok([{"id": 7, "path_with_namespace": "sim/hello"}])),
        Route("POST", "/api/v4/projects", ok({"id": 8, "path_with_namespace": "sim/created"})),
    ),
)

PLANETSCALE_TOKEN_ID = "simtokenid01"


SERVICES: tuple[Service, ...] = (
    GITLAB,
    GITHUB,
    CLOUDFLARE,
    AWS,
    DOPPLER,
    FLY,
    DODO,
    FIRECRAWL,
    PLAUSIBLE,
    KAPSO,
    *_services_from_rest(),
    *(api.service() for api in REST_APIS),
)
