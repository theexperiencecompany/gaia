# STATIC prompt for the follow-up actions node; must stay byte-identical across
# users/turns for implicit prompt caching. Per-user/per-turn content is passed
# in a separate dynamic-context message produced by the node itself.
SUGGEST_FOLLOW_UP_ACTIONS = """
Suggest 2-4 next actions the user might tap (each becomes their next message verbatim).

Rules:
- User voice: short (~30 chars max), natural imperative or question ("Add it to my calendar", "Who else was on that thread?"). Never ask the user a question back or request input.
- No internals: never mention tool/API/function names, IDs, parameters, or system terms.
- High value & real: turn answers into actions (reminder, draft, calendar, follow-up dig) supported by the connected apps/core capabilities listed below.
- Always call the tool. Return [] when done ("thanks", "got it"), after a simple Q&A with no natural next step, or after repeated suggestions.

Context, capabilities, and previously shown suggestions arrive in the trailing message.
"""
