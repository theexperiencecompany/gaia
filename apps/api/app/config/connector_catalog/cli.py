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
        id="gitlab-cli",
        name="GitLab CLI",
        spec={
            "kind": "cli",
            "provider_domain": "gitlab.com",
            "capability": "Read and manage your GitLab projects, merge requests and pipelines",
            "command": "glab",
            "install": [
                {
                    "manager": "binary",
                    "name": "glab",
                    "version": _GLAB_VERSION,
                    "arch": arch,
                    "url": (
                        f"https://gitlab.com/gitlab-org/cli/-/releases/v{_GLAB_VERSION}/downloads/"
                        f"glab_{_GLAB_VERSION}_linux_{arch}.tar.gz"
                    ),
                    "sha256": sha256,
                    "archive_member": "bin/glab",
                }
                for arch, sha256 in _GLAB_SHA256.items()
            ],
            "auth": [
                {
                    "kind": "cli_login",
                    # No keyring in a runner: --insecure-storage puts the token in config.yml.
                    "args": [
                        "auth",
                        "login",
                        "--hostname",
                        "gitlab.com",
                        "--device",
                        "--insecure-storage",
                        "--git-protocol",
                        "https",
                    ],
                    "env": _GLAB_QUIET,
                    "url_pattern": r"on any device to authorize: (https://gitlab\.com/\S+)",
                    "code_pattern": r"one-time code: ([A-Z0-9-]{6,12})",
                    "captures": ["~/.config/glab-cli"],
                },
                env_key(
                    "GITLAB_TOKEN",
                    "personal access token",
                    "https://gitlab.com/-/user_settings/personal_access_tokens",
                    _GLAB_QUIET,
                ),
            ],
            "usage": {
                "json_flag": "--output json",
                "guidance": (
                    "Pass --repo GROUP/PROJECT on every project-scoped command: there is no "
                    "checkout. Merge requests are `mr`, pipelines are `ci`. `api` reaches any REST "
                    'path with the project URL-encoded, e.g. ["api", "projects/GROUP%2FPROJECT"].'
                ),
            },
            "risk": {
                "read_commands": [
                    "api",
                    "auth status",
                    "repo list",
                    "repo view",
                    "repo search",
                    "repo contributors",
                    "issue list",
                    "issue view",
                    "incident list",
                    "incident view",
                    "mr list",
                    "mr view",
                    "mr diff",
                    "mr issues",
                    "mr approvers",
                    "ci list",
                    "ci get",
                    "ci status",
                    "ci trace",
                    "release list",
                    "release view",
                    "label list",
                    "label get",
                    "milestone list",
                    "milestone get",
                    "schedule list",
                ],
                "write_flags": [
                    "-X",
                    "--method",
                    "-f",
                    "-F",
                    "--field",
                    "--raw-field",
                    "--form",
                    "--input",
                ],
            },
            "allowed_hosts": ["gitlab.com"],
            "actions": actions(
                ("Projects", "repo list"),
                ("Issues", "issue list"),
                ("Merge requests", "mr list"),
                ("Pipelines", "ci list"),
                ("Releases", "release list"),
                ("Milestones", "milestone list"),
                ("Anything in your account", "api"),
                ("Create an issue", "issue create"),
                ("Open a merge request", "mr create"),
                ("Merge a merge request", "mr merge"),
                ("Run a pipeline", "ci run"),
            ),
            "verify": {"args": ["api", "user"], "identity": {"json_path": "username"}},
        },
    ),
    CatalogRow(
        id="stripe-cli",
        name="Stripe CLI",
        spec={
            "kind": "cli",
            "provider_domain": "stripe.com",
            "capability": "Manage your Stripe customers, payments and subscriptions",
            "command": "stripe",
            "install": [
                {
                    "manager": "binary",
                    "name": "stripe",
                    "version": _STRIPE_VERSION,
                    "arch": arch,
                    "url": (
                        f"https://github.com/stripe/stripe-cli/releases/download/v{_STRIPE_VERSION}/"
                        f"stripe_{_STRIPE_VERSION}_linux_{_X86_64[arch]}.tar.gz"
                    ),
                    "sha256": sha256,
                    "archive_member": "stripe",
                }
                for arch, sha256 in _STRIPE_SHA256.items()
            ],
            "auth": [
                {
                    "kind": "cli_login",
                    # The first run prints the link and exits; the second waits for approval.
                    "args": ["login"],
                    "then_args": ["login", "--complete-device"],
                    "env": {"STRIPE_CLI_TELEMETRY_OPTOUT": "1"},
                    "url_pattern": r'"browser_url":\s*"(https://[^"]+)"',
                    "code_pattern": r'"verification_code":\s*"([^"]+)"',
                    "captures": ["~/.config/stripe"],
                },
                env_key("STRIPE_API_KEY", "secret key", "https://dashboard.stripe.com/apikeys"),
            ],
            "usage": {
                "guidance": (
                    'Output is JSON. `get` reads any endpoint, e.g. ["get", "/v1/customers", "-d", '
                    '"limit=10"]; resource commands such as `customers list` and `invoices retrieve ID` '
                    "work too. `post` and `delete` write, with -d key=value for parameters."
                ),
            },
            "risk": {
                "read_commands": [
                    "get",
                    "balance retrieve",
                    "customers list",
                    "customers retrieve",
                    "customers search",
                    "charges list",
                    "charges retrieve",
                    "invoices list",
                    "invoices retrieve",
                    "subscriptions list",
                    "subscriptions retrieve",
                    "products list",
                    "products retrieve",
                    "prices list",
                    "prices retrieve",
                    "events list",
                    "events retrieve",
                    "payouts list",
                    "refunds list",
                    "disputes list",
                ],
            },
            # The sign-in's device flow runs on access and dashboard.
            "allowed_hosts": [
                "access.stripe.com",
                "api.stripe.com",
                "dashboard.stripe.com",
                "files.stripe.com",
            ],
            "actions": actions(
                ("Customers", "customers list"),
                ("Payments", "charges list"),
                ("Invoices", "invoices list"),
                ("Subscriptions", "subscriptions list"),
                ("Your balance", "balance retrieve"),
                ("Payouts", "payouts list"),
                ("Disputes", "disputes list"),
                ("Anything in your account", "get"),
                ("Refund a payment", "refunds create"),
                ("Create a customer", "customers create"),
                ("Create an invoice", "invoices create"),
                ("Cancel a subscription", "subscriptions cancel"),
            ),
            "verify": {"args": ["get", "/v1/account"], "identity": {"json_path": "id"}},
        },
    ),
    CatalogRow(
        id="vercel-cli",
        name="Vercel CLI",
        spec={
            "kind": "cli",
            "provider_domain": "vercel.com",
            "capability": "Check your Vercel deployments, logs, domains and environment variables",
            "command": "vercel",
            "install": [{"manager": "npm", "name": "vercel", "version": _VERCEL_VERSION}],
            "auth": [
                {
                    "kind": "cli_login",
                    "args": ["login"],
                    "url_pattern": r"Visit (https://vercel\.com/oauth/device\?user_code=\S+)",
                    "code_pattern": r"user_code=([A-Z0-9]{4}-[A-Z0-9]{4})",
                    "captures": ["~/.local/share/com.vercel.cli/auth.json"],
                },
                env_key(
                    "VERCEL_TOKEN", "access token", "https://vercel.com/account/settings/tokens"
                ),
            ],
            "usage": {
                "json_flag": "--format=json",
                "guidance": (
                    "Pass --scope TEAM_SLUG for team resources and --yes to skip prompts: there is "
                    "no linked project, so name the project or deployment URL explicitly. "
                    "`list PROJECT` shows deployments, `inspect URL --logs` shows a build log."
                ),
            },
            "risk": {
                "read_commands": [
                    "whoami",
                    "list",
                    "ls",
                    "inspect",
                    "logs",
                    "project ls",
                    "project list",
                    "project inspect",
                    "projects ls",
                    "projects list",
                    "projects inspect",
                    "domains ls",
                    "domains list",
                    "domains inspect",
                    "dns ls",
                    "dns list",
                    "env ls",
                    "env list",
                    "teams ls",
                    "teams list",
                    "alias ls",
                    "alias list",
                    "certs ls",
                    "certs list",
                ],
            },
            "allowed_hosts": ["api.vercel.com", "vercel.com"],
            "actions": actions(
                ("Projects", "project ls"),
                ("Deployments", "list"),
                ("Logs", "logs"),
                ("Domains", "domains ls"),
                ("Environment variables", "env ls"),
                ("Teams", "teams ls"),
                ("Deploy a project", "deploy"),
                ("Go back to an earlier deployment", "rollback"),
                ("Add an environment variable", "env add"),
                ("Add a domain", "domains add"),
            ),
            "verify": {"args": ["whoami", "--format=json"], "identity": {"json_path": "username"}},
        },
    ),
    CatalogRow(
        id="wrangler",
        name="Cloudflare Wrangler",
        spec={
            "kind": "cli",
            "provider_domain": "cloudflare.com",
            "capability": "Check and manage your Cloudflare Workers, Pages, KV, D1 and R2",
            "command": "wrangler",
            "install": [{"manager": "npm", "name": "wrangler", "version": _WRANGLER_VERSION}],
            "auth": [
                {
                    "kind": "cli_login",
                    # The default login redirects to localhost, which a remote browser can't reach.
                    "args": ["login", "--device", "--browser=false"],
                    "url_pattern": r"(https://dash\.cloudflare\.com/oauth2/device/verify)",
                    "code_pattern": r"enter the code:\s*\n\s*([A-Za-z0-9]{8})\b",
                    "captures": ["~/.config/.wrangler/config/default.toml"],
                    "timeout_seconds": 300,
                },
                env_key(
                    "CLOUDFLARE_API_TOKEN",
                    "API token",
                    "https://dash.cloudflare.com/profile/api-tokens",
                ),
            ],
            "usage": {
                "json_flag": "--json",
                "guidance": (
                    "There is no wrangler.toml, so pass --name WORKER on Worker commands. A token "
                    "that reaches several accounts cannot pick one here: account-scoped commands "
                    "need a token limited to one account. `whoami --json` lists the accounts."
                ),
            },
            "risk": {
                "read_commands": [
                    "whoami",
                    "deployments list",
                    "deployments status",
                    "versions list",
                    "versions view",
                    "kv namespace list",
                    "kv key list",
                    "d1 list",
                    "d1 info",
                    "r2 bucket list",
                    "r2 bucket info",
                    "queues list",
                    "pages project list",
                    "pages deployment list",
                    "secret list",
                    "hyperdrive list",
                    "vectorize list",
                ],
            },
            # The sign-in and its token refresh run on dash.
            "allowed_hosts": ["api.cloudflare.com", "dash.cloudflare.com"],
            "actions": actions(
                ("Deployments", "deployments list"),
                ("Key-value stores", "kv namespace list"),
                ("D1 databases", "d1 list"),
                ("R2 storage buckets", "r2 bucket list"),
                ("Queues", "queues list"),
                ("Pages projects", "pages project list"),
                ("Secret names", "secret list"),
                ("Create a key-value store", "kv namespace create"),
                ("Query a D1 database", "d1 execute"),
                ("Create a storage bucket", "r2 bucket create"),
                ("Set a secret", "secret put"),
            ),
            "verify": {"args": ["whoami", "--json"], "identity": {"json_path": "accounts.0.name"}},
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
        id="supabase-cli",
        name="Supabase CLI",
        spec={
            "kind": "cli",
            "provider_domain": "supabase.com",
            "capability": "Check and manage your Supabase projects, edge functions and branches",
            "command": "supabase",
            "install": [
                {
                    "manager": "binary",
                    "name": "supabase",
                    "version": _SUPABASE_VERSION,
                    "arch": arch,
                    "url": (
                        f"https://github.com/supabase/cli/releases/download/v{_SUPABASE_VERSION}/"
                        f"supabase_{_SUPABASE_VERSION}_linux_{arch}.tar.gz"
                    ),
                    "sha256": sha256,
                    "archive_member": "supabase",
                }
                for arch, sha256 in _SUPABASE_SHA256.items()
            ],
            "auth": [
                {
                    "kind": "cli_login",
                    # Off a terminal it reads a token from stdin instead of logging in.
                    "args": ["login", "--no-browser"],
                    "env": {"SUPABASE_TELEMETRY_DISABLED": "1"},
                    "tty": True,
                    "url_pattern": r"(https://supabase\.com/dashboard/cli/login\?\S+)",
                    "code_from_browser": {"via": "stdin"},
                    "captures": ["~/.supabase/access-token"],
                },
                env_key(
                    "SUPABASE_ACCESS_TOKEN",
                    "access token",
                    "https://supabase.com/dashboard/account/tokens",
                ),
            ],
            "usage": {
                "json_flag": "--output json",
                "guidance": (
                    "Pass --project-ref REF on project commands: there is no linked project. "
                    "`projects list` shows each project's ref. Commands that need a local "
                    "supabase/ folder or a database password (db, migration, link) do not work here."
                ),
            },
            "risk": {
                "read_commands": [
                    "orgs list",
                    "projects list",
                    "functions list",
                    "secrets list",
                    "branches list",
                    "branches get",
                    "snippets list",
                    "backups list",
                    "domains get",
                    "sso list",
                    "network-bans get",
                    "network-restrictions get",
                    "postgres-config get",
                    "ssl-enforcement get",
                ],
            },
            "allowed_hosts": ["api.supabase.com"],
            "actions": actions(
                ("Projects", "projects list"),
                ("Organizations", "orgs list"),
                ("Edge functions", "functions list"),
                ("Database branches", "branches list"),
                ("Backups", "backups list"),
                ("Secret names", "secrets list"),
                ("Create a project", "projects create"),
                ("Create a database branch", "branches create"),
                ("Set a secret", "secrets set"),
            ),
            "verify": {
                "args": ["orgs", "list", "--output", "json"],
                "identity": {"json_path": "0.name"},
            },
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
    CatalogRow(
        id="railway-cli",
        name="Railway CLI",
        spec={
            "kind": "cli",
            "provider_domain": "railway.com",
            "capability": "Check and manage your Railway projects, services, deployments and logs",
            "command": "railway",
            "install": [
                {
                    "manager": "binary",
                    "name": "railway",
                    "version": _RAILWAY_VERSION,
                    "arch": arch,
                    "url": (
                        f"https://github.com/railwayapp/cli/releases/download/v{_RAILWAY_VERSION}/"
                        f"railway-v{_RAILWAY_VERSION}-{_RAILWAY_TARGET[arch]}-unknown-linux-musl.tar.gz"
                    ),
                    "sha256": sha256,
                    "archive_member": "railway",
                }
                for arch, sha256 in _RAILWAY_SHA256.items()
            ],
            "auth": [
                {
                    "kind": "cli_login",
                    "args": ["login", "--browserless"],
                    "url_pattern": r"(https://railway\.com/activate\?user_code=\S+)",
                    "code_pattern": r"user_code=([A-Z0-9]{4}-[A-Z0-9]{4})",
                    "captures": ["~/.railway/config.json"],
                },
                env_key("RAILWAY_API_TOKEN", "account token", "https://railway.com/account/tokens"),
            ],
            "usage": {
                "json_flag": "--json",
                "guidance": (
                    "There is no linked project: pass --project ID, --service NAME and "
                    "--environment NAME where a command takes them. `list --json` shows projects."
                ),
            },
            "risk": {
                "read_commands": [
                    "whoami",
                    "list",
                    "status",
                    "logs",
                ],
            },
            "allowed_hosts": ["backboard.railway.com"],
            "actions": actions(
                ("Projects", "list"),
                ("Project status", "status"),
                ("Logs", "logs"),
                ("Your account", "whoami"),
                ("Redeploy a service", "redeploy"),
                ("Set a variable", "variables --set"),
                ("Read variables", "variables"),
            ),
            "verify": {"args": ["whoami", "--json"], "identity": {"json_path": "email"}},
        },
    ),
    CatalogRow(
        id="heroku-cli",
        name="Heroku CLI",
        spec={
            "kind": "cli",
            "provider_domain": "heroku.com",
            "capability": "Check and manage your Heroku apps, dynos, add-ons and releases",
            "command": "heroku",
            "install": [
                {
                    "manager": "binary",
                    "name": "heroku",
                    "version": _HEROKU_VERSION,
                    "arch": arch,
                    "url": (
                        f"https://cli-assets.heroku.com/versions/{_HEROKU_VERSION}/{_HEROKU_BUILD}/"
                        f"heroku-v{_HEROKU_VERSION}-{_HEROKU_BUILD}-linux-{dist_arch}.tar.gz"
                    ),
                    "sha256": sha256,
                    "archive_member": "heroku/bin/heroku",
                }
                for (arch, dist_arch), sha256 in _HEROKU_SHA256.items()
            ],
            "auth": [
                {
                    "kind": "cli_login",
                    # It refuses to log in off a terminal, then waits for any key before its link.
                    "args": ["login"],
                    "env": {"HEROKU_NETRC_WRITE": "true"},
                    "tty": True,
                    "start_input": "x",
                    "url_pattern": (
                        r"(https://cli-auth\.heroku\.com/auth/cli/browser/[0-9a-f-]+"
                        r"\?requestor=[\w.-]+)"
                    ),
                    "captures": ["~/.netrc"],
                },
                env_key("HEROKU_API_KEY", "API key", "https://dashboard.heroku.com/account"),
            ],
            "usage": {
                "json_flag": "--json",
                "guidance": (
                    "Commands are TOPIC:COMMAND (apps:info, ps:scale). Pass --app NAME on every "
                    "app-scoped command: there is no git remote. Destructive commands need "
                    "--confirm APP_NAME to run without a prompt."
                ),
            },
            "risk": {
                "read_commands": [
                    "whoami",
                    "apps",
                    "status",
                    "regions",
                    "addons",
                    "releases",
                    "ps",
                    "domains",
                    "pipelines",
                    "spaces",
                    "teams",
                    "drains",
                    "features",
                    "buildpacks",
                    "access",
                    "certs",
                ],
            },
            # The sign-in long-polls cli-auth.
            "allowed_hosts": ["api.heroku.com", "cli-auth.heroku.com"],
            "actions": actions(
                ("Apps", "apps"),
                ("Running processes", "ps"),
                ("Releases", "releases"),
                ("Add-ons", "addons"),
                ("Domains", "domains"),
                ("Pipelines", "pipelines"),
                ("Restart an app", "ps:restart"),
                ("Scale an app", "ps:scale"),
                ("Go back to an earlier release", "releases:rollback"),
                ("Set a config value", "config:set"),
                ("Create an app", "apps:create"),
            ),
            "verify": {"args": ["whoami"], "identity": {"regex": r"(\S+@\S+)"}},
        },
    ),
]
