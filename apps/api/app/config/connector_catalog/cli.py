"""Catalog connectors that run a provider's own CLI, pinned per CPU and checksummed."""

from app.config.connector_catalog.aws import AWS_ACCESS_KEY
from app.config.connector_catalog.row import CatalogRow, actions, env_key

_GH_VERSION = "2.106.0"
# From the release's gh_2.106.0_checksums.txt.
_GH_SHA256 = {
    "amd64": "a476449fa9625413c54a3734eded62e9e480e49f421ff08e7f3b3879c059a033",
    "arm64": "5e8a0c51e1a8345f36bd0b8bb88604b6a5388df16f3ab3e3b9b6d794fa223a67",
}
# Release assets that name amd64 by its uname.
_X86_64 = {"amd64": "x86_64", "arm64": "arm64"}

_GLAB_VERSION = "1.140.0"
# From the release's checksums.txt.
_GLAB_SHA256 = {
    "amd64": "122d79b077a23cebe169e9fc529b2fb94dcb7591babf9dfd6ece0ef32ef12b3c",
    "arm64": "1ba946e3599f9a32ffde4726c11aa9a24e7640ae80c6933a03e754e5600767b5",
}
# It reports every command to gitlab.com with the user's token, and looks for its own updates there.
_GLAB_QUIET = {"GLAB_SEND_TELEMETRY": "false", "GLAB_CHECK_UPDATE": "false"}

_STRIPE_VERSION = "1.55.15"
# From the release's stripe-linux-checksums.txt.
_STRIPE_SHA256 = {
    "amd64": "c9210819dfd19b5e077a0617af7a6eaffd8fb7295477f764d84eeee39f4e7e45",
    "arm64": "cf7bbda1ae637f8f8b1ed2fa80ede7694a5bd8f85c8847cb39a4c59990fba16c",
}

_FLYCTL_VERSION = "0.5.19"
# From the release's flyctl_0.5.19_checksums.txt.
_FLYCTL_SHA256 = {
    "amd64": "403d14a46d495d112c98dcf42aacd397833f5e471eb2b6c6f42cde4bbca45a0a",
    "arm64": "461d00c87ae9f28c5644b86317798b6d5ca48b40757e00ceb1d176bdc1d9e129",
}

_SUPABASE_VERSION = "3.4.0"
# From the release's checksums.txt.
_SUPABASE_SHA256 = {
    "amd64": "d82f8fc8a1611c45b9422b10378f61df614325f7e25624acda3704544513d6ac",
    "arm64": "35f211ede3b4b6ae479cb6aaf6f323dbf56f7268dab503cf4f549b2973580402",
}

_DOPPLER_VERSION = "3.77.1"
# From the release's checksums.txt.
_DOPPLER_SHA256 = {
    "amd64": "001f89a42629f9cb827cd86683c4c2dbf87c6299a8d6130643b98044bf5ed80a",
    "arm64": "a7f4be5b30295921dfe1cdc34f905cd017210ec3264a47d46e315ab09cb03e1c",
}

_RAILWAY_VERSION = "5.77.0"
# No checksums file in the release: shasum of each asset, equal to GitHub's asset digest.
_RAILWAY_SHA256 = {
    "amd64": "65d52da2650171a3bf0c752e3eb6f533a948b0aaf7475f48f1cb26c8c6c5fed9",
    "arm64": "327059a9b1ab79b98053a7e89cf97954166064296646021f1d04b9e45b701a7b",
}
_RAILWAY_TARGET = {"amd64": "x86_64", "arm64": "aarch64"}

_VERCEL_VERSION = "68.0.0"
_WRANGLER_VERSION = "4.169.0"
_HEROKU_VERSION = "11.15.0"
_HEROKU_BUILD = "90f1456"
# From https://cli-assets.heroku.com/channels/stable/heroku-linux-<x64|arm64>-buildmanifest.
# The standalone build, not npm's: npm needs more memory than a small runner has.
_HEROKU_SHA256 = {
    ("amd64", "x64"): "e0e1ad5f62e18a97052a23203e8938d4a97f01deacf5040fad484cf8018d2236",
    ("arm64", "arm64"): "72fb2beb44f2b09e2da23ef921fe2882a8b6cf3e2232e6b4a9c902a20d07d3f1",
}
_AWSCLI_VERSION = "1.46.3"

CLI_CONNECTORS: list[CatalogRow] = [
    CatalogRow(
        id="github-cli",
        name="GitHub CLI",
        spec={
            "kind": "cli",
            "provider_domain": "github.com",
            "capability": "Read and manage your GitHub repositories, pull requests and Actions",
            "command": "gh",
            "install": [
                {
                    "manager": "binary",
                    "name": "gh",
                    "version": _GH_VERSION,
                    "arch": arch,
                    "url": (
                        f"https://github.com/cli/cli/releases/download/v{_GH_VERSION}/"
                        f"gh_{_GH_VERSION}_linux_{arch}.tar.gz"
                    ),
                    "sha256": sha256,
                    "archive_member": f"gh_{_GH_VERSION}_linux_{arch}/bin/gh",
                }
                for arch, sha256 in _GH_SHA256.items()
            ],
            "auth": [
                {
                    "kind": "cli_login",
                    # No keyring in a runner: --insecure-storage puts the token in hosts.yml.
                    "args": [
                        "auth",
                        "login",
                        "--web",
                        "--hostname",
                        "github.com",
                        "--git-protocol",
                        "https",
                        "--skip-ssh-key",
                        "--insecure-storage",
                        "--clipboard=false",
                    ],
                    "url_pattern": r"Open this URL to continue in your web browser: (https://\S+)",
                    "code_pattern": r"one-time code: ([A-Z0-9]{4}-[A-Z0-9]{4})",
                    "captures": ["~/.config/gh"],
                },
                env_key("GH_TOKEN", "personal access token", "https://github.com/settings/tokens"),
            ],
            "usage": {
                "json_flag": "--json",
                "guidance": (
                    "Pass --repo OWNER/REPO on every repo-scoped command: there is no checkout. "
                    "list/view commands take --json FIELDS (run with --json alone to see the "
                    'fields). `api` reaches any REST path, e.g. ["api", "repos/OWNER/REPO"].'
                ),
            },
            "risk": {
                "read_commands": [
                    "api",
                    "auth status",
                    "search",
                    "status",
                    "repo list",
                    "repo view",
                    "issue list",
                    "issue view",
                    "issue status",
                    "pr list",
                    "pr view",
                    "pr diff",
                    "pr checks",
                    "pr status",
                    "run list",
                    "run view",
                    "workflow list",
                    "workflow view",
                    "release list",
                    "release view",
                    "gist list",
                    "gist view",
                    "label list",
                    "org list",
                    "cache list",
                    "variable list",
                    "secret list",
                ],
                "write_flags": ["-X", "--method", "-f", "-F", "--field", "--raw-field", "--input"],
            },
            "allowed_hosts": ["api.github.com", "github.com", "uploads.github.com"],
            "actions": actions(
                ("Repositories", "repo list"),
                ("Issues", "issue list"),
                ("Pull requests", "pr list"),
                ("Workflow runs", "run list"),
                ("Releases", "release list"),
                ("Search GitHub", "search"),
                ("Anything in your account", "api"),
                ("Create an issue", "issue create"),
                ("Open a pull request", "pr create"),
                ("Merge a pull request", "pr merge"),
                ("Comment on an issue", "issue comment"),
                ("Re-run a workflow", "run rerun"),
                ("Create a repository", "repo create"),
            ),
            "verify": {"args": ["api", "user"], "identity": {"json_path": "login"}},
        },
    ),
    CatalogRow(
        id="flyctl",
        name="Fly.io CLI",
        spec={
            "kind": "cli",
            "provider_domain": "fly.io",
            "capability": "Check and manage your Fly.io apps, machines, releases and logs",
            "command": "flyctl",
            "install": [
                {
                    "manager": "binary",
                    "name": "flyctl",
                    "version": _FLYCTL_VERSION,
                    "arch": arch,
                    "url": (
                        f"https://github.com/superfly/flyctl/releases/download/v{_FLYCTL_VERSION}/"
                        f"flyctl_{_FLYCTL_VERSION}_Linux_{_X86_64[arch]}.tar.gz"
                    ),
                    "sha256": sha256,
                    "archive_member": "flyctl",
                }
                for arch, sha256 in _FLYCTL_SHA256.items()
            ],
            "auth": [
                {
                    "kind": "cli_login",
                    # Never set CI: flyctl refuses to log in under it.
                    "args": ["auth", "login"],
                    "url_pattern": r"(https://fly\.io/app/auth/cli/[0-9a-f]+)",
                    "code_from_browser": {
                        "via": "args",
                        "args": ["auth", "login", "--code", "{code}"],
                    },
                    "captures": ["~/.fly/config.yml"],
                    "timeout_seconds": 900,
                },
                env_key(
                    "FLY_API_TOKEN",
                    "personal access token",
                    "https://fly.io/user/personal_access_tokens",
                ),
            ],
            "usage": {
                "json_flag": "--json",
                "guidance": (
                    "Pass --app NAME on every app-scoped command: there is no fly.toml. "
                    "Use `logs --app NAME --no-tail` for a snapshot, since plain `logs` streams "
                    "until the call times out."
                ),
            },
            "risk": {
                "read_commands": [
                    "auth whoami",
                    "apps list",
                    "status",
                    "machine list",
                    "machine status",
                    "machines list",
                    "machines status",
                    "logs",
                    "releases",
                    "orgs list",
                    "platform regions",
                    "volumes list",
                    "secrets list",
                    "ips list",
                    "certs list",
                    "config show",
                    "scale show",
                    "checks list",
                    "image show",
                ],
            },
            "allowed_hosts": ["api.fly.io", "api.machines.dev"],
            "actions": actions(
                ("Apps", "apps list"),
                ("App status", "status"),
                ("Machines", "machine list"),
                ("Logs", "logs"),
                ("Releases", "releases"),
                ("Volumes", "volumes list"),
                ("Secret names", "secrets list"),
                ("Restart an app", "apps restart"),
                ("Scale an app", "scale count"),
                ("Set a secret", "secrets set"),
            ),
            "verify": {"args": ["auth", "whoami", "--json"], "identity": {"json_path": "email"}},
        },
    ),
    CatalogRow(
        id="aws-cli",
        name="AWS CLI",
        spec={
            "kind": "cli",
            "provider_domain": "amazonaws.com",
            "capability": "Manage your AWS resources, logs and costs",
            "command": "aws",
            "install": [{"manager": "pip", "name": "awscli", "version": _AWSCLI_VERSION}],
            "auth": [AWS_ACCESS_KEY],
            "usage": {
                # `help` needs a man renderer the runners lack; --version proves the install.
                "help_args": ["--version"],
                "json_flag": "--output json",
                "guidance": (
                    "The user's default region is set; pass --region REGION for another. "
                    "Commands are SERVICE OPERATION, e.g. ec2 describe-instances or "
                    "s3 ls s3://BUCKET; add --output json. `help` pages cannot render here "
                    "(no man renderer), so rely on known AWS CLI operation names."
                ),
            },
            "risk": {
                "read_commands": [
                    "sts get-caller-identity",
                    "s3 ls",
                    "s3api list-buckets",
                    "s3api list-objects-v2",
                    "ec2 describe-instances",
                    "ec2 describe-regions",
                    "ec2 describe-vpcs",
                    "ec2 describe-subnets",
                    "ec2 describe-security-groups",
                    "lambda list-functions",
                    "iam list-users",
                    "iam list-roles",
                    "iam get-user",
                    "cloudformation list-stacks",
                    "cloudformation describe-stacks",
                    "logs describe-log-groups",
                    "logs filter-log-events",
                    "cloudwatch describe-alarms",
                    "dynamodb list-tables",
                    "dynamodb describe-table",
                    "rds describe-db-instances",
                    "ecs list-clusters",
                    "ecs list-services",
                    "ecs describe-services",
                    "eks list-clusters",
                    "sqs list-queues",
                    "sns list-topics",
                    "route53 list-hosted-zones",
                    "ce get-cost-and-usage",
                ],
            },
            "allowed_hosts": ["*.amazonaws.com"],
            "actions": actions(
                ("Storage buckets and files", "s3 ls"),
                ("Servers", "ec2 describe-instances"),
                ("Lambda functions", "lambda list-functions"),
                ("Logs", "logs filter-log-events"),
                ("Alarms", "cloudwatch describe-alarms"),
                ("Databases", "rds describe-db-instances"),
                ("Costs", "ce get-cost-and-usage"),
                ("Copy files to storage", "s3 cp"),
                ("Start a server", "ec2 start-instances"),
                ("Stop a server", "ec2 stop-instances"),
                ("Run a Lambda function", "lambda invoke"),
            ),
            "verify": {
                "args": ["sts", "get-caller-identity", "--output", "json", "--region", "us-east-1"],
                "identity": {"json_path": "Arn"},
            },
        },
    ),
    CatalogRow(
        id="doppler-cli",
        name="Doppler CLI",
        spec={
            "kind": "cli",
            "provider_domain": "doppler.com",
            "capability": "Read and manage your Doppler projects, configs and secrets",
            "command": "doppler",
            "install": [
                {
                    "manager": "binary",
                    "name": "doppler",
                    "version": _DOPPLER_VERSION,
                    "arch": arch,
                    "url": (
                        f"https://github.com/DopplerHQ/cli/releases/download/{_DOPPLER_VERSION}/"
                        f"doppler_{_DOPPLER_VERSION}_linux_{arch}.tar.gz"
                    ),
                    "sha256": sha256,
                    "archive_member": "doppler",
                }
                for arch, sha256 in _DOPPLER_SHA256.items()
            ],
            "auth": [
                {
                    "kind": "cli_login",
                    "args": ["login", "--yes", "--no-copy", "--no-check-version"],
                    "url_pattern": r"Complete authorization at (https://\S+)",
                    "code_pattern": r"Your auth code is:\s*\n\s*([a-z]+(?:_[a-z]+)+)",
                    "captures": ["~/.doppler/.doppler.yaml"],
                    "timeout_seconds": 300,
                },
                env_key("DOPPLER_TOKEN", "personal token", "https://dashboard.doppler.com"),
            ],
            "usage": {
                "json_flag": "--json",
                "guidance": (
                    "Pass --project NAME --config NAME on secrets and config commands: there is no "
                    "setup in the working directory. `secrets --only-names` lists names without values."
                ),
            },
            "risk": {
                "read_commands": [
                    "me",
                    "projects get",
                    "configs get",
                    "environments get",
                    "activity get",
                ],
            },
            "allowed_hosts": ["api.doppler.com"],
            "actions": actions(
                ("Projects", "projects get"),
                ("Environments", "environments get"),
                ("Configs", "configs get"),
                ("Secret names", "secrets --only-names"),
                ("Activity", "activity get"),
                ("Read a secret's value", "secrets get"),
                ("Set a secret", "secrets set"),
                ("Create a project", "projects create"),
            ),
            "verify": {"args": ["me", "--json"], "identity": {"json_path": "workplace.name"}},
        },
    ),
]
