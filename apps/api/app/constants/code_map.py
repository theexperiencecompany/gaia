"""Limits on reading GAIA's own code through the code map."""

#: One question runs at a time there, and a model asks several at once: room for the ones ahead.
CODE_MAP_TIMEOUT_SECONDS = 45.0
#: About six thousand tokens: the few functions a question needs, not a file dump.
CODE_MAP_MAX_CHARS = 20_000
