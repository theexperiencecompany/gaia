"""Docstrings for integration management tools."""

FIND_INTEGRATIONS = """Look up user's integrations and search marketplace/Composio (omit `query` to list all user integrations). Read-only; connect via executor (`connect_integration`).
Each hit has `source` (`platform`/`custom`/`public`/`composio`) and `status`: only `connected` is usable now (`created`, `expired`, `not_added`, `needs_setup`=needs admin credentials, never say app doesn't exist).
Marketplace hits show as cards (don't re-list). Empty list means GAIA lacks it. Playbook: `gaia-integrations`."""

LIST_DEVICES = """List paired user machines (`gaia bridge`) and their local MCP servers: `id`, `name`, `platform`, `online`, `servers` (`server_key`, `display_name`, `integration_id`, `kind`, `status`, `tools_synced_at`).
`tools_synced_at=null` means unreachable (tell user to bring device online). Activate online synced device servers with `activate_integration`, not `connect_integration`. Playbook: `gaia-integrations`."""

CONNECT_INTEGRATION = """Connect an app by name, add/reconnect an account, or add a custom MCP server (for removal use `disconnect_integration`).
Call directly when an app is named (looks up GAIA, user, and Composio catalogs). Pass `server_url` when given (overrides name lookup; user approves on a card). If unsure whether they want another account on a connected app, list current accounts and ask.
Per app returns: already connected; needs connection (card shown, no URL in UI reply; relay link on text-only/background); server URL needed (find official MCP endpoint via search/fetch and retry, or ask user; never guess); rejected (reason); or custom server added.
NEVER ask for or accept API keys/tokens in chat (secure form handles them). Playbook: `gaia-integrations`."""

ADD_DEVICE = """Show setup/pairing card to connect the user's computer to GAIA (no input needed). After they paste the pairing code, call `approve_device_pairing`. Use `list_devices` for already-paired machines."""

APPROVE_DEVICE_PAIRING = """Show trusted approval button for a user-pasted device pairing code (e.g. `NS2V-YC5S`). User confirms on the signed-in page (never approve yourself; always confirm first). Tell them to run the up command after approving. Omit URL on UI clients."""


RUN_ON_DEVICE = """Run a non-interactive shell command on an online paired machine (`device_id` from `list_devices`). Returns exit code + capped stdout/stderr (no stdin).
One way to access the user's real files (coding sandbox cannot). Do NOT shell out to a device's exposed MCP server; activate that integration instead. Use flags, not interactive wizards (e.g. `gaia bridge add --type stdio --name github --command "..."`)."""
