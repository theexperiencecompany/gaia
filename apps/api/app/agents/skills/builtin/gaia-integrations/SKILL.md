---
name: gaia-integrations
description: How to find, activate, connect and disconnect the user's integrations. Read this when the user asks to connect, add, set up or disconnect an app, asks what is connected or available, asks "can you use X?" or "is there an app for Y?", or when a task needs an app that is not in the connected list.
target: executor
---

# Managing Integrations

Integrations are the apps the user has connected to GAIA. Four tools manage
them: `find_integrations`, `activate_integration`, `connect_integration` and
`disconnect_integration`. This skill is the single playbook for choosing between
them; the tool docstrings describe arguments only.

## The loop

find -> activate -> connect -> disconnect.

1. The user named an app? Skip `find_integrations`: go to step 2 or 3.
   `connect_integration` does the name lookup itself. Only when the need is
   vague ("something for expenses") or the name is unclear, `find_integrations`
   first.
2. Already in the "CONNECTED INTEGRATIONS" block of your context (or a known
   integration)? `activate_integration(id)` with the id in parentheses, then
   use its tools. If it turns out not to be connected, activation renders the
   connect card; relay that and stop.
3. Not listed and not known? `connect_integration(integration_ids=[name])`,
   then wait for the user to approve the card.
4. The user wants it gone? `disconnect_integration`.

Skip any step you already know the answer to. The "CONNECTED INTEGRATIONS"
block in your context is the live source of truth for what is connected this
turn; do not call `find_integrations` just to re-read it.

## find_integrations

- No query: the user's own integrations only.
- With a query: also searches the public marketplace and Composio's app catalog
  for apps the user has not added yet.
- Query with short keywords for the kind of app ("expense splitting", "crm"),
  not a sentence; only the first few keywords are searched. If the first query
  finds nothing that fits, try one or two other short phrasings before
  concluding nothing exists.
- `find_integrations` and `connect_integration` are the source of truth for what
  can be connected. GAIA's documentation does not list every connectable app,
  so never conclude an app is unsupported, or that none exists for a need, from
  the docs or from `gaia_knowledge_guide`.
- Read each hit's `source` and `status`:
  - `source`: `platform` (built into GAIA), `custom` (the user's own, including
    Composio apps they added), `public` (marketplace listing), `composio` (an
    app Composio offers).
  - `status`: `connected`, `created` (added, never authorized), `expired`
    (needs reconnecting), `not_connected`, `not_added`, `needs_setup`.
- A `needs_setup` hit exists but cannot be added from chat: an instance admin
  must first enter the app's own credentials in Settings > Integrations setup.
  Tell the user exactly that; never say the app is unsupported or missing.
- `public` and `composio` hits are NOT added yet: only `connect_integration`
  adds them. Only `connected` integrations can be used.
- `public` hits are also rendered to the user as cards; do not list them again.
- `truncated: true` means more matches exist; narrow the query.
- An empty result means GAIA has no such integration: say so, never invent one.

## activate_integration

Use it for an integration you know by id (connected, or built into GAIA). It
loads that integration's tools, notes and accounts into your own context, and
you then run its tools yourself. It does not add apps the user does not have.
If the integration is not connected it shows the connect card instead of
loading: relay that, wait for the user, and activate again once they confirm.

## connect_integration(integration_ids, mode, account, server_url)

Pass each app's own name ("Sentry", "Gmail"), not a description such as
"DeepWiki MCP server": it is the label the user sees in their integrations.
Several apps can go in one call, except with `server_url`, which takes exactly
one name.

`mode`:

- `connect` (default): first connection.
- `add_account`: another account on an app the user already has (several are
  supported). When it is not clear they want another, say which accounts are
  connected and ask.
- `reconnect`: refresh an expired or revoked connection. With several accounts,
  pass the expired one as `account`, by its listed name.

The name is resolved in this order, stopping at the first match:

1. With `server_url`: a built-in integration served at that URL, else a new
   custom MCP server there. An explicit URL wins over every name lookup, so a
   catalog app that shares the name never takes it over.
2. A built-in GAIA integration, or a Composio app the user already added,
   connected or not.
3. A custom MCP server the user already added.
4. An app in Composio's catalog that GAIA can add on this deployment: it is added
   to the user's account and they authorize it on the connect card. No approval
   step. Apps GAIA cannot add without instance credentials return "server URL
   needed" on cloud, and the admin copy on a self-hosted instance.

Results to expect, and what to do:

- **Already connected**: nothing to do; proceed with the task.
- **Needs connection**: a connect card is now shown. Tell the user to click it,
  then continue once they confirm.
- **Server URL needed**: nothing matched the name, or the app can only be added
  through its MCP server. Find the vendor's official MCP endpoint with
  `web_search_tool` (bind it with
  `retrieve_tools(exact_tool_names=["web_search_tool"])`), then call again with
  the same name and `server_url`. Never guess a URL, and never invent an endpoint.
  If no official endpoint exists, define the service as a connector instead (see
  "Kinds of connection"); ask the user for a link only when neither exists.
- **Rejected**: the app is unavailable or the URL is unsafe or unreachable.
  Relay the reason; do not retry the same input.
- **Custom server added**: connected with its tool count and id, or saved but
  failed to connect. Report which; a saved record can be retried.

Only `server_url` asks the user to approve the name and URL before anything
connects, so do not ask separately. Never ask for or accept an API key or token:
servers that need one are handed to a secure form on the card.

## Kinds of connection

- **Catalog, built-in and Composio apps**: connect by name only.
- **Custom MCP servers**: name plus a verified `server_url`, as above.
- **Connectors** (any CLI, REST API or SDK): the catalog ships ready-made ones, found by
  `find_integrations` and connected by name like any app (a near-miss name such as
  "flyio" reaches its connector). For a service with neither an integration nor an MCP
  server, bind `define_connector` and `fetch_webpages` with one `retrieve_tools` call by
  exact name, read the provider's docs, then call `define_connector`. It shows the user
  its connect card in the same run: never ask whether to set it up. A hit's
  `alternatives` lists other ways to reach the same provider; connect the hit itself.
- **Publishing a custom server**: get its id from `find_integrations` (source
  `custom`), then call `publish_integration` with that id. It asks the user to
  approve first, and the result returns the marketplace URL. The server must be
  connected and expose tools. `unpublish_integration` takes it down again.
- **Device MCP servers** (on the user's own computer): not connected through
  `connect_integration`. `list_devices` shows paired machines and the servers
  they expose; an online, synced server is activated like any other
  integration. To pair a machine use `add_device`, then `approve_device_pairing`.
- **Messaging platforms** (Telegram, WhatsApp, Discord, Slack as a chat channel,
  iMessage) are not integrations. Use `manage_linked_account`. If a name could
  mean either, such as Slack, ask which the user means unless context decides.

## After the card

- On a UI client the card carries the connect flow: tell the user to click it,
  and never paste a URL.
- On text-only surfaces (bots, background runs) the tool result contains a
  link: include it verbatim.
- Once the user says they connected, retry the original task. Do not call
  `connect_integration` again unless they report the card did not work.

## disconnect_integration

Only when the user explicitly asks to disconnect, remove or unlink an app. The
user is always asked to confirm. With several accounts, pass the one they meant
as `account`; the others stay connected. Never disconnect to "fix" a failing
integration: reconnect through `connect_integration(mode="reconnect")` instead.

## Per-integration instructions

When the user states a durable preference for one integration ("for Linear,
default to the Backend project"), use `get_user_instructions` then `update_user_instructions`, both with `scope` set
to the integration id (the save is a full replacement body). One-off requests are
not persisted. See skill `gaia-custom-instructions`.

## Failures and edge cases

- Unknown app and no official MCP server: do not fabricate a URL or claim it is
  connected; define it as a connector if it has a CLI, REST API or SDK.
- `expired` means it was connected and the grant died: reconnect, do not connect
  it as new.
- `created` means added but never authorized: treat it as not connected.
- Infrastructure errors from these tools are real failures: report them, do not
  paper over them with a different integration.
