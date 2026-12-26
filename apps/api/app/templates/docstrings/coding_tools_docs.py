"""Docstrings for the persistent coding tools (bash / read / write / edit).

All four tools operate inside the user's persistent E2B sandbox. The
sandbox's /workspace is backed by Cloudflare R2 via JuiceFS, so files,
installed packages, and any state created by the agent survive across
conversations.
"""

BASH_TOOL = """Run a shell command in the user's persistent sandbox (Python, Node.js, Linux tools; pip/npm persist, no sudo, no interactive TTY).
Dirs (`./GUIDE.md`): `./scratch/` work, `./user-uploaded/` read-only (copy first), `./artifacts/` shown to user (HTML/MD/images inline, else download).
Never use bash to read, write, append, list, or search files (use instant `read`/`write`/`edit`/`grep`/`query_json`; bash spins up a slow sandbox).
Code mode (batch calls in one script to save context): `from gaia import execute, schema`; `execute(tool_name, data)` returns parsed JSON or raises `GaiaToolError`. Get args from `retrieve_tools` first; call `schema(tool_name)` or read `/workspace/.gaia/tools/<TOOL_NAME>.json` before assuming output shapes. "No module named 'gaia'" means use `execute` tool instead.
Sandbox runs (`run_todo_id`): launches detached coding agent (Claude Code/OpenCode) subscribed to that todo. Read `gaia-delegate-long-work` + agent skill first; disabled flag/unknown todo fails loudly.
Returns `exit_code`, stdout, stderr (capped ~20 KB; full log `/workspace/.gaia/runs/{run_id}.log`), or `{pid, log_path}` if `background=True`."""

READ_TOOL = """Read a workspace file with line numbers (relative to session root or absolute). Images (png/jpg/jpeg/webp/gif) return as image/description (`offset`/`limit` ignored). `offset`: 1-indexed start (0=start); `limit`: max lines (default 400)."""

WRITE_TOOL = """Write full content to a workspace file, overwriting if present and creating parent dirs. Refuses outside workspace and `./user-uploaded/` (read-only). Use `edit` for partial changes. Files under `./artifacts/` surface in chat (HTML/MD/images inline, else download)."""

EDIT_TOOL = """Exact string replacement inside an existing workspace file. `old_string` must match verbatim and be unique unless `replace_all=True`. Refuses `./user-uploaded/` (read-only)."""

QUERY_JSON_TOOL = """Read-only query on one JSON/JSONL workspace file (filter, project, sort, count, dedupe, group) to mine offloaded payloads without reading whole files. Use `grep` for regex/free text. Returns JSONL, `{"count": N}`, grouped counts, or "(no matches)"."""

GREP_TOOL = """Read-only extended-regex search in ONE workspace file (set `ignore_case=True` for `-i`). Returns `line:text` or "(no matches)"."""
