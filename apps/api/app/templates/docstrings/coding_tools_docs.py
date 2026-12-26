"""Docstrings for the persistent coding tools (bash / read / write / edit).

All four tools operate inside the user's persistent E2B sandbox. The
sandbox's /workspace is backed by Cloudflare R2 via JuiceFS, so files,
installed packages, and any state created by the agent survive across
conversations.
"""

BASH_TOOL = """
Run a shell command inside the user's persistent coding sandbox.

It runs in your session's directory by default, with Python, Node.js and common Linux
tools. What you install with `pip install` or `npm install` persists across conversations;
there is no `sudo`, so use the language package managers.

In your session (`./GUIDE.md` has the conventions in full):
- `./scratch/` holds intermediate work.
- `./user-uploaded/` is read-only: copy a file to `./scratch/` before changing it.
- `./artifacts/` is shown to the user in the chat: HTML, Markdown and images inline, other
  types as download cards.

Use it to run scripts, install packages, inspect the filesystem, use git, and for pipelines.
Not to see one file (`read`), write a whole one (`write`) or change part of one (`edit`), nor
for interactive commands that need a TTY, which hang.

GAIA TOOLS FROM SCRIPTS (code mode):
    from gaia import execute
    emails = execute("GMAIL_FETCH_EMAILS", {"max_results": 50})
`execute(tool_name, data)` returns the tool's parsed JSON, or raises GaiaToolError with the
exact validation errors: fix `data` and rerun. Get a tool's args from retrieve_tools first.
When its doc has no Returns line, or a depth-collapsed one, call `schema(tool_name)` (also in
gaia) or read /workspace/.gaia/tools/<TOOL_NAME>.json before using its output; never guess
shapes. Prefer ONE script that fetches, filters, acts and prints a short summary, so large
payloads stay out of the conversation. Calls are budgeted per bash run: batch them. "No module
named 'gaia'" means code mode is off here: use the execute tool instead.

SANDBOX RUNS (run_todo_id): launches a coding agent (Claude Code, OpenCode) that outlives this
turn, and subscribes that todo to it, so every event the agent reports wakes the todo. Read
the gaia-delegate-long-work skill first, then the agent's own (claude-code-run-task or
opencode-run-task) for its launch and resume lines. A flag that is off, an unknown todo or a
seed failure returns a loud error and runs nothing.

Returns `exit_code`, stdout and stderr (capped at ~20 KB; the full output is in
`/workspace/.gaia/runs/{run_id}.log`), or `{pid, log_path}` for a background command.

Examples:
- bash("python script.py", cwd="/workspace/project", timeout=60)
- bash("python server.py", background=True)
"""

READ_TOOL = """
Read a file from the persistent workspace.

Returns the file's contents with line numbers (cat -n style). Use this to
inspect code you've written, uploaded files, or data. The file must be inside
the workspace.

Image files (png, jpg, jpeg, webp, gif) are returned as the actual image when
the model can view images, or as a detailed text description otherwise;
`offset`/`limit` are ignored for images.

PARAMETERS:
- path (str): Workspace path. Relative paths resolve against your session
  root (e.g. `user-uploaded/data.csv`, `scratch/out.txt`); absolute paths
  also work.
- offset (int): Optional starting line (1-indexed). Default 0 = start of file.
- limit (int): Max lines to return. Default 2000.

OUTPUT:
File contents with `   1\\tfirst line\\n   2\\tsecond line\\n …` formatting.
If the file is larger than `limit` lines, a footer indicates the remaining
range so you can call again with `offset`. Images return the image itself
(or its description) instead of numbered lines.

EXAMPLES:
✅ read("script.py")
✅ read("data/large.csv", offset=1000, limit=200)
✅ read("user-uploaded/photo.jpg")
"""

WRITE_TOOL = """
Write content to a file in the persistent workspace, overwriting if it exists.

Creates parent directories as needed. Refuses to write outside the workspace.
Use `edit` if you want to change part of an existing file: `write` always
replaces the whole file.

PARAMETERS:
- path (str): Workspace path. Relative paths resolve against your session
  root. Writing into `./user-uploaded/` is rejected (read-only); copy to
  `./scratch/` first.
- content (str): Full file contents.

EXAMPLES:
✅ write("script.py", "print('hello')\\n")
✅ write("data/config.json", '{"key": "value"}')
✅ write("artifacts/report.html", "<h1>Done</h1>")

Files written under `./artifacts/` are surfaced to the user through the
chat UI: HTML, Markdown, and images render inline; other types appear as
download cards.
"""

EDIT_TOOL = """
Replace a string inside an existing file in the workspace.

The replacement is exact: `old_string` must appear verbatim in the file. By
default it must appear exactly once; set `replace_all=True` to replace every
occurrence (e.g. renaming a variable).

PARAMETERS:
- path (str): Path to an existing workspace file. Relative paths resolve
  against your session root. Editing `./user-uploaded/` is rejected
  (read-only); copy to `./scratch/` first.
- old_string (str): The exact text to replace. Include enough context to make
  it unique.
- new_string (str): Text to substitute. May be empty (to delete the match).
- replace_all (bool): If true, replaces every occurrence. Default false.

ERRORS:
- "File not found": path doesn't exist
- "old_string not found": verbatim match failed; re-read the file
- "old_string appears N times": disambiguate by adding context, or pass
  `replace_all=True`

EXAMPLES:
✅ edit("config.py", "DEBUG = False", "DEBUG = True")
✅ edit("script.py", "old_name", "new_name", replace_all=True)
"""

QUERY_JSON_TOOL = """
Query a single JSON or JSONL workspace file: filter, project, sort, count, dedupe, group.

For mining a file a tool offloaded (a large Gmail fetch writes JSONL, one record a line)
without reading it back into context. Read-only. For regex or free text, use `grep`.

Returns matching records as JSONL, {"count": N}, or grouped counts; "(no matches)" when
nothing matches; truncated with a note when very large.

Examples:
- query_json("gmail/inbox.jsonl", where=[{"field":"from","op":"contains","value":"github"}], fields=["subject","from"])
- query_json("gmail/inbox.jsonl", where=[{"field":"isRead","op":"is_false"}], count_only=True)
- query_json("gmail/inbox.jsonl", sort_by="time", limit=5, fields=["subject"])
- query_json("gmail/inbox.jsonl", group_count_by="from")
"""

GREP_TOOL = """
Search a single workspace file for a pattern with grep.

Built for mining offloaded files when you only need the matching lines, instead
of reading the whole file back into context. Read-only; searches ONE file.

PARAMETERS:
- pattern (str): An extended regular expression (or literal text) to match:
  `job|recruit|hiring` matches any of the three.
- path (str): Workspace path to ONE file. Relative paths resolve against your
  session root; absolute `/workspace/...` paths also work.
- ignore_case (bool): If true (-i), match case-insensitively. Default false.

OUTPUT:
Matching lines prefixed with their 1-indexed line number (`12:matched text`),
or "(no matches)" when nothing matches. Truncated with a note if very large.

EXAMPLES:
- grep("ERROR", "scratch/run.log")
- grep("invoice", "gmail/inbox_summary.jsonl", ignore_case=True)
"""
