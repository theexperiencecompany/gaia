---
name: real-telegram
description: Talk to the local GAIA dev bot from the founder's real Telegram account with tgsend, to see how a change reads to a person on a real chat platform. Use for a final check of bot-visible behaviour with real models, after the sim stack and tests pass. Not for plumbing checks or repeated runs.
---

# Real Telegram

`~/.local/share/gaia-tg/tgsend.py` sends messages from the founder's own Telegram account to
`@gaia_dev_e2e_8842_bot` and reads the replies. Everything appears live in the founder's
Telegram. Its README is `~/.local/share/gaia-tg/README.md`.

## How it differs from the sim stack

| | `gaia-sim` / `mise dev --sim` | Real Telegram (this skill) |
|---|---|---|
| Platform | emulated Telegram limits, JSONL transcript | the real Telegram servers and app |
| Who sends | a script | the founder's account; they see every message |
| Model | scripted stub, free, deterministic | real models, billed, varies per run |
| Proves | plumbing: tool flow, splitting, formatting | what a real model does and how it reads to a person |

Use the sim for iteration. Use this skill once, at the end, to look at the real thing.
Don't run it in a loop: each message lands in the founder's chat and costs model money.
A handful of messages per check is right; dozens is wrong.

## Setup (in this order, no detours)

Run every command below from the repo root through `mise exec --`: that is what loads this
worktree's `.env.worktree` (its ports and `MONGO_DB_NAME`) and `DEV_USER` into the shell.

1. Stack up with real models, in its own terminal (it stays in the foreground):
   `mise infisical -- dev --agent`. Wait until the API answers before going on:

       mise exec -- sh -c 'until curl -sf "http://localhost:${API_PORT:-8000}/health/ready" >/dev/null; do sleep 2; done'

2. Make the dev user Pro: `mise seed`. Without it the bot answers "This platform is part of GAIA Pro".
3. Link the founder's Telegram account (id `6222050155`) to the dev user in this worktree's DB.
   The API reads `MONGO_DB_NAME`, and `GAIA` when it is unset:

       mise exec -- sh -c 'mongosh --quiet "mongodb://localhost:27017/${MONGO_DB_NAME:-GAIA}" --eval "
         const other = db.users.findOne({\"platform_links.telegram.id\": \"6222050155\", email: {\$ne: \"$DEV_USER\"}}, {email: 1});
         if (other) throw new Error(\"Telegram 6222050155 is linked to \" + other.email + \": unlink it there first\");
         const r = db.users.updateOne({email: \"$DEV_USER\"}, {\$set: {\"platform_links.telegram\": {id: \"6222050155\"}}});
         if (r.matchedCount !== 1) throw new Error(\"no user $DEV_USER: run mise seed first\");
         print(\"linked $DEV_USER\");"'

   It stops, naming the user, when another account in this DB already holds the link; unlink that
   one (`$unset: {"platform_links.telegram": ""}` on its email) and rerun. Without a link the bot
   answers "Your Telegram account isn't linked to GAIA yet".
4. Start exactly one bot: a second one gets a Telegram 409 and sits idle while the old one answers.
   Check first; this lists every bot process, `tsx watch` ones from `mise dev:bots` included, with
   the directory it runs in, and any under `apps/bots/telegram` must be stopped:

       for p in $(pgrep -f "src/index.ts"); do echo "$p $(lsof -a -d cwd -p "$p" -Fn | sed -n 's/^n//p')"; done

   Then run the bot's own Nx target, which gives it this worktree's port:

       mise exec -- scripts/dev/infisical-run.sh pnpm nx run bot-telegram:dev > /tmp/bot.log 2>&1 &

## Send and read

    alias tgsend='uv run --with telethon python ~/.local/share/gaia-tg/tgsend.py'
    tgsend send "/new"                  # start each scenario fresh
    tgsend send "your task"
    tgsend replies --wait 120           # returns ~5 s after the replies stop changing
    tgsend last 10

## Credentials: leave them alone

tgsend reads `agent/TELEGRAM_API_ID`, `agent/TELEGRAM_API_HASH` and `agent/TELEGRAM_PHONE`
with `security find-generic-password` itself. Those items were created by `security`, so
that read is silent. Don't route it through `ask-secret` or read them yourself: that shows
the founder a macOS Keychain dialog they will dismiss. They are not in Infisical (only
`TELEGRAM_BOT_TOKEN` is). If tgsend works, don't touch them.

## Clean up

Stop the bot you started when you are done.
