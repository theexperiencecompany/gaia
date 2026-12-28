"""Per catalog connector: where a real key comes from, one read journey, and a safe write journey.

A write journey exists only where the provider has a sandbox the run can litter and clean:
a throwaway Resend audience, a Stripe test-mode customer, an empty S3 bucket. Nothing
ever writes to the developer's GitHub.
"""

from dataclasses import dataclass, field
import os
import subprocess

from scripts.connectors.stages import WriteJourney

_AWS_REGION = "us-east-1"
_STRIPE_TEST_EMAIL = "gaia-conformance@example.com"


@dataclass(frozen=True)
class Journey:
    # Env vars a real key is read from, first set wins; "gh auth token" for the GitHub CLI.
    key_env: tuple[str, ...] = ()
    key_command: tuple[str, ...] = ()
    read: list[str] = field(default_factory=list)
    read_expect: str = ""
    write: WriteJourney | None = None
    # Why a real key would not pass today, when the team's known key is known to be dead.
    known_dead_key: str | None = None
    # A provider that checks a key's shape before the key answers a shapeless one differently;
    # a revoked key keeps its shape, so the bad-key stage uses one shaped like the real thing.
    bad_key: str | None = None


def real_key(journey: Journey) -> tuple[str | None, str]:
    """Return the real key and where it came from, or None and the env names it was looked up in."""
    for name in journey.key_env:
        if value := os.environ.get(name):
            return value, name
    if journey.key_command:
        env = {k: v for k, v in os.environ.items() if k != "GH_TOKEN"}
        ran = subprocess.run(
            list(journey.key_command), capture_output=True, text=True, check=False, env=env
        )
        if ran.returncode == 0 and ran.stdout.strip():
            return ran.stdout.strip(), " ".join(journey.key_command)
    return None, " / ".join(journey.key_env) or " ".join(journey.key_command)


_S3_WRITE_CLI = WriteJourney(
    create=["s3api", "create-bucket", "--bucket", "{name}", "--region", _AWS_REGION],
    cleanup=["s3api", "delete-bucket", "--bucket", "{name}", "--region", _AWS_REGION],
    gone=["s3api", "list-buckets", "--output", "json", "--region", _AWS_REGION],
)

JOURNEYS: dict[str, Journey] = {
    "github-cli": Journey(
        key_env=("GITHUB_CONFORMANCE_TOKEN",),
        key_command=("gh", "auth", "token"),
        read=["repo", "list", "--limit", "1", "--json", "name"],
        read_expect='"name"',
    ),
    "resend-api": Journey(
        key_env=("RESEND_API_KEY",),
        read=["GET", "/domains"],
        read_expect='"data"',
        write=WriteJourney(
            create=["POST", "/audiences", "--json", '{"name": "{name}"}'],
            id_path="id",
            cleanup=["DELETE", "/audiences/{id}"],
            gone=["GET", "/audiences"],
        ),
    ),
    "cloudflare-api": Journey(
        key_env=("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_AI_API_TOKEN"),
        read=["GET", "/user/tokens/verify"],
        read_expect='"active"',
    ),
    "openai-api": Journey(
        key_env=("OPENAI_API_KEY",),
        read=["GET", "/models"],
        read_expect='"data"',
        known_dead_key="the team's OPENAI_API_KEY is expired",
    ),
    "aws-cli": Journey(
        key_env=("AWS_CONFORMANCE_KEY",),
        read=["s3api", "list-buckets", "--output", "json", "--region", _AWS_REGION],
        read_expect='"Buckets"',
        write=_S3_WRITE_CLI,
    ),
    "flyctl": Journey(key_env=("FLY_API_TOKEN",), read=["apps", "list", "--json"], read_expect="["),
    "doppler-cli": Journey(
        key_env=("DOPPLER_TOKEN",), read=["projects", "--json"], read_expect="["
    ),
    "netlify-cli": Journey(
        key_env=("NETLIFY_AUTH_TOKEN",), read=["sites:list", "--json"], read_expect="["
    ),
    "twilio-api": Journey(
        key_env=("TWILIO_CONFORMANCE_KEY",),
        read=["GET", "/2010-04-01/Accounts.json"],
        read_expect='"accounts"',
    ),
    "sendgrid-api": Journey(
        key_env=("SENDGRID_API_KEY",),
        read=["GET", "/scopes"],
        read_expect='"scopes"',
        bad_key=f"SG.{'a' * 22}.{'b' * 43}",
    ),
    "postmark-api": Journey(
        key_env=("POSTMARK_SERVER_TOKEN",), read=["GET", "/server"], read_expect='"Name"'
    ),
    "digitalocean-api": Journey(
        key_env=("DIGITALOCEAN_TOKEN",), read=["GET", "/account"], read_expect='"account"'
    ),
    "sentry-api": Journey(
        key_env=("SENTRY_AUTH_TOKEN",), read=["GET", "/organizations/"], read_expect="["
    ),
    "render-api": Journey(key_env=("RENDER_API_KEY",), read=["GET", "/owners"], read_expect="["),
    "hetzner-api": Journey(
        key_env=("HCLOUD_TOKEN",), read=["GET", "/servers"], read_expect='"servers"'
    ),
}
