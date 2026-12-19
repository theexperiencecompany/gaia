# @gaia/bot-harness (`gaia-sim`)

A fifth `BaseBotAdapter` that drives the **real** shared GAIA bot pipeline while
emulating a platform and recording a JSONL transcript — no real Discord / Slack
/ Telegram / WhatsApp connection.

**Fidelity contract:** emulating platform X pulls X's real `PLATFORM_LIMITS`,
`STREAMING_DEFAULTS`, and markdown converter from `@gaia/shared`, and
authenticates to the backend as X (`X-Bot-Platform: X`) via the real
`GaiaClient`. The harness never keeps its own behavior tables. The conformance
suite (`apps/bots/__tests__/harness/`) fails CI the moment harness output
diverges from the real adapter's.

## CLI

```bash
# one-shot: mint + link a dev user, inject one message, print + write the transcript
nx run bot-harness:sim -- send --emulate telegram --user "$DEV_USER" --out t.jsonl "remind me tomorrow"

# multi-turn scenario with transcript assertions
nx run bot-harness:sim -- run apps/bots/harness/scenarios/plain-reply.yaml --out run.jsonl
```

`gaia-sim serve --emulate telegram --control-port <port> --out t.jsonl` keeps one
bot up for every user until SIGTERM, for a driver that sends each message itself
(`POST /messages {platformUserId, text, channelId?}`, `POST /settle`). The API's
browser stack tier (`apps/api/tests/integration/real/browser/_stack/bot.py`)
drives it so its chats are what the real follower renders.

Flags: `--emulate <discord|slack|telegram|whatsapp>`, `--user <email>`,
`--out <file>` (optional), `--api <url>` (default `$GAIA_API_URL` →
`http://localhost:$API_PORT` → `:8000`), `--channel <id>` (optional),
`--settle <ms>` (see below). Both env vars come from `.env.worktree`, so a
worktree targets its own API unattended.

Requires a running API (real LLM or the `dev --sim` scripted stub) and the same
`apps/bots/.env` a real bot uses (`GAIA_API_URL`, `GAIA_BOT_API_KEY`,
`FRONTEND_URL`, `BOT_LOG_HASH_SECRET`). Set `RABBITMQ_URL` to record
proactive `outbound-delivery` events through the real outbound consumer.

### `--settle <ms>` — for deliveries that still come through the outbound queue

A chat message is posted and its conversation followed until it is idle: the
reply, a background executor's result and the reactions all arrive on the
conversation's events stream, and the harness waits for them on its own.
Workflow and todo deliveries and approval prompts still come through the
platform's outbound queue. Without a settle window the harness shuts its
consumer down before they land, so they are not lost but *stranded* in the
durable queue — the next `gaia-sim` boot drains them into an unrelated
transcript, where they show up at `t≈50ms` belonging to nobody.

```bash
# keep the outbound consumer alive 20s after the conversation goes idle
nx run bot-harness:sim -- send --emulate telegram --user "$DEV_USER" \
  --settle 20000 --out t.jsonl "did those land in todoist?"
```

Scenarios set it per file (`settleMs: 20000`) or per turn (`settleMs:` on the
turn); `--settle` overrides both. It defaults to `0`, and the CLI warns when a
run has a broker but no settle window. In a scenario it is an upper bound: the
turn ends as soon as its `expect` holds and `quietMs` (default 5000) passes with
no new event. A turn that expects only an absence sets `quietMs` to the time the
unwanted delivery could take to arrive.

See the `driving-gaia` skill (§6) for the full end-to-end recipe.
