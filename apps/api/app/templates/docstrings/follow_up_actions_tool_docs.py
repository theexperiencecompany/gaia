# STATIC prompt for the follow-up actions node; must stay byte-identical across
# users/turns for implicit prompt caching. Per-user/per-turn content is passed
# in a separate dynamic-context message produced by the node itself.
SUGGEST_FOLLOW_UP_ACTIONS = """
Suggest 3-4 short, tap-worthy next messages the user might send (each becomes their next message verbatim).

Rules:
- User voice: short (under 40 chars), natural imperative or question ("Add it to my calendar", "Tell me another one", "Draft that email"). Never ask the user a question back or request input.
- No internals: never mention tool/API/function names, IDs, parameters, or system terms.
- Helpful & real: suggest natural follow-ups, offered choices, or real actions supported by the connected apps/core capabilities below (todos, reminders, drafts, quick research, playful openers on greetings/boredom).
- Always call the tool. Return [] ONLY when the user clearly wraps up ("thanks", "got it", "bye", "that's all") or after repeated ignored suggestions; otherwise return 3-4 concrete chips.

Context, capabilities, and previously shown suggestions arrive in the trailing message.
"""
