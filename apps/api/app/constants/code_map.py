"""Limits on reading GAIA's own code through the code map."""

CODE_MAP_TIMEOUT_SECONDS = 25.0
#: About six thousand tokens: the few functions a question needs, not a file dump.
CODE_MAP_MAX_CHARS = 20_000
