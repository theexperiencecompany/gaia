"""An MCP OAuth callback completes only for the user who started the flow, or the browser it was opened in.

Rule: whoever completes a flow is the signed-in starter, or the browser holding the nonce the flow
was bound to when it opened, whoever is signed in there; any other user or browser is refused.
Why: otherwise a provider link someone else started would attach the clicker's account to the
starter's integration (or the starter's grant to the clicker).

Code (apps/api/app/api/v1/endpoints/mcp.py:181 mcp_oauth_callback), one atomic step each:
  open      api/v1/endpoints/integrations/config.py:367 bind_oauth_state_to_browser: the opening browser keeps the nonce
  callback  mcp.py:218-229 the owner of the state (resolve_oauth_state_owner), then finished_by_starter:
            the signed-in user is the owner, or the cookie nonce matches the binding
"""

from typing import Literal

bound = ""  # "" | b1 | b2: the browser the flow is bound to
completed = False
stranger_completed = False


def open_flow(browser: Literal["b1", "b2"]) -> None:
    global bound
    bound = browser


# other_b1: someone else signed in, in browser b1; "other" carries no cookie at all.
def callback(who: Literal["owner", "other", "other_b1", "b1", "b2"]) -> None:
    global completed, stranger_completed
    if who == "owner" or bound == who or (who == "other_b1" and bound == "b1"):
        completed = True
        stranger_completed = stranger_completed or not (
            who == "owner" or bound == who or (who == "other_b1" and bound == "b1")
        )


def no_stranger_completes() -> bool:
    return not stranger_completed
