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

1. Stack up with real models: `mise infisical -- dev --agent` (API + web for this worktree).
2. Make the dev user Pro: `mise seed`. Without it the bot answers "This platform is part of GAIA Pro".
3. Link the founder's Telegram account to the dev user in this worktree's DB
   (`MONGO_DB_NAME` in `.env.worktree`). The founder's Telegram id is `6222050155`:

       mongosh --quiet "mongodb://localhost:27017/$MONGO_DB_NAME" --eval \
         'db.users.updateOne({email:"delivered+dev@resend.dev"},{$set:{"platform_links.telegram":{id:"6222050155"}}})'

   Without it the bot answers "Your Telegram account isn't linked to GAIA yet".
4. Start exactly one bot (a second one gets a Telegram 409). Check first with
   `pgrep -fl "tsx src/index.ts"`, then from the repo root:

       mise exec -- scripts/dev/infisical-run.sh pnpm --dir apps/bots/telegram exec tsx src/index.ts > /tmp/bot.log 2>&1 &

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
