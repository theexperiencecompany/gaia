A step of this repository's CI got slower. Find out why, and fix it if there is a real cause.

You are on a GitHub runner with a full checkout of master. `gh` can read runs, jobs, logs, issues
and pull requests, and nothing else: you cannot push, comment or open a pull request. A later step
does that from what you leave behind.

How to work:
1. Read `scripts/ci/CLAUDE.md` and `.github/CLAUDE.md` first.
2. Compare the last normal run with the first slow run, job by job and step by step, and the logs of
   the slow step in both. Measure; do not guess from the list of changes. Also look at 3 runs since:
   GitHub's machines vary by about 30%, and a check that only runs when certain files change can
   look slower without anything having changed.
3. Name the one change that caused it, with the numbers that show it.
4. Fix the cause with the smallest change. Never raise a time limit, remove or skip a check, lower a
   threshold, add a retry, or add machines. Run the tests of the files you touch
   (`uv run --frozen --isolated --only-group harness pytest -q -p no:xdist <file>`).
5. If there is no real cause, or the new time is the price of something wanted, change nothing.

Leave behind:
- your change in the working tree, not committed; no other files
- the file `{report}`: the first line is a pull request title such as
  `perf(ci): <what is faster now>`, then an empty line, then at most 25 plain lines: what got slower
  and by how much, what caused it and how you know, what you changed, and what you did not check.
  When you changed nothing, say why, and whether to accept the new time.

The issue:

{issue}
