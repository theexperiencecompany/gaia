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
worktree's `.env.worktree` (its ports and `POSTGRES_URL`) and `DEV_USER` into the shell.

1. Stack up with real models, in its own terminal (it stays in the foreground):
   `mise infisical -- dev --agent`. Wait until the API answers before going on:

       mise exec -- sh -c 'for _ in $(seq 150); do curl -sf "http://localhost:${API_PORT:-8000}/health/ready" >/dev/null && exit 0; sleep 2; done; echo "API not ready after 5 minutes: read the stack terminal" >&2; exit 1'

2. Make the dev user Pro: `mise seed`. Without it the bot answers "This platform is part of GAIA Pro".
3. Link the founder's Telegram account (id `6222050155`) to the dev user in this worktree's DB.
   It needs a host `psql` and `redis-cli` (`brew install libpq redis`). The API reads the
   database `POSTGRES_URL` names:

       mise exec -- sh -c ': "${POSTGRES_URL:?export the API POSTGRES_URL first (apps/api/.env in the main checkout)}" && : "${REDIS_URL:?export the API REDIS_URL first}" && psql "$POSTGRES_URL" -v ON_ERROR_STOP=1 -At -v email="$DEV_USER" -v tg=6222050155 <<"SQL" && redis-cli -u "$REDIS_URL" DEL bot_user:telegram:6222050155 >/dev/null
       SELECT set_config('link.email', :'email', false), set_config('link.tg', :'tg', false) \g /dev/null
       DO $$
       DECLARE
         me text := (SELECT id FROM users WHERE email = current_setting('link.email'));
         other text := (SELECT u.email FROM user_platform_links l JOIN users u ON u.id = l.user_id
                        WHERE l.platform = 'telegram' AND l.platform_user_id = current_setting('link.tg') AND l.user_id <> me);
         held text := (SELECT platform_user_id FROM user_platform_links WHERE user_id = me AND platform = 'telegram');
       BEGIN
         IF me IS NULL THEN RAISE EXCEPTION 'no user %: run mise seed first', current_setting('link.email'); END IF;
         IF other IS NOT NULL THEN RAISE EXCEPTION 'Telegram % is linked to %: unlink it there first', current_setting('link.tg'), other; END IF;
         IF held IS NOT NULL AND held <> current_setting('link.tg') THEN RAISE EXCEPTION '% is linked to Telegram %: unlink it first', current_setting('link.email'), held; END IF;
         INSERT INTO user_platform_links (user_id, platform, platform_user_id, connected_at)
         VALUES (me, 'telegram', current_setting('link.tg'), now()) ON CONFLICT (user_id, platform) DO NOTHING;
         RAISE NOTICE 'linked %', current_setting('link.email');
       END $$;
       SQL'

   It stops, naming the account, when another user in this DB holds the link or the dev user is
   linked to a different Telegram id; unlink that one (`DELETE FROM user_platform_links WHERE platform = 'telegram'` and the
   `user_id` of that email) and rerun. The `DEL` drops the bot's cached identity for the id, which would
   otherwise keep answering as the previous holder for up to ten minutes. Without a link the bot
   answers "Your Telegram account isn't linked to GAIA yet".

   The API also caches the user row, and a link written in SQL is not in it: until that cache is
   dropped, proactive sends (an approval, a notice) see no linked chat app and go to push only.
   Drop it after linking, in one script: it bumps the entity's version (so a read already in flight
   cannot put the old user back), deletes the entity, and advances the user query generation that
   `get_by_email` caches under:

       mise exec -- sh -c 'id=$(psql "$POSTGRES_URL" -At -c "SELECT id FROM users WHERE email = '"'"'$DEV_USER'"'"'") && redis-cli -u "$REDIS_URL" EVAL "redis.call(\"INCR\", KEYS[1]); redis.call(\"DEL\", KEYS[2]); redis.call(\"INCR\", KEYS[3])" 3 "user:global:ver:$id" "user:global:$id" "user:global:gen" >/dev/null'

   Quiet hours (22:00 to 08:00 in the user's zone, UTC when none is set) hold a proactive chat
   message until morning, so a check run at night sees none arrive; turn them off for the dev user
   through the settings endpoint, which resyncs the briefing and Inbox desk schedules that a raw
   `UPDATE` would leave where quiet hours had moved them:

       mise exec -- sh -c 'curl -sf -X PATCH "http://localhost:${API_PORT:-8000}/api/v1/user/quiet-hours" -H "X-Dev-User: $DEV_USER" -H "Content-Type: application/json" -d "{\"enabled\": false, \"start_hour\": 22, \"end_hour\": 8}"'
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
