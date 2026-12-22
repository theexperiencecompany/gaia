"""What each catalog connector is driven with: its key, the account it names, one read and one write."""

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any

from tests.e2e.connectors.provider_sim import (
    GITLAB_OWN_HOST,
    KEYS,
    PLANETSCALE_TOKEN_ID,
    REST_APIS,
    TWILIO_SID,
    RestApi,
)

# The connectors a user drafted, as the founder's dev database holds them (managed_by "connector"),
# and two written for the journeys: plausible-script installs its CLI with a script, and
# gitlab-hosted takes the user's own host.
DRAFTS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "drafted_specs.json").read_text()
)

# A secret the providers never accept, shaped like none of the keys: every field is replaced by it.
BAD_VALUE = "gaia_bad_key_0123456789abcdef"
# Never accepted, and the second half of a two-secret credential: it must never reach any output.
AWS_SECRET = "SIMSECRET0123456789abcdefghijklmnopqrstuv"


@dataclass(frozen=True)
class Case:
    """One connector's journey: what to enter, who the provider says it is, a read and a write."""

    connector_id: str
    service: str
    fields: dict[str, str]
    identity: str
    read: list[str]
    read_expect: str
    write: list[str]
    write_expect: str
    # The request the provider must have received for the write: method and path.
    write_request: tuple[str, str]
    # Fields whose values must never appear in an output (the secrets, not a region or an id).
    secrets: tuple[str, ...] = field(default=())
    # A connector with no write to take: the journey stops after the read.
    reads_only: bool = False
    # Why the journey cannot run against the simulator, when it cannot; the test skips with it.
    not_simulable: str | None = None
    # A connector with no key to enter: its journey is the CLI sign-in, in test_cli_login_journey.
    login_only: bool = False
    # A drafted connector: its key in DRAFTS. The journey seeds its document for the user first.
    draft: str | None = None

    @property
    def label(self) -> str:
        """Return the test id: the draft's name, since its connector id is a uuid."""
        return self.draft or self.connector_id

    @property
    def bad_fields(self) -> dict[str, str]:
        """The same fields with every secret replaced, so the provider answers 401."""
        return {
            name: (BAD_VALUE if value in self.secrets else value)
            for name, value in self.fields.items()
        }


def _token(connector_id: str, service: str, **kw: Any) -> Case:
    return Case(
        connector_id,
        service,
        {"token": KEYS[service]},
        secrets=(KEYS[service],),
        **kw,
    )


def _api_key(connector_id: str, service: str, **kw: Any) -> Case:
    return Case(
        connector_id,
        service,
        {"api_key": KEYS[service]},
        secrets=(KEYS[service],),
        **kw,
    )


_AWS_FIELDS = {
    "access_key_id": KEYS["aws"],
    "secret_access_key": AWS_SECRET,
    "region": "us-east-1",
}
_AWS_SECRETS = (KEYS["aws"], AWS_SECRET)
_ARN = "arn:aws:iam::123456789012:user/sim"

_CASES: list[Case] = [
    _token(
        "github-cli",
        "github",
        identity="sim-octocat",
        read=["api", "repos/sim-octocat/hello"],
        read_expect="sim-octocat/hello",
        write=["api", "-X", "POST", "repos/sim-octocat/hello/issues", "-f", "title=sim"],
        write_expect="from the simulator",
        write_request=("POST", "/repos/sim-octocat/hello/issues"),
    ),
    _token(
        "stripe-cli",
        "stripe",
        identity="acct_sim123",
        read=["get", "/v1/customers"],
        read_expect="cus_sim1",
        write=["post", "/v1/customers", "-d", "name=Sim"],
        write_expect="cus_sim2",
        write_request=("POST", "/v1/customers"),
    ),
    _token(
        "vercel-cli",
        "vercel",
        identity="sim-vercel",
        read=["project", "ls"],
        read_expect="sim-site",
        write=["project", "add", "sim-new"],
        write_expect="sim-new",
        write_request=("POST", "/v1/projects"),
    ),
    _token(
        "wrangler",
        "cloudflare",
        identity="Sim Account",
        read=["kv", "namespace", "list"],
        read_expect="[]",
        write=["kv", "namespace", "create", "sim"],
        write_expect="kv_sim",
        write_request=("POST", "/client/v4/accounts/acc_sim_1/storage/kv/namespaces"),
    ),
    _token(
        "flyctl",
        "fly",
        identity="sim@example.com",
        read=["apps", "list", "--json"],
        read_expect="[]",
        write=[],
        write_expect="",
        write_request=("", ""),
        reads_only=True,
    ),
    _token(
        "supabase-cli",
        "supabase",
        identity="Sim Org",
        read=["projects", "list", "--output", "json"],
        read_expect="sim-db",
        write=["secrets", "set", "SIM=1", "--project-ref", "abcdefghijklmnopqrst", "--yes"],
        write_expect="",
        write_request=("POST", "/v1/projects/abcdefghijklmnopqrst/secrets"),
    ),
    Case(
        "aws-cli",
        "aws",
        _AWS_FIELDS,
        identity=_ARN,
        read=["s3", "ls"],
        read_expect="sim-bucket",
        write=["s3", "mb", "s3://sim-new-bucket"],
        write_expect="sim-new-bucket",
        write_request=("PUT", "/"),
        secrets=_AWS_SECRETS,
    ),
    _token(
        "doppler-cli",
        "doppler",
        identity="Sim Workplace",
        read=["projects", "get", "sim", "--json"],
        read_expect="sim-proj",
        write=["projects", "create", "sim-new"],
        write_expect="sim-new",
        write_request=("POST", "/v3/projects"),
    ),
    _token(
        "railway-cli",
        "railway",
        identity="sim@example.com",
        read=["list", "--json"],
        read_expect="[]",
        write=[],
        write_expect="",
        write_request=("", ""),
        reads_only=True,
    ),
    _token(
        "heroku-cli",
        "heroku",
        identity="sim@example.com",
        read=["apps", "--json"],
        read_expect="sim-app",
        write=["apps:create", "sim-created", "--json"],
        write_expect="sim-created",
        write_request=("POST", "/apps"),
    ),
    _token(
        "gitlab-cli",
        "gitlab",
        identity="sim-gitlab",
        read=["api", "projects"],
        read_expect="sim/hello",
        write=["api", "projects", "-f", "name=created"],
        write_expect="sim/created",
        write_request=("POST", "/api/v4/projects"),
    ),
    Case(
        "planetscale-cli",
        "planetscale",
        {"token_id": PLANETSCALE_TOKEN_ID, "token": KEYS["planetscale"]},
        identity="sim-org",
        read=["database", "list", "--org", "sim-org", "--format", "json"],
        read_expect="sim-db",
        write=["database", "create", "sim-created", "--org", "sim-org", "--format", "json"],
        write_expect="sim-created",
        write_request=("POST", "/v1/organizations/sim-org/databases"),
        secrets=(KEYS["planetscale"],),
    ),
    _token(
        "neon-cli",
        "neon",
        identity="sim@example.com",
        read=["projects", "list", "--output", "json"],
        read_expect="sim-project",
        write=["projects", "create", "--name", "sim", "--output", "json"],
        write_expect="sim-created",
        write_request=("POST", "/api/v2/projects"),
    ),
    _api_key(
        "resend-api",
        "resend",
        identity="sim.example.com",
        read=["GET", "/audiences"],
        read_expect="aud_1",
        write=["POST", "/audiences", "--json", '{"name": "created"}'],
        write_expect="aud_new",
        write_request=("POST", "/audiences"),
    ),
    _api_key(
        "openai-api",
        "openai",
        identity="sim@example.com",
        read=["GET", "/models"],
        read_expect="sim-model",
        write=["POST", "/embeddings", "--json", '{"model": "m", "input": "x"}'],
        write_expect="embedding",
        write_request=("POST", "/v1/embeddings"),
    ),
    _api_key(
        "cloudflare-api",
        "cloudflare",
        identity="Sim Account",
        read=["GET", "/zones"],
        read_expect="zone_sim",
        write=[
            "POST",
            "/zones/zone_sim/dns_records",
            "--json",
            '{"type": "A", "name": "a", "content": "1.1.1.1"}',
        ],
        write_expect="rec_sim",
        write_request=("POST", "/client/v4/zones/zone_sim/dns_records"),
    ),
    Case(
        "twilio-api",
        "twilio",
        {"account_sid": TWILIO_SID, "auth_token": KEYS["twilio"]},
        identity="Sim Twilio",
        read=["GET", f"/2010-04-01/Accounts/{TWILIO_SID}/Messages.json"],
        read_expect="messages",
        write=[
            "POST",
            f"/2010-04-01/Accounts/{TWILIO_SID}/Messages.json",
            "--form",
            "To=+15550001111",
            "--form",
            "Body=Hi there",
        ],
        write_expect="SMsim",
        write_request=("POST", f"/2010-04-01/Accounts/{TWILIO_SID}/Messages.json"),
        secrets=(KEYS["twilio"],),
    ),
    _api_key(
        "sendgrid-api",
        "sendgrid",
        identity="sim-sendgrid",
        read=["GET", "/marketing/contacts"],
        read_expect="contact_count",
        write=[
            "POST",
            "/mail/send",
            "--json",
            '{"personalizations": [{"to": [{"email": "a@b.co"}]}], "from": {"email": "c@d.co"}, '
            '"subject": "s", "content": [{"type": "text/plain", "value": "v"}]}',
        ],
        write_expect="202",
        write_request=("POST", "/v3/mail/send"),
    ),
    Case(
        "postmark-api",
        "postmark",
        {"server_token": KEYS["postmark"]},
        secrets=(KEYS["postmark"],),
        identity="Sim Postmark Server",
        read=["GET", "/bounces", "--query", "count=1", "--query", "offset=0"],
        read_expect="TotalCount",
        write=[
            "POST",
            "/email",
            "--json",
            '{"From": "a@b.co", "To": "c@d.co", "Subject": "s", "HtmlBody": "b"}',
        ],
        write_expect="sim-msg",
        write_request=("POST", "/email"),
    ),
    _api_key(
        "digitalocean-api",
        "digitalocean",
        identity="sim@example.com",
        read=["GET", "/droplets"],
        read_expect="droplets",
        write=["POST", "/droplets/42/actions", "--json", '{"type": "reboot"}'],
        write_expect="reboot",
        write_request=("POST", "/v2/droplets/42/actions"),
    ),
    _api_key(
        "sentry-api",
        "sentry",
        identity="sim-org",
        read=["GET", "/organizations/sim-org/projects/"],
        read_expect="web",
        write=["PUT", "/organizations/sim-org/issues/", "--json", '{"status": "resolved"}'],
        write_expect="resolved",
        write_request=("PUT", "/api/0/organizations/sim-org/issues/"),
    ),
    _api_key(
        "render-api",
        "render",
        identity="sim@example.com",
        read=["GET", "/services"],
        read_expect="[]",
        write=["POST", "/services/srv-sim/deploys", "--json", "{}"],
        write_expect="dep-sim",
        write_request=("POST", "/v1/services/srv-sim/deploys"),
    ),
    _api_key(
        "hetzner-api",
        "hetzner",
        identity="sim-server",
        read=["GET", "/volumes"],
        read_expect="volumes",
        write=["POST", "/servers/1/actions/reboot"],
        write_expect="running",
        write_request=("POST", "/v1/servers/1/actions/reboot"),
    ),
    _token(
        "openai-sdk",
        "openai",
        identity="sim@example.com",
        read=[
            "-c",
            "from openai import OpenAI; print(OpenAI().get('/models', cast_to=str))",
        ],
        read_expect="sim-model",
        write=[
            "-c",
            "from openai import OpenAI; "
            "print(OpenAI().post('/embeddings', body={'model': 'm', 'input': 'x'}, cast_to=str))",
        ],
        write_expect="embedding",
        write_request=("POST", "/v1/embeddings"),
    ),
    _token(
        "stripe-sdk",
        "stripe",
        identity="Sim Co",
        read=[
            "-c",
            "import json, os, stripe; stripe.api_key = os.environ['STRIPE_API_KEY']; "
            "stripe.ca_bundle_path = os.environ.get('SSL_CERT_FILE', stripe.ca_bundle_path); "
            "print(json.dumps(stripe.Customer.list(limit=1).to_dict()))",
        ],
        read_expect="cus_sim1",
        write=[
            "-c",
            "import json, os, stripe; stripe.api_key = os.environ['STRIPE_API_KEY']; "
            "stripe.ca_bundle_path = os.environ.get('SSL_CERT_FILE', stripe.ca_bundle_path); "
            "print(json.dumps(stripe.Customer.create(name='Sim').to_dict()))",
        ],
        write_expect="cus_sim2",
        write_request=("POST", "/v1/customers"),
    ),
    Case(
        "boto3",
        "aws",
        _AWS_FIELDS,
        identity=_ARN,
        read=[
            "-c",
            "import boto3, json; print(json.dumps(boto3.client('s3', region_name='us-east-1')"
            ".list_buckets()['Buckets'], default=str))",
        ],
        read_expect="sim-bucket",
        write=[
            "-c",
            "import boto3; boto3.client('s3', region_name='us-east-1')"
            ".create_bucket(Bucket='sim-new-bucket'); print('created sim-new-bucket')",
        ],
        write_expect="created sim-new-bucket",
        write_request=("PUT", "/"),
        secrets=_AWS_SECRETS,
    ),
    _token(
        "resend-sdk",
        "resend",
        identity="sim.example.com",
        read=[
            "-c",
            "import json, os, resend; resend.api_key = os.environ['RESEND_API_KEY']; "
            "print(json.dumps(resend.Audiences.list()))",
        ],
        read_expect="aud_1",
        write=[
            "-c",
            "import json, os, resend; resend.api_key = os.environ['RESEND_API_KEY']; "
            "print(json.dumps(resend.Audiences.create({'name': 'created'})))",
        ],
        write_expect="aud_new",
        write_request=("POST", "/segments"),
    ),
]

_DRAFTED: list[Case] = [
    Case(
        DRAFTS["dodo"]["integration_id"],
        "dodo",
        {"api_key": KEYS["dodo"], "environment": "test"},
        secrets=(KEYS["dodo"],),
        draft="dodo",
        identity="Sim Brand",
        read=["GET", "/products"],
        read_expect="Sim Product",
        write=["POST", "/customers", "--json", '{"email": "a@b.co", "name": "Sim"}'],
        write_expect="cus_sim",
        write_request=("POST", "/customers"),
    ),
    Case(
        DRAFTS["firecrawl"]["integration_id"],
        "firecrawl",
        {"api_key": KEYS["firecrawl"]},
        secrets=(KEYS["firecrawl"],),
        draft="firecrawl",
        identity="1000",
        read=["GET", "/team/credit-usage"],
        read_expect="remainingCredits",
        write=[
            "POST",
            "/scrape",
            "--json",
            '{"url": "https://example.com", "formats": ["markdown"]}',
        ],
        write_expect="sim page",
        write_request=("POST", "/v2/scrape"),
    ),
    Case(
        DRAFTS["plausible"]["integration_id"],
        "plausible",
        {"api_key": KEYS["plausible"]},
        secrets=(KEYS["plausible"],),
        draft="plausible",
        identity="Sim Team",
        read=["GET", "/api/v1/sites"],
        read_expect="sim.example.com",
        write=[
            "POST",
            "/api/v2/query",
            "--json",
            '{"site_id": "sim.example.com", "metrics": ["visitors"], "date_range": "7d"}',
        ],
        write_expect="42",
        write_request=("POST", "/api/v2/query"),
    ),
    Case(
        DRAFTS["plausible-script"]["integration_id"],
        "plausible",
        {"api_key": KEYS["plausible"]},
        secrets=(KEYS["plausible"],),
        draft="plausible-script",
        identity="Sim Team",
        read=["sites"],
        read_expect="sim.example.com",
        write=[
            "query",
            '{"site_id": "sim.example.com", "metrics": ["visitors"], "date_range": "7d"}',
        ],
        write_expect="42",
        write_request=("POST", "/api/v2/query"),
    ),
    Case(
        DRAFTS["gitlab-hosted"]["integration_id"],
        "gitlab",
        {"host": GITLAB_OWN_HOST, "token": KEYS["gitlab"]},
        secrets=(KEYS["gitlab"],),
        draft="gitlab-hosted",
        identity="sim-gitlab",
        read=["GET", "/projects"],
        read_expect="sim/hello",
        write=["POST", "/projects", "--json", '{"name": "created"}'],
        write_expect="sim/created",
        write_request=("POST", "/api/v4/projects"),
    ),
    Case(
        DRAFTS["kapso"]["integration_id"],
        "kapso",
        {},
        draft="kapso",
        identity="sim@example.com",
        read=["whatsapp", "numbers", "list", "--output", "json"],
        read_expect="Sim Number",
        write=[],
        write_expect="",
        write_request=("", ""),
        reads_only=True,
        login_only=True,
    ),
]


def _rest_case(api: RestApi) -> Case:
    method, path, args = api.write or ("", "", [])
    return Case(
        f"{api.id}-api",
        api.id,
        {**api.fields, api.key_field: api.key, **api.second_secret},
        identity=api.identity or "your account",
        read=["GET", api.read],
        read_expect=api.read_answer,
        write=[method, path, *args],
        write_expect=api.write_answer,
        write_request=(method, f"{api.base}{path}"),
        secrets=(api.key, *api.second_secret.values()),
        reads_only=api.write is None,
    )


CASES: dict[str, Case] = {
    case.connector_id: case for case in [*_CASES, *map(_rest_case, REST_APIS), *_DRAFTED]
}
