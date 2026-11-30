"""What each catalog connector is driven with: its key, the account it names, one read and one write."""

from dataclasses import dataclass, field

from tests.e2e.connectors.provider_sim import KEYS, TWILIO_SID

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

    @property
    def bad_fields(self) -> dict[str, str]:
        """The same fields with every secret replaced, so the provider answers 401."""
        return {
            name: (BAD_VALUE if value in self.secrets else value)
            for name, value in self.fields.items()
        }


def _token(connector_id: str, service: str, **kw: object) -> Case:
    return Case(
        connector_id,
        service,
        {"token": KEYS[service]},
        secrets=(KEYS[service],),
        **kw,  # type: ignore[arg-type]
    )


def _api_key(connector_id: str, service: str, **kw: object) -> Case:
    return Case(
        connector_id,
        service,
        {"api_key": KEYS[service]},
        secrets=(KEYS[service],),
        **kw,  # type: ignore[arg-type]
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
    _api_key(
        "resend",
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
        "twilio",
        "twilio",
        {"account_sid": TWILIO_SID, "auth_token": KEYS["twilio"]},
        identity="Sim Twilio",
        read=["GET", f"/2010-04-01/Accounts/{TWILIO_SID}/Messages.json"],
        read_expect="messages",
        write=[],
        write_expect="",
        write_request=("", ""),
        secrets=(KEYS["twilio"],),
        reads_only=True,
    ),
    _api_key(
        "sendgrid",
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
        "postmark",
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
        "digitalocean",
        "digitalocean",
        identity="sim@example.com",
        read=["GET", "/droplets"],
        read_expect="droplets",
        write=["POST", "/droplets/42/actions", "--json", '{"type": "reboot"}'],
        write_expect="reboot",
        write_request=("POST", "/v2/droplets/42/actions"),
    ),
    _api_key(
        "sentry",
        "sentry",
        identity="sim-org",
        read=["GET", "/organizations/sim-org/projects/"],
        read_expect="web",
        write=["PUT", "/organizations/sim-org/issues/", "--json", '{"status": "resolved"}'],
        write_expect="resolved",
        write_request=("PUT", "/api/0/organizations/sim-org/issues/"),
    ),
    _api_key(
        "render",
        "render",
        identity="sim@example.com",
        read=["GET", "/services"],
        read_expect="[]",
        write=["POST", "/services/srv-sim/deploys", "--json", "{}"],
        write_expect="dep-sim",
        write_request=("POST", "/v1/services/srv-sim/deploys"),
    ),
    _api_key(
        "hetzner-cloud",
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

CASES: dict[str, Case] = {case.connector_id: case for case in _CASES}
