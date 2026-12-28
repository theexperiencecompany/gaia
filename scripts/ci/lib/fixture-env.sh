#!/usr/bin/env bash
# fixture-env.sh — the throwaway keys API settings validation needs on a stack that has
# no real secrets: the sim stacks (scripts/ci/sim-stack.sh, scripts/dev/sim-stack.sh),
# the bot harness that talks to them, and the no-Docker sandbox (scripts/dev/sandbox-env.sh).
#
# Sourced, never run. A key is exported only when the caller has none, in its
# environment (Infisical) or in apps/api/.env, which the API reads itself: a real
# MCP_ENCRYPTION_KEY there must keep decrypting the data it wrote. None of these is a
# credential anywhere: the auth bypass never calls WorkOS, and the rest sign or encrypt
# only this stack's own data.

_fixture_env_dotenv="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)/apps/api/.env"

_fixture() {
  local name="$1" value="$2"
  [ -n "${!name:-}" ] && return 0
  [ -f "$_fixture_env_dotenv" ] && grep -Eq "^[[:space:]]*(export[[:space:]]+)?$name=." "$_fixture_env_dotenv" && return 0
  export "$name=$value"
}

# The auth middleware builds a WorkOS client the bypass never calls.
_fixture WORKOS_API_KEY sk_test_fake
_fixture WORKOS_CLIENT_ID client_fake
_fixture WORKOS_COOKIE_PASSWORD aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
# Settings validation needs a well-formed Fernet key (.gitleaks.toml allowlists this value).
_fixture MCP_ENCRYPTION_KEY dGVzdF9tY3BfZW5jcnlwdGlvbl9rZXlfMzJfYnl0ZXM= # pragma: allowlist secret
_fixture AGENT_SECRET test-agent-secret-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx # pragma: allowlist secret
# The bot API key the harness authenticates with, and the bot session token secret.
_fixture GAIA_BOT_API_KEY sim-bot-api-key-xxxxxxxxxxxxxxxxxxxxxxxx # pragma: allowlist secret
_fixture BOT_SESSION_TOKEN_SECRET sim-bot-session-secret-xxxxxxxxxxxxxxxxxxxxxxxx # pragma: allowlist secret
# The bots hash platform ids in their logs with it (hashLogIdentifier).
_fixture BOT_LOG_HASH_SECRET 0000000000000000000000000000000000000000000000000000000000000000 # pragma: allowlist secret
# Every non-self-host deployment runs a browser host, which signs its takeover links.
_fixture BROWSER_TAKEOVER_TOKEN_SECRET sim-browser-takeover-secret-xxxxxxxxxxxxxxxxxxxx # pragma: allowlist secret

unset -f _fixture
unset _fixture_env_dotenv
