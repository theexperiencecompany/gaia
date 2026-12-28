"""Docstrings for integration management tools."""

FIND_INTEGRATIONS = """
Look up the user's integrations and search for ones they could add, without connecting anything.

Use it when the user asks what is connected or available ("is Gmail connected?", "what can you
connect to for project management?"), when you need an integration's exact name or id, or when
a task needs an app you have not confirmed is connected.

query: free text such as "email", "project management" or "Splitwise"; it also searches the
public marketplace and Composio's catalog. Omit it to list every integration the user has.

Returns integrations (the user's own first, connected ones before the rest), and truncated when
more matched than were returned. On each hit:
- source: "platform" (built into GAIA), "custom" (the user's own), "public" (a marketplace
  listing) or "composio" (an app Composio offers).
- status: only "connected" can be used right now. "created" was never authorized, "expired"
  needs reconnecting, "not_added" is not on the user's account yet, and "needs_setup" needs an
  instance admin's credentials first: tell the user that, never that the app does not exist.

Connecting is the executor's job (connect_integration); the front-door agent hands it over with
call_executor. Marketplace listings are shown to the user as cards, so do not list them again.
An empty list means GAIA does not have it: say so plainly and never invent an integration.

Routing playbook: read skill gaia-integrations.
"""

LIST_DEVICES = """
DEVICES (LIST): List the user's paired machines (the `gaia bridge` daemon) and the local
MCP servers each one exposes.

Use this before anything device-related: to learn which machines are paired, whether each is
online right now, and the local MCP servers it exposes (with their integration_id, so you can
activate them with activate_integration).

RETURN VALUE:
A list of devices, each with:
- id, name, platform, online (is the daemon connected right now)
- servers: the local MCP servers it exposes (server_key, display_name, integration_id, kind
  (stdio | url | filesystem), status, and tools_synced_at).

NOTES:
- A server with tools_synced_at = null was never successfully reached, so its tools are not
  available yet; tell the user to make sure the device is online.
- Tools of an online, synced device server are used like any other integration (activate it);
  you do not connect to a device server through connect_integration.

Routing playbook: read skill gaia-integrations.
"""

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
  the name and server_url. NEVER guess the URL. A service with no MCP server is still
  connectable: bind define_connector and fetch_webpages with one retrieve_tools call by exact
  name, read the provider's docs, then define it through its CLI, REST API or SDK. Ask the user
  for a link only when neither exists.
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


RUN_ON_DEVICE = """
Run a shell command on one of the user's paired machines and get its output.

Use this to do anything on the user's own computer: read or edit files, list a
directory, run a build or a script, install or launch a local MCP server with
the `gaia bridge` CLI, inspect the system. The command runs in the user's shell
on that machine, as that user, so paths, `~`, pipes, and installed tools all
work as they would in their terminal.

PARAMETERS:
- device_id: which machine to run on (from list_devices). Call list_devices
  first if you don't already know the id, and to check the device is online.
- command: the shell command to run (e.g. `ls ~/Downloads`, `cat report.md`,
  `gaia bridge add`).

RETURN VALUE:
The exit code plus captured stdout and stderr (output is capped and the command
is killed if it runs too long). A non-zero exit code means the command failed:
read stderr, fix, and re-run rather than assuming success.

NOTES:
- NOT for a device's MCP servers. If a device exposes an MCP server (shown under
  CONNECTED DEVICES as "exposing: <name>"), use that server's own tools to
  operate it - activate that integration and run its tools - never shell out to it
  with this tool. run_on_device is for shell commands, not for calling MCP tools.
- This is the one way to touch the user's real files; the coding sandbox is a
  cloud container that cannot see their machine.
- The device must be online (the `gaia bridge up` daemon running). If it is
  offline the call fails with a message telling the user how to bring it up.
- Commands run with NO stdin, so anything that waits for input gets EOF and
  fails. Always use non-interactive forms (flags, piped input, heredocs). To add
  an MCP server on the device, use the flag form, e.g. `gaia bridge add --type
  stdio --name github --command "npx -y @modelcontextprotocol/server-github"`;
  the bare `gaia bridge add` is an interactive wizard and will not work here.
"""
