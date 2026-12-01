"""Tool descriptions for the vault tools."""

LIST_VAULT_ITEMS = """
VAULT: List the secrets the user keeps in their vault: logins, API keys and notes.

Each item shows its id, name, kind, the sites it is used on, whether it has a 2FA key, and
the sites the user already approved. Values are never shown, to you or anyone: use an
item by its name in browser_task's or bash's secrets, and GAIA puts the value in at the
point of use. A login is typed only on its exact site (and its subdomains only if the user
chose that). Setting a key or note in bash asks the user every time, showing the exact
command; once approved, that command can read the value, so only set it where it is needed.

Returns:
    str: One line per item, or that the vault is empty.
"""

ASK_TO_SAVE = """
VAULT: Ask the user to save a secret GAIA needs: a login for a site, an API key, or a note.

Use it when a task needs the user's own password or key and the vault does not hold one
(check list_vault_items first): "log into X for me" with no login saved for X is this case,
and it comes before the browser's live handoff, which is for a user who says they will type
it themselves. The user gets a card in the app, or a short link in a chat app, and types the value
on a GAIA page; it never passes through the chat or you. The task resumes by itself once
they save it, so never ask them to paste a secret into chat, and do not retry the task this
run.

Args:
    kind (str): "login" (a username and password for a site), "api_key", or "note".
    name (str): What the item is called in the vault, e.g. "GitHub" or "OpenAI API key".
    reason (str): One short line the page shows: what GAIA will use it for, e.g.
        "to sign in to GitHub and star the repo for you".
    site (str, optional): The site a login signs in to (required for a login), or the
        host an API key is only ever typed on. Leave it out for a key used in bash.
    with_totp (bool): Also ask for the site's 2FA setup key, so GAIA can make the codes.

Returns:
    str: What the user was shown, and what to do until they save it.
"""
