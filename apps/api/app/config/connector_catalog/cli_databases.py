"""Catalog connectors that run a database provider's own CLI."""

from app.config.connector_catalog.row import CatalogRow, actions, env_key

_PSCALE_VERSION = "0.367.0"
# From the release's pscale_0.367.0_checksums.txt.
_PSCALE_SHA256 = {
    "amd64": "5c697517aaa46679cb8528da6a022a21c39dee1d12892bf58b9948b85ec7e9d2",
    "arm64": "5ed1eeb027da0c3b2d2d666be8a6fc81103afd58d471d40c53c0b60896700d3c",
}
# Its update check goes to github.com, which a run cannot reach, and prints that as an error.
_PSCALE_QUIET = {"PSCALE_NO_UPDATE_NOTIFIER": "1"}

_NEONCTL_VERSION = "9.22.5"

DATABASE_CLI_CONNECTORS: list[CatalogRow] = [
    CatalogRow(
        id="planetscale-cli",
        name="PlanetScale CLI",
        spec={
            "kind": "cli",
            "provider_domain": "planetscale.com",
            "capability": "Manage your PlanetScale databases, branches, deploy requests and backups",
            "command": "pscale",
            "install": [
                {
                    "manager": "binary",
                    "name": "pscale",
                    "version": _PSCALE_VERSION,
                    "arch": arch,
                    "url": (
                        f"https://github.com/planetscale/cli/releases/download/v{_PSCALE_VERSION}/"
                        f"pscale_{_PSCALE_VERSION}_linux_{arch}.tar.gz"
                    ),
                    "sha256": sha256,
                    "archive_member": "pscale",
                }
                for arch, sha256 in _PSCALE_SHA256.items()
            ],
            "auth": [
                {
                    "kind": "cli_login",
                    "args": ["auth", "login", "--format", "json"],
                    "env": _PSCALE_QUIET,
                    "url_pattern": (
                        r'"verification_url": "'
                        r"(https://auth\.planetscale\.com/oauth/device\?user_code=[A-Z0-9-]+)"
                    ),
                    "code_pattern": r'"user_code": "([A-Z0-9-]+)"',
                    "captures": ["~/.config/planetscale"],
                },
                {
                    "kind": "key",
                    "fields": [
                        {"name": "token_id", "label": "Service token ID", "input": "text"},
                        {"name": "token", "label": "Service token"},
                    ],
                    "env": {
                        "PLANETSCALE_SERVICE_TOKEN_ID": "{token_id}",  # nosec B105 -- a template naming a field
                        "PLANETSCALE_SERVICE_TOKEN": "{token}",  # nosec B105 -- a template naming a field
                        **_PSCALE_QUIET,
                    },
                    "token_url": "https://planetscale.com/docs/api/reference/service-tokens",  # nosec B105 -- a page URL, not a key
                },
            ],
            "usage": {
                "json_flag": "--format json",
                "guidance": (
                    "Pass --org ORG on every command: `org list` shows them. `sql`, `shell`, "
                    "`connect` and `inspect` open a direct database connection and do not work "
                    "here. `insights queries` finds slow queries."
                ),
            },
            "risk": {
                "read_commands": [
                    "api",
                    "auth check",
                    "org list",
                    "org show",
                    "org member list",
                    "org team list",
                    "region list",
                    "size cluster",
                    "database list",
                    "database show",
                    "database event list",
                    "branch list",
                    "branch show",
                    "branch schema",
                    "branch diff",
                    "branch lint",
                    "branch extensions",
                    "deploy-request list",
                    "deploy-request show",
                    "deploy-request diff",
                    "deploy-request operations",
                    "deploy-request reviews",
                    "deploy-request queue",
                    "backup list",
                    "backup show",
                    "keyspace list",
                    "keyspace show",
                    "insights anomalies",
                    "insights errors",
                    "insights queries",
                    "insights recommendations",
                    "insights tags",
                    "logs",
                    "metrics",
                    "webhook list",
                    "audit-log list",
                    "maintenance list",
                ],
                "write_flags": ["-X", "--method", "-F", "--field", "-I", "--input"],
            },
            "allowed_hosts": ["api.planetscale.com", "auth.planetscale.com"],
            "actions": actions(
                ("Databases", "database list"),
                ("Branches", "branch list"),
                ("Deploy requests", "deploy-request list"),
                ("Slow queries", "insights queries"),
                ("Backups", "backup list"),
                ("Organizations", "org list"),
                ("Create a database", "database create"),
                ("Create a branch", "branch create"),
                ("Open a deploy request", "deploy-request create"),
                ("Deploy a schema change", "deploy-request deploy"),
            ),
            "verify": {
                "args": ["org", "list", "--format", "json"],
                "identity": {"regex": r'"name":\s*"([^"]+)"'},
            },
        },
    ),
    CatalogRow(
        id="neon-cli",
        name="Neon CLI",
        spec={
            "kind": "cli",
            "provider_domain": "neon.tech",
            "capability": "Manage your Neon Postgres projects, branches, databases and roles",
            "command": "neonctl",
            "install": [{"manager": "npm", "name": "neonctl", "version": _NEONCTL_VERSION}],
            # Its sign-in answers on a localhost port of the machine it runs on, so a key only.
            "auth": [
                env_key(
                    "NEON_API_KEY",
                    "personal API key",
                    "https://console.neon.tech/app/settings/api-keys",
                )
            ],
            "usage": {
                "json_flag": "--output json",
                "guidance": (
                    "Pass --project-id ID on project-scoped commands: `projects list` shows them, "
                    "with --org-id for an organization's. `psql` and `inspect` open a direct "
                    "database connection and do not work here."
                ),
            },
            "risk": {
                "read_commands": [
                    "api",
                    "me",
                    "orgs list",
                    "orgs get",
                    "orgs members",
                    "projects list",
                    "projects get",
                    "branches list",
                    "branches get",
                    "branches schema-diff",
                    "databases list",
                    "roles list",
                    "roles get",
                    "operations list",
                    "operations get",
                ],
                "write_flags": [
                    "-X",
                    "--method",
                    "-F",
                    "--field",
                    "-f",
                    "--raw-field",
                    "-d",
                    "--data",
                ],
            },
            "allowed_hosts": ["console.neon.tech"],
            "actions": actions(
                ("Projects", "projects list"),
                ("Branches", "branches list"),
                ("Databases", "databases list"),
                ("Roles", "roles list"),
                ("Recent operations", "operations list"),
                ("Your account", "me"),
                ("Create a project", "projects create"),
                ("Create a branch", "branches create"),
                ("Restore a branch", "branches restore"),
                ("Create a database", "databases create"),
            ),
            "verify": {
                "args": ["me", "--output", "json"],
                "identity": {"json_path": "email"},
            },
        },
    ),
]
