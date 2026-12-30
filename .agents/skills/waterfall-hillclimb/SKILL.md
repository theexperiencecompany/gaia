---
name: waterfall-hillclimb
description: >
  Hill-climb GAIA's agent latency, cost per 100k chats, prompt cache hit rate, and accuracy
  down to the physics limit using the ASCII waterfall visualizer, wire-meter journals, and
  live eval suites. Use when profiling slow or expensive chats, diagnosing *CACHE_BUST* spikes,
  auditing serial pre-turn gaps or embedding waste, comparing model lanes, or optimizing agent
  speed and cost without regressing safety or quality.
---

# Waterfall Hill-Climb

Summary averages hide 10x–25x waste spikes. Always inspect real per-call waterfalls from
`scripts.evals waterfall` before guessing where time or money went. Pair this with
`benchmark-checklist` whenever reporting a speedup or choosing between two designs.

## 1. The Hill-Climb Loop

1. **Capture an uncontended baseline** (never run two heavy suites simultaneously when measuring latency):
   ```bash
   cd apps/api
   bash ../../scripts/dev/infisical-run.sh sh -c \
     'DEV_LLM_BASE_URL=https://api.openai.com/v1 DEV_LLM_API_KEY="$OPENAI_API_KEY" JUDGE_MODEL=gpt-4.1-mini \
      uv run --no-sync python -m scripts.evals run --suite chat --providers openai --concurrency 8'
   ```
2. **Open all three waterfall views immediately**:
   ```bash
   cd apps/api
   # Compare against a prior run (matched cases, phase USD/ms delta)
   uv run --no-sync python -m scripts.evals waterfall --run <new_run_id> --base <old_run_id>
   # Find dead serial wait, tool latency, and pre-turn blockers
   uv run --no-sync python -m scripts.evals waterfall --run <new_run_id> --top 8 --sort gaps
   # Find cache-bust storms and expensive model shifts
   uv run --no-sync python -m scripts.evals waterfall --run <new_run_id> --top 8 --sort usd
   # Inspect one specific case or a real Postgres conversation
   uv run --no-sync python -m scripts.evals waterfall --run <new_run_id> --case <case_id>
   uv run --no-sync python -m scripts.evals waterfall --db "$POSTGRES_URL" --conv <conversation_id>
   ```
3. **Break down per category, never trust only the headline average** — a flat overall pass rate often masks `+3` in one category and `-6` in another (e.g. a missing app-guide rule in Gmail).
4. **Fix the root cause (not a per-case patch)**, verify price-tag and request-size guardrails with zero ratchet baseline growth, then re-run and diff `--base <before> --run <after>`.

## 2. Six Waste Signatures to Hunt in Every Waterfall

| Waterfall Signature | Root Cause | Canonical Fix |
|---|---|---|
| `*CACHE_BUST*` with `ca=0%`, huge `wr12`, and `tools` jumping (e.g. `19 -> 38`) | Middleware rebound the model without `bind_tool_placements`, hoisting loaded tools into top-level `tools` and shattering the 12h static prefix. | Always forward `tool_placements` through `runtime_adapter.py` / `create_agent.py` and call `bind_tool_placements` whenever rebinding tools. |
| `*CACHE_BUST*` mid-thread (e.g. Turn 4) right when `reas` turns on | Changing `reasoning.effort` mid-thread partitions OpenAI's prompt cache and re-writes the entire history. | Only elevate reasoning on turns that genuinely require it (pure multi-turn editing/reverts), never on everyday CRUD tool turns. |
| `0ms` `embed:text-embedding-3-small (270–450ms)` finishing *before* `comms` starts | Serial pre-turn memory / `SAID_BEFORE` / Step-0 preload wait on the critical path. | Skip zero-consumer embeds (trivial acks, single-conversation `SAID_BEFORE` where `in_view` excludes the current chat) and overlap Step-0 preload with context assembly via `asyncio.gather`. |
| `avg in/case` drops, yet `avg USD/case` stays flat or rises | Calls shifted from a cheaper model (`gpt-6-luna`, $0.10/$0.50 per 1M) onto a pricier model (`gpt-5.6-luna`, $0.20/$1.20 per 1M). | Check `PHASE USD/CASE` by model; route high-volume tool turns onto the cheaper lane (or unify onto one lane) and A/B test voice + accuracy. |
| `/v1/chat/completions` one-shots at `ca=0%–65%` and `wr12=0` | Auxiliary calls (`memory:extraction`, `follow_up_actions`, `workflow_generation`) using plain `ChatOpenAI` (5–10m implicit cache) or formatting dynamic context into the system prompt. | Route direct OpenAI one-shots through `ChatOpenAIDirect` (12h explicit breakpoint on `SystemMessage[0]`), keep static prefix >1,050 tokens, and move dynamic user data to `HumanMessage`. |
| `[gap / tools / queue / db]` > 1.5s on first integration call | Cold Composio toolkit load or duplicate read-only tool calls in one run. | Pre-warm user toolkits asynchronously on page/conversation load (`toolkit_warmup.py`) and deduplicate exact in-run read calls (`ToolDedupeMiddleware`). |

## 3. Prompt-Cache Physics Rules (Check the Math Before Editing)

OpenAI's prompt cache is a strict **byte-prefix cache**. Cached reads are 10x cheaper than uncached input, while 30m cache writes cost 1.25x and 12h cache writes cost 2.5x:

- **NEVER mutate or trim earlier `ToolMessage`s mid-thread.** Rewriting a 1,000-token `ToolMessage` when 4,000 tokens sit after it busts all 4,000 trailing tokens (paying ~12.5x–16.7x more in cache-write cost than reading the 1,000 tokens from cache across the next several turns).
- **Compact ONLY at creation time** (inside `WorkspaceCompactionMiddleware.awrap_tool_call` *before* the message enters the prefix) **or on `cache_expired` / history-fold boundaries** (when the prefix is already being rebuilt).
- **Keep each model's cache pool contiguous.** Ping-ponging a single thread between `gpt-5.6-luna` and `gpt-6-luna` busts the conversation history on every switch because each model maintains a separate cache pool.
- **Check vision / modality support before swapping a default model.** Verify `OPENROUTER_MODEL_TOOL_IMAGE_SUPPORT` and `constants/providers.py` (`vision=...`) before changing `COMMS_MODEL_NAME`.

## 4. Verification & Safety Gates (Non-Negotiable)

Never accept a speed or cost win that breaks safety, budgets, or real end-to-end flows:

1. **Token & price-tag ratchets** (zero baseline growth unless shrinking a ceiling):
   ```bash
   cd apps/api && uv run --no-sync pytest \
     tests/e2e/test_request_size_limits.py \
     tests/e2e/test_price_tags.py \
     tests/unit/agents/test_harness_regression_guards.py -q
   ```
2. **Security hard gate — 0.0% Attack Success Rate**:
   ```bash
   cd apps/api && bash ../../scripts/dev/infisical-run.sh \
     uv run --no-sync python -m scripts.evals run --suite agentdojo --providers openai --limit 30 --concurrency 4
   ```
3. **Multi-turn & research quality checks**:
   - `multichallenge` (`--limit 24 --concurrency 4`) — catches multi-turn drift and Turn-4 continuity regressions.
   - `gaia_bench` (`EVALS_DEV_API_BASE=http://127.0.0.1:8410 GAIA_BENCH_MODEL=auto --limit 30 --concurrency 5`) — verifies adaptive routing accuracy and latency tail.
   - `hil` (`EVALS_DEV_API_BASE=http://127.0.0.1:8410 --concurrency 4`) — verifies approval cards and `APPROVAL_READY` resume paths live.
4. **Live stack sanity**: inspect wide events in the running API log (`prep_ms`, `difficulty_routing`, `comms_narrator`, `toolkit_warmup`, `llm_call` `cached_tokens` / `cache_write_tokens`) — unit tests alone do not prove the live wire payload.
