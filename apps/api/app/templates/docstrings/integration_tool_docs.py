"""Docstrings for integration management tools."""

FIND_INTEGRATIONS = """Look up user's integrations and search marketplace/Composio (omit `query` to list all user integrations). Read-only; connect via executor (`connect_integration`).
Each hit has `source` (`platform`/`custom`/`public`/`composio`) and `status`: only `connected` is usable now (`created`, `expired`, `not_added`, `needs_setup`=needs admin credentials, never say app doesn't exist).
Marketplace hits show as cards (don't re-list). Empty list means GAIA lacks it. Playbook: `gaia-integrations`."""

LIST_DEVICES = """List paired user machines (`gaia bridge`) and their local MCP servers: `id`, `name`, `platform`, `online`, `servers` (`server_key`, `display_name`, `integration_id`, `kind`, `status`, `tools_synced_at`).
`tools_synced_at=null` means unreachable (tell user to bring device online). Activate online synced device servers with `activate_integration`, not `connect_integration`. Playbook: `gaia-integrations`."""

CONNECT_INTEGRATION = """
Connect apps to the user's account by name, add another account to one they have, reconnect an
expired one, or add a custom MCP server.

Use it when the user asks to connect, add or set up an app, or when a task needs one that is
not connected. When the user names an app, call it directly: it does the lookup itself (GAIA's
own integrations and the user's, then Composio's catalog). To remove an account, use
disconnect_integration.

A server_url wins over every name lookup and is approved by the user on a card that shows it,
so pass it in the same call whenever they give you a link, and do not ask separately. When you
are not sure they want another account on an app they have, tell them which are connected and ask.

Returns one line per app:
- already connected: nothing more to do.
- needs connection: a connect card is now shown; ask them to click it. Put no URL in your reply
  on a UI client. On a text-only client (bots, background runs) the result holds a link: relay
  it as written.
- a server URL is needed: no app matched, or it is only reachable through its MCP server. Find
  the vendor's official MCP endpoint with web_search_tool or fetch_webpages and call again with
  the name and server_url, else ask the user for the link. NEVER guess the URL.
- rejected: the app is unavailable, or the URL is unsafe or unreachable; it says why.
- custom server added: connected with its tool count and integration id, or saved but not
  connected.

NEVER ask the user to paste an API key or token to you, and never accept one as an argument:
servers that need a token are handed to a secure form.

Routing playbook: read skill gaia-integrations.
"""

ADD_DEVICE = """
Start connecting the user's own computer (a "device") to GAIA.

Use this when the user asks to connect their laptop, computer, or machine, wants
GAIA to reach files or apps on their own machine, or has no device connected
yet. It shows the user a setup card with the install command and the pairing
command, and needs no input from you.

After they run the pairing command and get a short code, they paste it in chat;
you then call approve_device_pairing with that code. You cannot approve a code
yourself, the user confirms on the authenticated page the card links to.

To only look at already-connected devices and what they expose, use list_devices
instead.
"""


APPROVE_DEVICE_PAIRING = """
Surface the trusted approval link for a device pairing code the user pasted.

Call this with the short code the pairing command printed (for example
"NS2V-YC5S"). It shows the user a button that opens the signed-in approval page
with the code prefilled, where THEY confirm linking the device. You never
approve it yourself. This action is always confirmed with the user first.

After they approve, tell them to run the up command to bring the device online.
Do not include the approval URL in your own text on a UI client, the card
handles it.
"""


RUN_ON_DEVICE = """Run a non-interactive shell command on an online paired machine (`device_id` from `list_devices`). Returns exit code + capped stdout/stderr (no stdin).
One way to access the user's real files (coding sandbox cannot). Do NOT shell out to a device's exposed MCP server; activate that integration instead. Use flags, not interactive wizards (e.g. `gaia bridge add --type stdio --name github --command "..."`)."""
