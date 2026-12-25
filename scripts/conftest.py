"""No harness test acts on the repository it was started from.

Inside a git hook, git points every `git` call at the repository that ran it, so a
test's own `git init` and `git config` landed there: one turned the repository every
worktree shares bare and set its author to the test's.
"""

from __future__ import annotations

import os
import subprocess

for variable in subprocess.run(
    ["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True, check=True
).stdout.split():
    os.environ.pop(variable, None)
