"""The REST providers with nothing special to them: how each takes its key, who it says that is, one read and one write.

A row is written from the provider's own documentation, never from GAIA's connector for it, so a
wrong header or path in the connector meets a 401 or a 404 here as it would there. One row makes
both the simulated service and the journey the tests drive through it.
"""

from dataclasses import dataclass, field
import re

from sim import Check, Json, Response, Route, Service, basic, bearer, every, header, ok

ACCOUNT_EMAIL = "sim@example.com"


@dataclass(frozen=True)
class RestApi:
    id: str
    host: str
    # The path every call is under, which the connector's base URL already holds.
    base: str
    sign_in: Check
    # The call that proves the key, and what it answers.
    verify: tuple[str, Json]
    # Who the provider says the key belongs to; None when that answer names no one.
    identity: str | None
    read: str
    # Method, path and the args carrying the body; None for an API the connector only reads.
    write: tuple[str, str, list[str]] | None
    # What the user types besides the key.
    fields: dict[str, str] = field(default_factory=dict)
    key_field: str = "api_key"
    # A second secret the user types, checked by sign_in.
    second_secret: dict[str, str] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"sim_{self.id.replace('-', '')}_0123456789abcdef"

    @property
    def read_answer(self) -> str:
        return f"{self.id}-was-read"

    @property
    def write_answer(self) -> str:
        return f"{self.id}-was-written"

    def service(self) -> Service:
        """Build the simulated provider: its verify, its read and its write, behind its key."""
        verify_path, verified = self.verify
        routes = [
            self._route("GET", verify_path, verified),
            self._route("GET", self.read, {"data": [{"id": self.read_answer}]}),
        ]
        if self.write is not None:
            method, path, _ = self.write
            routes.append(self._route(method, path, {"id": self.write_answer}))
        return Service(
            name=self.id,
            hosts=(self.host,),
            key=self.key,
            authenticated=self.sign_in,
            refusal=Response(401, {"error": {"message": "Unauthorized"}}),
            routes=tuple(routes),
        )

    def _route(self, method: str, path: str, answer: Json) -> Route:
        return Route(method, re.escape(f"{self.base}{path}"), ok(answer))


def _body(text: str) -> list[str]:
    return ["--json", text]


_ME = {"email": ACCOUNT_EMAIL}
_DATADOG_APP_KEY = "sim_datadogapp_0123456789abcdef"

REST_APIS: tuple[RestApi, ...] = (
    RestApi(
        "attio",
        "api.attio.com",
        "/v2",
        bearer,
        ("/workspace_members", {"data": [{"email_address": ACCOUNT_EMAIL}]}),
        None,
        "/notes",
        ("POST", "/objects/people/records/query", _body('{"limit": 1}')),
    ),
    RestApi(
        "pipedrive",
        "api.pipedrive.com",
        "",
        header("x-api-token"),
        ("/v1/users/me", {"success": True, "data": {"company_name": "Sim Sales"}}),
        "Sim Sales",
        "/api/v2/deals",
        ("POST", "/api/v2/deals", _body('{"title": "Sim deal"}')),
    ),
    RestApi(
        "close",
        "api.close.com",
        "/api/v1",
        basic("{key}", ""),
        ("/me/", _ME),
        ACCOUNT_EMAIL,
        "/lead/",
        ("POST", "/lead/", _body('{"name": "Sim"}')),
    ),
    RestApi(
        "intercom",
        "api.intercom.io",
        "",
        bearer,
        ("/me", {"type": "admin", "app": {"name": "Sim Support"}}),
        "Sim Support",
        "/conversations",
        ("POST", "/conversations/7/reply", _body('{"type": "admin", "body": "Hi"}')),
    ),
    RestApi(
        "zendesk",
        "simcorp.zendesk.com",
        "/api/v2",
        basic(f"{ACCOUNT_EMAIL}/token", "{key}"),
        ("/tickets/recent.json", {"tickets": []}),
        None,
        "/search.json",
        ("PUT", "/tickets/7.json", _body('{"ticket": {"status": "solved"}}')),
        fields={"subdomain": "simcorp", "email": ACCOUNT_EMAIL},
        key_field="api_token",
    ),
    RestApi(
        "freshdesk",
        "simcorp.freshdesk.com",
        "/api/v2",
        basic("{key}", "X"),
        ("/agents/me", {"id": 1, "contact": _ME}),
        ACCOUNT_EMAIL,
        "/tickets",
        ("POST", "/tickets/7/notes", _body('{"body": "Sim", "private": true}')),
        fields={"subdomain": "simcorp"},
    ),
    RestApi(
        "hunter",
        "api.hunter.io",
        "/v2",
        header("x-api-key"),
        ("/account", {"data": _ME}),
        ACCOUNT_EMAIL,
        "/leads",
        ("POST", "/leads", _body('{"email": "lead@example.com"}')),
    ),
    RestApi(
        "instantly",
        "api.instantly.ai",
        "/api/v2",
        bearer,
        ("/workspaces/current", {"id": "ws_1", "name": "Sim Outreach"}),
        "Sim Outreach",
        "/campaigns",
        ("POST", "/campaigns/c1/pause", []),
    ),
    RestApi(
        "mercury",
        "api.mercury.com",
        "/api/v1",
        bearer,
        ("/organization", {"organization": {"legalBusinessName": "Sim Inc"}}),
        "Sim Inc",
        "/accounts",
        None,
    ),
    RestApi(
        "brex",
        "api.brex.com",
        "",
        bearer,
        ("/v2/users/me", _ME),
        ACCOUNT_EMAIL,
        "/v2/accounts/cash",
        None,
    ),
    RestApi(
        "wise",
        "api.wise.com",
        "",
        bearer,
        ("/v1/me", {"id": 1, "name": "Sim Person"}),
        "Sim Person",
        "/v2/profiles",
        None,
    ),
    RestApi(
        "lemon-squeezy",
        "api.lemonsqueezy.com",
        "/v1",
        bearer,
        ("/users/me", {"data": {"type": "users", "attributes": _ME}}),
        ACCOUNT_EMAIL,
        "/orders",
        (
            "POST",
            "/discounts",
            [
                *_body('{"data": {"type": "discounts"}}'),
                "--header",
                "Content-Type:application/vnd.api+json",
            ],
        ),
    ),
    RestApi(
        "paddle",
        "api.paddle.com",
        "",
        bearer,
        ("/products", {"data": []}),
        None,
        "/subscriptions",
        (
            "POST",
            "/subscriptions/sub_1/cancel",
            _body('{"effective_from": "next_billing_period"}'),
        ),
    ),
    RestApi(
        "revenuecat",
        "api.revenuecat.com",
        "/v2",
        bearer,
        ("/projects", {"items": [{"id": "proj1", "name": "Sim App"}]}),
        "Sim App",
        "/projects/proj1/metrics/overview",
        ("POST", "/projects/proj1/products", _body('{"store_identifier": "sim"}')),
    ),
    RestApi(
        "gumroad",
        "api.gumroad.com",
        "/v2",
        bearer,
        ("/user", {"success": True, "user": _ME}),
        ACCOUNT_EMAIL,
        "/sales",
        ("PUT", "/sales/s1/refund", []),
    ),
    RestApi(
        "ynab",
        "api.ynab.com",
        "/v1",
        bearer,
        ("/plans", {"data": {"plans": [{"id": "p1", "name": "Sim Plan"}]}}),
        "Sim Plan",
        "/plans/p1/accounts",
        ("POST", "/plans/p1/transactions", _body('{"transaction": {"amount": -1000}}')),
    ),
    RestApi(
        "mailchimp",
        "us19.api.mailchimp.com",
        "/3.0",
        basic("gaia", "{key}"),
        ("/", {"account_name": "Sim List"}),
        "Sim List",
        "/lists",
        ("POST", "/lists/l1/members", _body('{"email_address": "a@b.co", "status": "subscribed"}')),
        fields={"data_center": "us19"},
    ),
    RestApi(
        "kit",
        "api.kit.com",
        "/v4",
        header("x-kit-api-key"),
        ("/account", {"account": {"name": "Sim Creator"}}),
        "Sim Creator",
        "/subscribers",
        ("POST", "/subscribers", _body('{"email_address": "a@b.co"}')),
    ),
    RestApi(
        "beehiiv",
        "api.beehiiv.com",
        "/v2",
        bearer,
        ("/publications", {"data": [{"id": "pub_1", "name": "Sim Letter"}]}),
        "Sim Letter",
        "/publications/pub_1/posts",
        ("POST", "/publications/pub_1/subscriptions", _body('{"email": "a@b.co"}')),
    ),
    RestApi(
        "brevo",
        "api.brevo.com",
        "/v3",
        header("api-key"),
        ("/account", _ME),
        ACCOUNT_EMAIL,
        "/contacts",
        ("POST", "/contacts", _body('{"email": "a@b.co"}')),
    ),
    RestApi(
        "loops",
        "app.loops.so",
        "/api/v1",
        bearer,
        ("/api-key", {"success": True, "teamName": "Sim Team"}),
        "Sim Team",
        "/lists",
        ("POST", "/contacts/create", _body('{"email": "a@b.co"}')),
    ),
    RestApi(
        "webflow",
        "api.webflow.com",
        "/v2",
        bearer,
        ("/sites", {"sites": [{"id": "s1", "displayName": "Sim Site"}]}),
        "Sim Site",
        "/sites/s1/collections",
        ("POST", "/collections/c1/items", _body('{"fieldData": {"name": "Sim"}}')),
    ),
    RestApi(
        "typeform",
        "api.typeform.com",
        "",
        bearer,
        ("/me", _ME),
        ACCOUNT_EMAIL,
        "/forms",
        ("POST", "/forms", _body('{"title": "Sim"}')),
    ),
    RestApi(
        "tally",
        "api.tally.so",
        "",
        bearer,
        ("/users/me", _ME),
        ACCOUNT_EMAIL,
        "/forms",
        None,
    ),
    RestApi(
        "toggl",
        "api.track.toggl.com",
        "/api/v9",
        basic("{key}", "api_token"),
        ("/me", {**_ME, "default_workspace_id": 1}),
        ACCOUNT_EMAIL,
        "/me/time_entries",
        ("PATCH", "/workspaces/1/time_entries/2/stop", []),
    ),
    RestApi(
        "harvest",
        "api.harvestapp.com",
        "/v2",
        every(bearer, header("harvest-account-id", "1234567")),
        ("/users/me", _ME),
        ACCOUNT_EMAIL,
        "/time_entries",
        ("POST", "/time_entries", _body('{"project_id": 1, "task_id": 2, "hours": 1}')),
        fields={"account_id": "1234567"},
    ),
    RestApi(
        "clockify",
        "api.clockify.me",
        "/api/v1",
        header("x-api-key"),
        ("/user", {**_ME, "activeWorkspace": "w1"}),
        ACCOUNT_EMAIL,
        "/workspaces/w1/projects",
        ("POST", "/workspaces/w1/time-entries", _body('{"start": "2026-01-01T09:00:00Z"}')),
    ),
    RestApi(
        "readwise",
        "readwise.io",
        "/api",
        header("authorization", "Token {key}"),
        ("/v2/highlights/", {"results": []}),
        None,
        "/v3/list/",
        ("POST", "/v3/save/", _body('{"url": "https://example.com"}')),
    ),
    RestApi(
        "raindrop",
        "api.raindrop.io",
        "/rest/v1",
        bearer,
        ("/user", {"result": True, "user": _ME}),
        ACCOUNT_EMAIL,
        "/raindrops/0",
        ("POST", "/raindrop", _body('{"link": "https://example.com"}')),
    ),
    RestApi(
        "fathom",
        "api.fathom.ai",
        "/external/v1",
        header("x-api-key"),
        ("/meetings", {"items": []}),
        None,
        "/teams",
        None,
    ),
    RestApi(
        "figma",
        "api.figma.com",
        "/v1",
        header("x-figma-token"),
        ("/me", _ME),
        ACCOUNT_EMAIL,
        "/files/k1/comments",
        ("POST", "/files/k1/comments", _body('{"message": "Sim"}')),
    ),
    RestApi(
        "coda",
        "coda.io",
        "/apis/v1",
        bearer,
        ("/whoami", {"loginId": ACCOUNT_EMAIL}),
        ACCOUNT_EMAIL,
        "/docs",
        ("POST", "/docs/d1/tables/t1/rows", _body('{"rows": []}')),
    ),
    RestApi(
        "shortcut",
        "api.app.shortcut.com",
        "/api/v3",
        header("shortcut-token"),
        ("/member", {"id": "m1", "name": "Sim Member"}),
        "Sim Member",
        "/epics",
        ("PUT", "/stories/7", _body('{"name": "Sim"}')),
    ),
    RestApi(
        "circleci",
        "circleci.com",
        "/api/v2",
        header("circle-token"),
        ("/me", {"login": "sim-dev"}),
        "sim-dev",
        "/me/collaborations",
        ("POST", "/workflow/w1/rerun", _body('{"from_failed": true}')),
    ),
    RestApi(
        "netlify",
        "api.netlify.com",
        "/api/v1",
        bearer,
        ("/user", _ME),
        ACCOUNT_EMAIL,
        "/sites",
        ("POST", "/sites/s1/builds", _body("{}")),
    ),
    RestApi(
        "pagerduty",
        "api.pagerduty.com",
        "",
        header("authorization", "Token token={key}"),
        ("/abilities", {"abilities": ["teams"]}),
        None,
        "/incidents",
        (
            "PUT",
            "/incidents/P1",
            [
                *_body('{"incident": {"type": "incident_reference", "status": "acknowledged"}}'),
                "--header",
                f"From:{ACCOUNT_EMAIL}",
            ],
        ),
    ),
    RestApi(
        "datadog",
        "api.datadoghq.com",
        "/api",
        every(header("dd-api-key"), header("dd-application-key", _DATADOG_APP_KEY)),
        ("/v2/current_user", {"data": {"attributes": _ME}}),
        ACCOUNT_EMAIL,
        "/v1/monitor",
        ("POST", "/v1/monitor/7/mute", []),
        fields={"host": "api.datadoghq.com"},
        second_secret={"application_key": _DATADOG_APP_KEY},
    ),
    RestApi(
        "better-stack",
        "uptime.betterstack.com",
        "/api",
        bearer,
        ("/v2/monitors", {"data": []}),
        None,
        "/v3/incidents",
        ("POST", "/v3/incidents/7/acknowledge", _body("{}")),
    ),
    RestApi(
        "uptimerobot",
        "api.uptimerobot.com",
        "/v3",
        bearer,
        ("/user/me", _ME),
        ACCOUNT_EMAIL,
        "/monitors",
        ("POST", "/monitors/7/pause", []),
    ),
    RestApi(
        "tailscale",
        "api.tailscale.com",
        "/api/v2",
        bearer,
        ("/tailnet/-/devices", {"devices": []}),
        None,
        "/tailnet/-/users",
        ("POST", "/device/d1/authorized", _body('{"authorized": true}')),
    ),
    RestApi(
        "replicate",
        "api.replicate.com",
        "/v1",
        bearer,
        ("/account", {"type": "user", "username": "sim-user"}),
        "sim-user",
        "/predictions",
        ("POST", "/predictions/p1/cancel", _body("{}")),
    ),
    RestApi(
        "hugging-face",
        "huggingface.co",
        "/api",
        bearer,
        ("/whoami-v2", {"type": "user", "name": "sim-user"}),
        "sim-user",
        "/models",
        ("POST", "/repos/create", _body('{"name": "sim", "type": "model"}')),
    ),
)
