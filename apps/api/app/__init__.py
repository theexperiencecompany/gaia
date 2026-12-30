import os

# No app or third-party import here on purpose. The stackprinter excepthook moved to the
# entrypoints (app/main.py, app/worker.py): importing it here pulled numpy
# (86 modules, ~0.5 s) into every importer of every app module.

# mcp_use builds its own Langfuse client on import, and the SDK keeps the first one per key:
# ours (exporter, timeout, batch size) was ignored. Must be set before anything imports mcp_use.
os.environ["MCP_USE_LANGFUSE"] = "false"

# mcp_use reports each server a user connects and every uncaught error to its makers unless told not to.
os.environ["MCP_USE_ANONYMIZED_TELEMETRY"] = "false"
