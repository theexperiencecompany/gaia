"""Connector constants: the spec's limits, the runner's bounds, and the tool names."""

from typing import Final

MANAGED_BY_CONNECTOR: Final = "connector"
# The category every connector, catalog or drafted, is listed under.
CONNECTOR_CATEGORY: Final = "developer"

RUN_CONNECTOR_TOOL: Final = "run_connector"
DEFINE_CONNECTOR_TOOL: Final = "define_connector"

# The only scheme a connector URL may use: a binary's download, a token page, a REST base, a login link.
HTTPS_PREFIX: Final = "https://"
MAX_AUTH_METHODS: Final = 3
MAX_CREDENTIAL_FIELDS: Final = 6
# The one key field of an MCP server's bearer token, sent in connector_fields like a connector's own.
MCP_TOKEN_FIELD: Final = "bearer_token"  # nosec B105 -- a field name, holds no secret
MAX_FIELD_VALUE_CHARS: Final = 4096
# A config file the user pastes or uploads into a file field.
MAX_FILE_FIELD_CHARS: Final = 64 * 1024
# What a cli_login keeps of the files its CLI wrote, summed over every captured file.
MAX_CAPTURE_BYTES: Final = 512 * 1024
MAX_CAPTURE_FILES: Final = 64
CLI_LOGIN_DEFAULT_TIMEOUT_SECONDS: Final = 600
CLI_LOGIN_MIN_TIMEOUT_SECONDS: Final = 60
CLI_LOGIN_MAX_TIMEOUT_SECONDS: Final = 900
# How long a finished login's state stays readable, so the card can show how it ended.
CLI_LOGIN_RESULT_TTL_SECONDS: Final = 300
CLI_LOGIN_CACHE_PREFIX: Final = "connector_login"
# The worker job that sends a chat user their way to connect a connector.
CONNECTOR_CHAT_CONNECT_TASK: Final = "connector_chat_connect"
# Where a login's second run takes the code the provider showed (flyctl auth login --code {code}).
LOGIN_CODE_PLACEHOLDER: Final = "{code}"
# A login's second run (one that takes the code) gets this long.
CLI_LOGIN_ASIDE_TIMEOUT_SECONDS: Final = 60
# A terminal wide enough that no CLI wraps its login link across lines.
LOGIN_TTY_COLUMNS: Final = 500
# A CLI quiet this long on the prompt it took a code at is asking for the code again.
LOGIN_CODE_SETTLE_SECONDS: Final = 5.0
# The tail of a sign-in's output the terminal view keeps.
LOGIN_TERMINAL_MAX_CHARS: Final = 16 * 1024
# A run of key-shaped characters this long inside a config file is scrubbed on its own.
FILE_SECRET_MIN_CHARS: Final = 24

CONNECTOR_GUIDANCE_MAX_CHARS: Final = 2000
MAX_CONNECTOR_HOSTS: Final = 32
MAX_CONNECTOR_PACKAGES: Final = 20
# A script install's shell commands, each one line of bash run as root before any credential exists.
MAX_INSTALL_COMMANDS: Final = 20
MAX_INSTALL_COMMAND_CHARS: Final = 2000
MAX_CONNECTOR_ARGS: Final = 64
MAX_CONNECTOR_ARG_CHARS: Final = 20_000

# One call's wall clock inside the runner, and the install's before it.
CONNECTOR_CALL_TIMEOUT_SECONDS: Final = 90
# The longest one call may ask for; anything past the default needs the user's yes each time.
CONNECTOR_CALL_MAX_TIMEOUT_SECONDS: Final = 900
CONNECTOR_INSTALL_TIMEOUT_SECONDS: Final = 240
# A runner outlives its install and its call or login by this much, so GAIA ends it, not the runner.
CONNECTOR_RUNNER_SLACK_SECONDS: Final = 60

# An install no call used for this many days leaves the cache; the next call installs again.
CONNECTOR_INSTALL_CACHE_RETENTION_DAYS: Final = 30
# E2B: how many installed sandboxes are kept as snapshots; past it the least recently used goes.
CONNECTOR_INSTALL_CACHE_MAX_SNAPSHOTS: Final = 200
CONNECTOR_INSTALL_CACHE_KEY: Final = "connector:install_snapshots"

# The stock E2B image; a connector call on it downloads its CLI each time.
DEFAULT_E2B_CONNECTOR_TEMPLATE: Final = "base"

# What reaches the model of one call's stdout and stderr, after scrubbing.
CONNECTOR_STDOUT_HEAD_BYTES: Final = 24 * 1024
CONNECTOR_STDOUT_TAIL_BYTES: Final = 6 * 1024
CONNECTOR_STDERR_HEAD_BYTES: Final = 4 * 1024
CONNECTOR_STDERR_TAIL_BYTES: Final = 2 * 1024
# What the runner keeps of a stream before scrubbing; past it the call is cut short.
CONNECTOR_RAW_OUTPUT_MAX_BYTES: Final = 8 * 1024 * 1024

CONNECTOR_REDACTION: Final = "[REDACTED]"
# A run of token characters this long, with a digit or mixed case, reads as a credential.
KEY_SHAPED_RUN_MIN_CHARS: Final = 24
# The shortest prefix of a typed code worth masking where a terminal redraws it per keystroke.
TYPED_PREFIX_MIN_CHARS: Final = 3

# Hosts the install phase may reach, per package manager, on both runners (E2B's allowlist,
# docker's install proxy). The call phase reaches only the spec's allowed_hosts.
NPM_REGISTRY_HOSTS: Final = ("registry.npmjs.org",)
NODE_DIST_HOSTS: Final = ("nodejs.org",)
PIP_REGISTRY_HOSTS: Final = ("pypi.org", "files.pythonhosted.org")
APT_REGISTRY_HOSTS: Final = (
    "deb.debian.org",
    "security.debian.org",
    "archive.ubuntu.com",
    "security.ubuntu.com",
)

# Where the runner keeps GAIA's own helpers (the REST request helper), under its home.
CONNECTOR_HELPER_DIR: Final = "~/.gaia-connector"
CONNECTOR_REST_HELPER: Final = f"{CONNECTOR_HELPER_DIR}/gaia_rest.py"
# A credential file lives in its tool's own dot-directory (~/.config/gh/hosts.yml) or is one of
# these home files. Other home paths may be read as code: ~/.profile by the runner's login
# shell, ~/.local by python's site and PATH, the helper dir by GAIA itself.
CREDENTIAL_HOME_FILES: Final = frozenset({".netrc", ".npmrc", ".pypirc"})
CREDENTIAL_DENIED_DIRS: Final = frozenset({".local", CONNECTOR_HELPER_DIR.removeprefix("~/")})
# XDG's data and state dirs sit in ~/.local but hold nothing python or a shell runs, so a CLI's
# own auth file may live there (~/.local/share/com.vercel.cli/auth.json).
CREDENTIAL_LOCAL_DATA_DIRS: Final = frozenset({"share", "state"})
# Where a binary download host redirects to: a GitHub release asset is served from these.
BINARY_REDIRECT_HOSTS: Final[dict[str, tuple[str, ...]]] = {
    "github.com": ("objects.githubusercontent.com", "release-assets.githubusercontent.com"),
}
# Where a binary package's executable is installed, on the runner's PATH.
CONNECTOR_BINARY_DIR: Final = "/usr/local/bin"

# The Node every npm package runs on, on both runners: an LTS from nodejs.org, unpacked into
# /usr/local over whatever the base image ships (E2B's base has 20.9). The sha256 per
# nodejs.org arch name is from the release's signed SHASUMS256.txt.
CONNECTOR_NODE_VERSION: Final = "24.22.3"
CONNECTOR_NODE_SHA256: Final[dict[str, str]] = {
    "x64": "061ec3e3062115705b56b51fa9cc330ab50d34b6969387d4e4b1a50c6809acc2",
    "arm64": "261af2af250dfd7e9f25cf151d1b2713a0adf8f10a9ad116c4947f68627affe8",
}
CONNECTOR_NODE_PREFIX: Final = "/usr/local"
# Where each locked catalog npm package is installed, one directory per package.
CONNECTOR_NPM_LOCK_ROOT: Final = "/usr/local/lib/gaia-npm"

CONNECTOR_E2B_PURPOSE: Final = "connector"
# Where the install script marks each package done, so a runner that already has it skips it.
CONNECTOR_INSTALL_MARKER_DIR: Final = "/usr/local/lib/gaia-connector/installed"
# Where a runner puts the install script it runs: a file, because a locked package's script outgrows one argument.
CONNECTOR_INSTALL_SCRIPT_PATH: Final = "/usr/local/lib/gaia-connector/install.sh"

# Self-host: one throwaway container per call, from an image with the install baked in.
CONNECTOR_DOCKER_IMAGE_REPOSITORY: Final = "gaia-connector"
CONNECTOR_DOCKER_CONTAINER_PREFIX: Final = "gaia-connector-"
CONNECTOR_DOCKER_LABEL: Final = "gaia.connector"
# When a call's container, proxy or network may be swept: a crashed process never removes its own.
CONNECTOR_DOCKER_EXPIRES_LABEL: Final = "gaia.connector.expires"
# Each use tags the image here with the day, so the sweep prunes by last use, not by build age.
CONNECTOR_DOCKER_USED_REPOSITORY: Final = "gaia-connector-used"
# A container, proxy or network outlives the work it serves by this much before a sweep may remove it.
CONNECTOR_DOCKER_EXPIRY_SLACK_SECONDS: Final = 60
# Not the API's uid: a call's container shares no files with the host.
CONNECTOR_DOCKER_USER: Final = "1000:1000"
CONNECTOR_DOCKER_MEMORY_LIMIT: Final = "1g"
CONNECTOR_DOCKER_CPUS: Final = "1"
CONNECTOR_DOCKER_PIDS_LIMIT: Final = 256

# The provider simulator's CA in a call container (dev or test only) and the env names TLS stacks read it from.
CONNECTOR_SIM_CA_MOUNT: Final = "/etc/gaia-provider-sim-ca.pem"
CONNECTOR_SIM_CA_ENV: Final = (
    "SSL_CERT_FILE",
    "NODE_EXTRA_CA_CERTS",
    "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE",
)

# Self-host egress: each call gets its own internal network with no route out, and one
# allowlisting forward proxy (CONNECT to the spec's hosts only, no TLS interception) as
# its only way out. Canonical's ubuntu/squid:7.2-26.04_stable, pinned by its index digest.
CONNECTOR_EGRESS_PROXY_IMAGE: Final = (
    "ubuntu/squid@sha256:51e524f1b8c72b5ce15c288ba0b1618771cee09dc1a317b0dd7d81dc4f441312"
)
CONNECTOR_EGRESS_PROXY_BINARY: Final = "/usr/sbin/squid-gnutls"
CONNECTOR_EGRESS_PROXY_PORT: Final = 3128
CONNECTOR_EGRESS_PROXY_MEMORY_LIMIT: Final = "256m"
CONNECTOR_EGRESS_PROXY_PIDS_LIMIT: Final = 64

# Addresses a user's own host, or a script install's download, may never resolve to: private,
# loopback, link-local (cloud metadata), CGNAT, documentation and reserved ranges. No IPv4-mapped
# range: squid holds every IPv4 address in that form, so it would refuse them all.
CONNECTOR_NON_PUBLIC_RANGES: Final = (
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.0.0.0/24",
    "192.0.2.0/24",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "198.51.100.0/24",
    "203.0.113.0/24",
    "240.0.0.0/4",
    "::/127",
    "64:ff9b:1::/48",
    "100::/64",
    "2001:db8::/32",
    "2002::/16",
    "fc00::/7",
    "fe80::/10",
)

CONNECTOR_NO_SANDBOX_MESSAGE: Final = (
    "Connectors need a code sandbox: add an E2B key or run `gaia up --code-sandbox`"
)

# The usage features a connector run is counted and charged under (limits: app/config/rate_limits.py).
CONNECTOR_CALLS_FEATURE: Final = "connector_calls"
CONNECTOR_RUNNER_SECONDS_FEATURE: Final = "connector_runner_seconds"
DEFINE_CONNECTOR_FEATURE: Final = "define_connector"
# What a refusal for too many runners at once is recorded as.
CONNECTOR_CONCURRENT_RUNNERS_FEATURE: Final = "connector_concurrent_runners"
# One hash per user of their live runs and when each must have ended.
CONNECTOR_RUNNING_KEY_PREFIX: Final = "connector:running"

# How the HIL gate keys a connector call's remembered approval.
CONNECTOR_HIL_KEY_PREFIX: Final = "connector:"
# The command type every SDK script call shares: a script cannot be classified.
SDK_SCRIPT_COMMAND_TYPE: Final = "script"
