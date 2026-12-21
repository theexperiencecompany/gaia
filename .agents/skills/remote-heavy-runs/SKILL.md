---
name: remote-heavy-runs
description: Run a heavy lane (a test file with services, mutation, a full suite, a build) on another machine through Rex when this one is loaded, and get the result back. Covers picking the host, shipping uncommitted work with rex cp, running it in a visible tab, reading the outcome, and the mistakes that killed other agents' runs.
---

# Heavy runs on another machine, through Rex

When `uptime` here is high or the lane is long (mutation, a services suite, a
build), run it on another machine in a Rex tab the user can watch. Rex is the
only channel: it opens the shell, moves the files and shows the output. Never
use raw `ssh` for this work.

## 1. Pick the host

```bash
rex hosts                 # labels you can target with -S
rex hosts check           # which ones answer now
rex -S "<host>" ls        # its sessions; reuse one, never one per command
```

Check the host is not busy before you add work to it. Another agent may
already be running there, and two heavy runs on one box slow both:

```bash
rex -S "<host>" window ls -s <session>      # tabs named for other agents' lanes
```

## 2. One permanent checkout per host

Keep one clone per host (`~/gaia-runner`), with dependencies installed once,
instead of a fresh clone per task. It tracks `origin/master`; each run moves it
to your base and applies your diff on top.

First-time setup, typed into a tab on the host:

```bash
git clone --filter=blob:none https://github.com/theexperiencecompany/gaia.git ~/gaia-runner
cd ~/gaia-runner && for f in $(git ls-files '*mise.toml'); do mise trust -q "$f"; done
(cd apps/api && uv sync --frozen --group backend --group dev)
pnpm install --frozen-lockfile
```

`mise ci:local` needs the JS dependencies too. Step 4 reinstalls them
whenever the checkout's `pnpm-lock.yaml` differs from the one last installed,
whether the patch or a newer base changed it.

Never move or rename the checkout after that: the virtualenv's scripts carry
absolute paths, and `uv run pytest` then fails with `Failed to spawn: pytest`.
Delete `.venv` and sync again if it was moved.

## 3. Claim the host

The checkout, `~/run.patch` and `~/run.log` are shared by every run on the host,
so one agent at a time. Take the claim before you upload or touch any file, in
your own tab (step 5 shows how to open one). `mkdir` is atomic, so only one
agent wins:

```bash
mkdir ~/heavy-run.lock 2>/dev/null \
  && echo "$(date -u +%FT%TZ) <agent and lane>" > ~/heavy-run.lock/owner \
  && echo CLAIMED || { echo BUSY; cat ~/heavy-run.lock/owner; }
```

Hold it until you have read the result (step 6), which releases it.
On `BUSY`, wait and retry the claim, or use the other host. Do not touch the
files. Remove a lock only when its owner's tab is gone and nothing is running.

## 4. Ship your work: a patch over `rex cp`

Send the diff from your merge-base, which covers both commits and uncommitted
edits. Never push work in progress to a branch on GitHub just to move it: the
repo is public.

```bash
d=$(mktemp -d)                               # this run's own local files; reuse $d in step 6
base=$(git merge-base HEAD origin/master)
git add -N <new files>                       # so the diff includes them
git diff --binary "$base" > "$d/run.patch"
rex -S "<host>" cp "$d/run.patch" :run.patch      # beside the checkout, not in it
```

On the host:

```bash
cd ~/gaia-runner && git fetch -q origin && git checkout -q -f -B run <base sha> && git clean -fdq
[ -s ~/run.patch ] && git apply --index ~/run.patch    # an empty patch means nothing to apply
git status --short | wc -l
h=$(git hash-object pnpm-lock.yaml)
[ "$h" = "$(cat ~/.gaia-runner-pnpm 2>/dev/null)" ] \
  || { pnpm install --frozen-lockfile && echo "$h" > ~/.gaia-runner-pnpm; }
```

The marker lives outside the checkout so `git clean` cannot delete it.

`git clean` without `-x` keeps ignored files (`.venv`, `node_modules`,
`.env.worktree`), so the installed dependencies survive between runs. It does
delete untracked files, which is why the patch lives outside the checkout.

## 5. Run it in a named tab, logged to a file

```bash
rex -S "<host>" window new <Lane> -s <session> --focus=false   # Tests, Mutation-<pr>, ...
rex -S "<host>" send -w <window> 'exec bash'     # one known shell, so PIPESTATUS below is valid
rex -S "<host>" send-key -w <window> enter
rex -S "<host>" send -w <window> 'cd ~/gaia-runner && mise test:one:services <files> 2>&1 | tee ~/run.log; echo "EXIT=${PIPESTATUS[0]}"'
rex -S "<host>" send-key -w <window> enter
```

Use the repo's own lane commands (`mise test:one:services`,
`mise mutation:one`, `mise ci:local --only <lane>`). They start the host's
own test services, isolated from anything else running there.

## 6. Read the result

Wait with one background Bash call, not a foreground sleep loop. It stops when
the run prints `EXIT=` and a number (an empty code never counts), when the tab
is gone, or at the deadline, and every one of those paths releases the claim:

```bash
release() { rex -S "<host>" run --wait -- sh -c 'rm -rf "$HOME/heavy-run.lock"'; }
trap release EXIT
deadline=$((SECONDS + 3600))
while true; do
  out=$(rex -S "<host>" capture -w <window> --trim) || { echo "tab gone"; exit 1; }
  grep -Eq '^EXIT=[0-9]+' <<<"$out" && break
  [ "$SECONDS" -ge "$deadline" ] && { echo "timed out"; exit 1; }
  sleep 20
done
tail -30 <<<"$out"
rex -S "<host>" cp :run.log "$d/run.log"     # the whole log, when you need it
```

Close your tab afterwards.

## Never

- **Restart or update a host's Rex server while any pane on it is running
  something.** A restart ends every process in every pane. One restart killed
  another agent's mutation run this way. Hosts update themselves: see below.
- **Touch a host's always-on services** (its own Postgres, Redis, launchd
  agents or systemd units). Lanes use test services the lane command starts.
- **Send input to a tab another agent owns.** Make your own tab.
- **Close tabs you did not open.** Close your own when the lane is done.

## Gotchas

- Keys use Rex's binding syntax: `ctrl+c`, not `ctrl-c`.
- A first command in a new checkout can stop at a `mise trust` prompt, which
  swallows the next line you send. Trust every `mise.toml` in the repo first
  (step 2), not only the root one.
- A non-login tab may lack Homebrew on `PATH` on macOS. Prefix the command with
  `export PATH=/opt/homebrew/bin:$HOME/.local/bin:$PATH`.
- `rex cp` failing with `block flavor not found: "com.superlogical.fs.fs"`
  means that host's Rex server is too old. See below.

## Keeping hosts current

Every host installs Rex updates on its own, and an hourly job moves its server
onto the new version only when no pane is busy
(`~/.local/bin/rex-restart-if-stale`, which prints why it acted or waited):

- macOS: the app's own updater installs new builds. The app must live where
  its account can write (`~/Applications`), or every update fails silently. A
  launchd agent (`com.superlogical.rex.restart-if-stale`, log in
  `~/Library/Logs/`) runs the job.
- Linux: `unattended-upgrades` installs the `rex` package from
  pkgs.superlogical.com (`/etc/apt/apt.conf.d/52rex-unattended-upgrades`). The
  systemd user timer `rex-restart-if-stale.timer` runs the job.

## This team's hosts

| Host label | Account | Checkout | Notes |
|---|---|---|---|
| `Macbook M4` | `gaia` (non-admin) | `~/gaia-runner` | Idle most of the time. Its Postgres, Redis and `com.gaia.*` launchd agents are always-on services: leave them alone. |
| `gaia-home-server` | `aryan` | none yet | Runs docker and the merge queue's sandbox. Check it is idle first, and prefer the M4. |
