"""An MCP OAuth callback completes only for the user who started the flow, or the browser it was opened in.

Rule: whoever completes a flow is the signed-in starter, or (with no session) the browser holding
the nonce the flow was bound to when it opened; a signed-in other user and a different browser are refused.
Why: otherwise a provider link someone else started would attach the clicker's account to the
starter's integration (or the starter's grant to the clicker).

Code (apps/api/app/api/v1/endpoints/mcp.py:178 mcp_oauth_callback), one atomic step each:
  open      api/v1/endpoints/integrations/config.py:216 bind_oauth_state_to_browser: the opening browser keeps the nonce
  callback  mcp.py:215-229 the owner of the state (resolve_oauth_state_owner), then started_here: the
            signed-in user is the owner, or with no session the cookie nonce matches the binding
"""

from typing import Literal

bound = ""  # "" | b1 | b2: the browser the flow is bound to
completed = False
stranger_completed = False


def open_flow(browser: Literal["b1", "b2"]) -> None:
    global bound
    bound = browser


def callback(who: Literal["owner", "other", "b1", "b2"]) -> None:
    global completed, stranger_completed
    if who == "owner" or (who != "other" and bound == who):
        completed = True
        stranger_completed = stranger_completed or not (who == "owner" or bound == who)


def no_stranger_completes() -> bool:
    return not stranger_completed
