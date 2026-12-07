"""Browser automation: gaia-browser-host sessions the executor drives itself.

The executor's browser tools (app/agents/tools/browser_tools.py) are the
only entry point; live.py is the browser they drive, and python_cell.py runs
the executor's Python on it in the user's sandbox, through the host's gated CDP route.
"""
