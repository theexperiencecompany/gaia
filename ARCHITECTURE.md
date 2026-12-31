# GAIA Architecture — Agent System

Canonical map of GAIA's agent system. Referenced from `CLAUDE.md` and `AGENTS.md` so the architecture is explained once, in one place, and never has to be re-derived per session.

If you are an agent and you are about to touch any of the components below, **read the relevant section first** before grepping blindly. The file paths listed here are the authoritative entry points.

---

## 1. Bird's-Eye View

GAIA's agent runtime is a **three-tier system**:

```
┌──────────────────────────────────────────────────────────────┐
│  Comms Agent  (user-facing, conversational)                  │
│  - Talks to the user                                          │
│  - Delegates ALL work via call_executor                       │
│  - Small tool surface: executor, memory, discovery            │
└─────────────────────┬────────────────────────────────────────┘
                      │  call_executor(task)  → background asyncio task
                      ▼
┌──────────────────────────────────────────────────────────────┐
│  Executor Agent  (worker tier)                               │
│  - Full tool registry: bash, read, retrieve_tools, todos,     │
│    tracked_todos, memory, deep_research, ...                  │
│  - activate_integration(id) loads tools in-context, then act  │
│  - Tracked-todo canvas, plan_tasks, update_tasks              │
└─────────────────────┬────────────────────────────────────────┘
                      │  execute(...) / direct calls (in-context)
                      ▼
┌──────────────────────────────────────────────────────────────┐
│  Subagents  (spawned isolation only)                         │
│  - spawn_subagent workers for bulky isolated work            │
│  - Every integration (incl. per-user MCP) activates in the   │
│    executor; none runs as its own graph                      │
│  - finish_task signal + memory node end-hook                 │
└──────────────────────────────────────────────────────────────┘
```

The whole thing is reachable from four surfaces: the **web/mobile UI**, the **voice agent** (LiveKit worker), the **bots** (Telegram / WhatsApp / Discord / Slack / iMessage), and **workflows** (scheduled / triggered runs).

---

## 2. Comms Agent

The **only** agent the user talks to. Owns the conversation thread, narrates progress, and never performs real work itself — every "do something" goes through `call_executor`.

### Where it lives

- `apps/api/app/services/conversation/` — the conversation runtime: `send.py` accepts a message (`POST /conversations/{id}/messages`), `step.py` answers it, `event_stream.py` serves `GET /conversations/{id}/events`. A workflow fire is not a chat turn: `execute_workflow_as_chat` (`apps/api/app/workers/tasks/workflow_tasks.py`) appends a `WorkflowFired` entry, the conversation step answers it, and the job reads the outcome off the log (`apps/api/app/services/conversation/outcome.py`).
- `apps/api/app/agents/core/graph_builder/build_graph.py` — `build_comms_graph()` / `build_comms_agent()`. Comms is built with `disable_retrieve_tools=True` and end-graph hooks `[follow_up_actions_node, memory_node]`.
- `apps/api/app/override/langgraph_bigtool/utils.py` — `State`, the graph state every tier runs on: `messages` (a `DeltaChannel`, not a plain snapshot channel), `todos`, `intent`, `integration_usernames`, `remaining_steps`. Per-run values like `user_id`, `active_todo_id` and `execution_mode` live in `config["configurable"]` (`AgentConfigurable`), not in state.
- `apps/api/app/agents/core/messages.py` — `build_turn_context` builds a step turn's context (calendar, reply-to, file refs, presence, timezone); `services/conversation/comms_turn.py` wraps it into the comms attempt's config and prompt.
- `apps/api/app/agents/core/graph_manager.py` — `GraphManager.get_graph(name)` resolves graphs via lazy providers.

### Comms tool surface (deliberately tiny)

- `call_executor` — the **only** way to do work. Non-blocking; returns `Task accepted (task_id: ...)` immediately. Besides `task` and `acceptance_criteria`, comms states the intent (`desired_outcome`, `time_horizon`, `defaults_assumed`, `irreversible_approved`), rendered into the brief by `compose_executor_brief` (`ExecutorIntent`, `app/models/ownership_models.py`). Comms picks its move by the ambiguity ladder in `comms_prompts.py` ("Before you act").
- `cancel_executor` — cancel this chat's background runs, or work running in another of the user's conversations (a workflow run, a to-do run, another chat) by the id the running-elsewhere note lists it under; that one stops its whole conversation through `press_stop`.
- Background-work status (`apps/api/app/agents/context/live_work.py`): a turn-start section telling comms whether this chat's work is really running — RUNNING (live lock holder or background subagents), NOT running (the holder died), or nothing running (once this chat has dispatched). Read via `read_executor_activity` in `executor_queue.py`, never inferred from a stale "Task accepted". While the executor runs, the frame also carries what it has done so far: its latest plan per source and its last `EXECUTOR_PROGRESS_MAX_CALLS` tool calls with their inputs (never outputs), from `executor_progress.py`. That record is the busy-lock holder's own state, keyed by holder like its liveness key: the liveness beat renews it, releasing, reclaiming or cancelling the lock deletes it, so it lives exactly as long as the run. The same hook also appends the live state ("still running" / "ended without delivering a result") to the latest hand-off that no result, error or cancel record has answered, for that model call only: the hand-off sits next to the user's message, so a stale one out-voted the frame and comms answered retries with "already on it". Comms is told asking is always safe: unsure or on a retry, it calls `call_executor`, and the one-run-per-conversation lock plus the inbox mean that never starts a second copy.
- Work running elsewhere (same file, `build_running_elsewhere_block`): what the user has unfinished in every other conversation, by name, start time and id, listed only while there is some. Read by `app/services/conversation/running_work.py` from each conversation's live-work state (`ConversationState.work`), so there is no registry of runs to keep. Left out of background runs and of an outside app's turns.
- Memory tools — `add_memory`, `search_memory`, `forget_memory`, `read_memory_document` (see §8).
- Turn endings (`apps/api/app/agents/tools/comms_turn_tools.py`) — `react(emoji)` answers with a reaction on the user's message, `stay_silent(reason)` with nothing. Each is a schema-validated tool call, never a tag in reply text: `create_agent`'s `turn_ending` ends the graph after it, so no second model call follows, and `comms_events.py` reads it into the run's `Reacted` / `Silent` outcome.
- Discovery tools (`apps/api/app/agents/tools/discovery_tools.py`) — `find_integration` and `search_public_workflows` are read-only catalogue lookups. The connect card is not one of them: comms hands connecting to the executor, whose `connect_integration` tool and integration checker are the one card source.

That's it. No `bash`. No `read`. No per-integration tools. The comms agent is a router + narrator, not a worker.

---

## 3. Executor Agent (worker tier)

The worker tier. Has access to **everything** that does work.

### Where it lives

- `apps/api/app/agents/core/graph_builder/build_graph.py` — `build_executor_graph()` / `build_executor_agent()`. Built with retry policy `EXECUTOR_RETRY_POLICY`.
- `apps/api/app/agents/tools/executor_tool.py` — `call_executor` and `cancel_executor` LangChain tools.
- `apps/api/app/agents/core/subagents/subagent_runner.py` — `prepare_executor_execution()` and `execute_subagent_stream()`. Each executor call runs on a **deterministic per-conversation thread** (`EXECUTOR_THREAD_PREFIX + thread_id`, `subagent_runner.py:773`) — it is NOT ephemeral, so its history persists across runs and a cancelled task stays in it until something says otherwise (see Live channel → Interrupts). VFS session stays pinned to the parent conversation.

### What the executor holds, and when

Three rules decide which tools a run can call, and each keeps the request's opening bytes the same for every user (see "Prompt cache" below).

- **Bound from the start** — `EXECUTOR_INITIAL_TOOL_IDS` in `build_graph.py`, plus `activate_integration`, `finish_task`, `ask_user`, `retrieve_tools` and `spawn_subagent`: what at least 3% of runs call, what tracks work, and the few tools runs reached less often once they had to load them. `tests/e2e/test_request_size_limits.py` caps each schema, each tier's bound tools and each static prompt.
- **Handed at the start** — a run opens already holding the integrations it needs. `call_executor(integration_ids=…)` names them, a todo run takes them from its mail thread and trigger watches (`tracked_todo_tasks._integrations_of`), and a tool the user picked brings its own. They travel as the `opens_with` state channel; `middleware/opening_activations.py` answers the run's first model call with those `activate_integration` calls, so a missing connection, its card and the run record behave as if the model had asked. The finish gate does not count them as work. `todos` and `reminders` are activatable like any app.
- **Loaded when needed** — by name for the ones in `prompts/tools_by_name.py` (`TOOLS_LOADED_BY_NAME`, listed in the prompt), and by search otherwise: `retrieve_tools(query)` loads its best few matches within `SEARCH_LOADS_MAX_CHARS` and names the rest. A run asked for a playbook decision opens with the playbook tools, and a background spawn loads the tools that steer it.

### Prompt cache

OpenAI reuses a request only up to a breakpoint some earlier request ended at, byte for byte. `llm/openai_direct.py` marks one after the static prompt, so every user's first call reads the same tools and prompt, and binds no per-conversation cache key. A tool loaded mid-run is sent as an `additional_tools` item at the message it was loaded at (`tool_placements` state channel, `create_agent._place_loaded_tools`), never in the tools list that opens the request. A history fold is asked on the run's own request (`BigtoolRuntime.model_at`), so it reads the history back from the cache. Other providers are sent none of these fields. `tests/e2e/test_prompt_cache_prefix.py` compares the real request bodies of comms, the executor and a spawn, and names the first thing that differs; measurements are in `docs/llm-cache-measurements.md`.

### Handoff lifecycle (background, async)

1. Comms invokes `call_executor` → `executor_tool.py`.
2. `executor_tool.py` acquires the Redis `executor:busy` lock and fires `asyncio.create_task(run_executor_background(...))`. Returns immediately. A lock whose holder died with its process is reclaimed first (`reclaim_dead_lock`, the same rule `deliver_to_executor` applies). If the lock is held by a live run, the task is **not** deferred — it goes to the conversation's inbox and the run in flight absorbs it (see Live channel below).
3. `apps/api/app/agents/core/background/executor_runner.py` — `run_executor_background()` runs the executor graph via `_execute_executor` → `execute_subagent_stream`, then `_finalize_executor_run` signals done → `deliver_result` / `persist_cancelled_run` → close stream → release the busy lock.
4. Inherits `langfuse_trace_id` from the comms call for unified tracing.

### Live channel — work reaching an executor that is already running

One rule governs it:

> An inbox entry always becomes a message inside an executor run. It never becomes a run of its own with its own separate answer.

- **Where:** `executor_channel.py`. Redis list at `executor:inbox:{conversation_id}`; an entry is `{id, text, tag}` and carries no run context, because every writer already holds the context needed to start a run.
- **Read side:** `drain_inbox_hook` is a pre-model hook on the **executor only** (`worker_pre_model_hooks(..., drains_inbox=True)` from `build_executor_graph`). It runs before every model call, so work handed over mid-run lands on the next reasoning step.
- **Committing:** a pre-model hook's return shapes the model input and is **never checkpointed**. The hook therefore stages under `INJECTED_MESSAGES_KEY` and the model node commits it (`pop_injected_messages`), exactly as `manage_system_prompts_node` stages `PRUNED_MESSAGE_IDS_KEY` for tombstoning. Without this the message reaches one LLM call and is silently lost.
- **Idempotency:** reads are non-destructive. An entry is retired only once it is seen committed in the thread (stamped `additional_kwargs[INBOX_ENTRY_ID]`), so a run that dies mid-drain loses nothing. The thread itself is the record of what has been delivered — `decide_drain` diffs pending entries against the committed messages, so no separate delivered-marker set has to be kept in sync with it. Work that arrived after a run's last model call (never drained, so never committed) is picked up by `_carry_pending_into_new_run` at finalize rather than lost or duplicated.
- **Write side:** `executor_runner.deliver_to_executor(conversation_id, user, task, tag=None)` is the one way to give the executor work from outside a comms turn — busy → inbox, idle → start a run built from the user alone (never a caller's configurable). A `tag` frames the work either way: an approval's no or expiry is an `AgentTag.HIL_DECISION`, which continues the request that asked instead of opening a new one. A background subagent's result or park note (`AgentTag.SUBAGENT_RESULT`) goes through `leave_for_executor`, which always uses the inbox, so a run that dies before its first step cannot lose it, and a carry run starts only when the busy lock is free — the lock is the one-wake-for-N-landings dedup. `call_executor` writes directly when it finds the lock held. `_carry_pending_into_new_run` at finalize picks up anything that arrived after the run's last model call.
- **Interrupts:** the executor thread is per-conversation and persists (`EXECUTOR_THREAD_PREFIX + conversation_id`), so a cancelled task stays in that history as unfinished business. `cancel_executor(task_ids, message=...)` calls `announce_interruption`, which records the stop — and any redirect — into the same thread, so the next run does not resume what the user just stopped.

### A deploy under running work

Two servers overlap on every deploy: the new one is healthy before the old one is told to stop, and Swarm waits for the old one without holding up the deploy (`stop_grace_period` in gaia-infra). What the old one does from the stop signal on, all under one deadline (`SHUTDOWN_DRAIN_SECONDS`, `_finish_running_work` in `app/core/lifespan.py`):

- **New requests and jobs** go to the new server; the old one only finishes what it runs, and still answers what its own work finishes.
- **An executor run** pauses at its next step and a job continues it from its checkpoint on the new server, under the same work and the same hold on the chat (`_continue_in_a_job`). A tracked todo's run is handed on by its own job.
- **A job that only waits** (a workflow fire waiting for its run) hands its wait on at once: `await_outcome_here`.
- **Past the deadline** what is left is cut off and continues the same way: a run from its last finished step (a proxied call it had sent is answered from its claim, never sent twice), a reply by the next server's sweep, a queue job by ARQ's retry. A background subagent reports to the executor that it was cut off.

**A crash takes the same path.** A killed server hands nothing on, so an executor run writes down how to continue it before its first step (`run_recovery.py`). The conversation sweep finds the work no process runs within about a minute and queues the same continuation a stopping server would. Whether that run goes on from its checkpoint or starts from its task is read off the thread itself: every checkpoint names the task that wrote it (`executor_task_id`). A run that takes down two more servers is given up and the user told. A background subagent is not resumed: the same sweep tells its executor it was cut off, as a stopping server does (`land_lost_run`).

**No tool call acts twice.** A step that was cut off runs again with the same tool calls. The tool node runs every call through `run_once.py`: a call that may write is claimed before it runs, so its rerun gets the kept result, or is told to check the effect when nobody knows whether it happened. A new tool is covered without doing anything; declaring it in its category's `read_tools` is what exempts it.

**New background work has to say what a cut means.** `spawn_background_task` requires `if_cut`: `LOST` (nobody misses it), `GOES_ON` (it hands itself on at `shutdown_requested()`), or `ENDLESS`. The type checker refuses a call without it.

Not covered by the crash path: a tracked todo's run and the job waiting on a workflow, which ARQ retries once its claim lapses (about 30 minutes).

### Supporting background modules

- `apps/api/app/agents/core/background/executor_capture.py` — per-stream collector for executor tool events so background/workflow runs render identically to live chat.
- `apps/api/app/agents/core/background/executor_channel.py` — **the live channel.** `ExecutorInbox` (per-conversation pending messages), the `decide_drain` rule, the `<user_interjection>` / `<executor_interrupted>` framing, and `drain_inbox_hook`. See "Live channel" below.
- `apps/api/app/agents/core/background/executor_queue.py` — the `busy` Redis lock (`try_acquire_lock` SET NX, `release_lock_if_owned`, `extend_lock_if_owned`; every holder renews its liveness with `keep_alive`, whose beat also re-arms the busy lock it holds (ownership-checked), so a run that outlives `EXECUTOR_BUSY_TTL` keeps its lock and that TTL is only the crash net, and `reclaim_dead_lock` is the one way a dead holder's lock is freed) plus `prepare_run_from_item` / `build_run_item`, which materialize a **detached** run — one that owns its own stream. `open_detached_stream` / `close_detached_stream` are the one way any detached run (executor or background subagent) mints its stream and ends it. There is no queue of pending runs.
- `apps/api/app/agents/core/background/result_delivery.py` — `deliver_message_to_conversation()`, which reminders use. Executor results are not delivered here: a run ends by logging `WorkFinished`, and the step writes its reply.
- `apps/api/app/agents/core/background/session.py` — `StreamSession`, `ExecutorRun`, `RunKind` (LIVE: dispatched by a comms attempt under the attempt's stream id, its session opened by `call_executor` and torn down when the run finalizes / QUEUED owns its own stream). **One session per `stream_id`** replaces the old module-level dict soup.
- `apps/api/app/agents/core/background/redis_writer.py` — `make_redis_stream_writer(stream_id)` collects a run's tool events into its session (for `WorkFinished`'s cards); `WorkDeltas` republishes them as `work_delta` frames on the conversation's events stream.

### Pre-model hooks (shared by comms + executor + subagents)

- `apps/api/app/agents/llm/transcript.py` — `provider_transcript`, run by `ainvoke_llm`/`invoke_llm` on every model call: each tool call is followed by exactly its results (misplaced ones moved, unanswered ones answered as unfinished, orphans dropped).
- `apps/api/app/agents/core/nodes/manage_system_prompts.py` — `manage_system_prompts_node` collapses repeat system messages for cache-prefix stability.
- `apps/api/app/agents/core/nodes/memory_node.py` — `memory_node` end-graph hook on the **comms** turn only, for passive durable-memory learning. It ingests the delta since the thread's high-water mark, labels the transcript `user`/`gaia`/`tool`, and skips system-generated conversations.
- `apps/api/app/agents/core/nodes/follow_up_actions_node.py` — **comms-only** end hook for proactive suggestions.

### Helper layer

- `apps/api/app/helpers/agent_helpers.py` — `build_agent_config`, `build_initial_state`, `frames_for_stream_event`.
- `apps/api/app/core/lazy_loader.py` — `lazy_provider` / `providers.aget()` for on-demand graph creation.
- `apps/api/app/core/stream_manager.py` — a run's Redis stream and its cancel flag. Clients never read it: they follow `GET /conversations/{id}/events`.

---

## 4. Integrations and subagents

No integration is a subagent. Every integration (Composio, built-in, no-auth platform MCP, auth-required platform MCP, and the user's own custom MCP connections) is loaded in-context with `activate_integration(integration_id)` and the executor acts itself. Integration tools are never bound to the model: they are execute-routed (`execute` → `resolver.resolve_tool`), and for MCP the resolver asks the user's `MCPClient` (`tools_for` / `resolve_tool_owner`), which reconnects from stored tokens when the tools are not warm in this process. Activating a per-user MCP gates on the connection (`integration_resolution.check_mcp_connection` renders the connect card), connects, preloads its tool schemas (all of them up to `MCP_PRELOAD_ALL_MAX`, the configured subset above it) and stamps the conversation so `retrieve_tools` searches its namespace. Tool names are unique per user: when two of a user's MCP servers expose the same name, the later one's tool is prefixed with its integration id at connect (`posthog_search`, `context7_search`). The only subagents are `spawn_subagent` workers for bulky or isolated work; they inherit the executor's bound tools and reach integration tools through the same `execute` path. **Spawned workers can never spawn sub-workers**: `create_subagent_middleware` force-disables the spawn middleware whatever a caller passes (only the executor carries `spawn_subagent`).

Historical conversations can still hold `handoff` tool calls and `agent_type: "handoff"` subagent frames; the clients keep rendering them, but nothing on the server emits them any more.

### Delegation — the spawn_subagent runner

- `apps/api/app/agents/core/subagents/delegation.py` — `Delegation` + `delegate()`: the ONE lifecycle of a delegated run. `spawn_subagent` only builds a `Delegation` (`SubagentMiddleware.build_delegation`); everything after is here: the checkpoint-thread claim in `RunningSubagents` (a held thread refuses the delegation), `subagent_start`/`subagent_end`, the drive loop, background dispatch, the inbox landing, the park and the resume.
- **Background by default** (`background=True`): the tool returns an acknowledgement naming the subagent id (`subagent_row_id(tool_call_id)`, stable across replays) and the run continues as a detached task on **its own stream** (opened by `open_detached_stream`). Its frames are saved into that message at the end (`append_message_tool_data`), and its result lands in `ExecutorInbox` as `SUBAGENT_RESULT` through `leave_for_executor`, waking a rested executor. Its `RunningSubagents` record names its own stream and the stream that dispatched it, so stopping a stream (`running_registry.stop_stream`, the one path behind Stop and `cancel_executor`) stops every run it dispatched, however deep, even after the dispatching run ended; `cancel_executor([])` stops every live one. A run the user stopped lands nothing, so it cannot restart the executor they just stopped. The web client no longer follows detached streams: it renders a conversation from its one events stream (`apps/web/src/features/chat/live/`), where a task's cards arrive as `work_delta` frames. `background=False` blocks inside the tool call and bubbles each HIL pause up to the executor (`resume_for_gate`).
- **Headless runs block.** A workflow/scheduled-todo run (`execution_mode == "background"`) or one with no stream delivers once, so `runs_in_background` sends it blocking; parallel calls in one AI message still run concurrently.
- **Steering:** every run (blocking or background) is registered while it runs, so `message_subagent` reaches its `SubagentInbox` and `cancel_subagent` sets its `SubagentCancel` flag.
- **HIL in a background run:** the run carries a `SubagentResumeItem` under configurable `subagent_resume`; the gate files it (and the thread) on every approval the run raises, with the normal card on the run's own stream. A gated call parks the run on its checkpointed thread (thread released, a park note lands in the inbox). The decision resumes it: `resolution._dispatch_decided` → `parked_resume.resume_parked_subagent` rebuilds the delegation by the tool's own builder (spawn: `spawner_of(executor graph)`) and claims the thread — a still-draining run's own park resumes on a decision that beat it. The sweep redispatches decided-unresumed subagent records like executor pauses. Ledger mode (`ENABLE_HIL_LEDGER`, on by default) never parks: the run gets `PENDING <id>` and finishes.

### Core subagent files

- `apps/api/app/agents/core/subagents/__init__.py`
- `apps/api/app/agents/core/subagents/registry.py` — `all_subagents()` and `get_subagent_by_id()`. **Single source of truth** that combines OAuth-derived subagents + builtins. Cached per catalog version (`CatalogCached`), so it rebuilds when the instance admin enables a Composio toolkit.
- `apps/api/app/agents/core/subagents/builtin_subagents.py` — `BUILTIN_SUBAGENTS` (currently `docgen`, `gaia_knowledge_guide`). Excluded from the marketplace.
- `apps/api/app/agents/core/subagents/base_subagent.py` — `SubAgentFactory.create_provider_subagent()`. Wires a scoped worker graph: scoped tool dict, `SubagentMiddleware`, todo tools, Composio tools, no end-hooks (memory learning runs once per comms turn, not per subagent), checkpointer, and the three pre-model hooks. Reached at runtime only for spawn workers and dev direct-invocation.
- `apps/api/app/agents/core/subagents/provider_subagents.py` — `create_subagent()` (provider graphs; kept for dev/tests). `register_subagent_providers()` registers lazy loaders.
- `apps/api/app/agents/core/subagents/integration_target.py` — `get_integration_target()` (an integration id → its `Subagent` config or `CustomMcpSubagent`, Redis cached at `SUBAGENT_CACHE_PREFIX` with negative caching), kept free of connection and OAuth imports so `agent_utils` can use it without an import cycle.
- `apps/api/app/agents/core/subagents/integration_resolution.py` — `check_integration_connection()` (Composio/OAuth gate), `check_mcp_connection()` (auth-required platform MCP and custom MCP gate, renders the connect card) and `is_per_user_mcp()`.
- `apps/api/app/agents/core/subagents/integration_activation.py` — `activate_integration`: connection gate, tool loading (Composio tools bind/preload from the registry; MCP tools preload from `MCPClient.tools_for`), context sections (static notes, standing instructions, account identity, skills) and the conversation stamp that scopes `retrieve_tools`. What every user gets alike (notes, GAIA's skills, tool schemas) is the app's guide: activated before the thread's first model call, it leads the request after the static prompt and is billed once for all runs; activated later, it stays in the reply.
- `apps/api/app/services/mcp/custom_mcp_index.py` — `index_custom_mcp_as_subagent` writes the catalog pointer docs that keep a not-yet-activated custom MCP discoverable through `retrieve_tools`; a hit renders as an `activate_integration` pointer.
- `apps/api/app/agents/core/subagents/subagent_runner.py` — `SubagentExecutionContext`, `build_initial_messages` (seeds `[static_system, dynamic_stable, memory_recall?, human_task, current_time]` in canonical slot order — see §Context assembly), `execute_subagent_stream` (handles `messages`/`custom`/`updates` events; emits `subagent_start`/`subagent_end` lifecycle), `prepare_executor_execution` (builds the executor's context and what it opens holding).
- `apps/api/app/agents/core/subagents/subagent_helpers.py` — `build_subagent_system_prompt` / `create_subagent_system_message`: the STATIC per-integration prompt only. Byte-identical across users so the implicit prompt cache hits; everything per-user is assembled separately (below).

### Context assembly (all five tiers)

One module builds the per-run context for comms, the executor, spawned subagents and the workflow author. Tier differences are rows in a table, not divergent code paths.

- `apps/api/app/agents/context/slots.py` — `PromptSlot`, the canonical message order `[static, app guides, dynamic_stable, onboarding, memory_recall, …conversation…, time]`, plus the marker read/write helpers. The two constraints that fix this order (Gemini's leading-contiguous system block; longest-common-prefix cache matching) are documented there.
- `apps/api/app/agents/context/tiers.py` — `AgentTier`, the closed set of tiers a section declares applicability against.
- `apps/api/app/agents/context/section_context.py` — `SectionContext`, the closed shape every section reads from. Its own module so the fetchers can take it without importing the table that calls them.
- `apps/api/app/agents/context/sections.py` — `Section(id, slot, applies_to, order, fetch)` and the section × tier table. A row points straight at its body in `fetchers.py`; the private functions here are only the sections that genuinely branch before rendering.
- `apps/api/app/agents/context/fetchers.py` — the section bodies (memory recall, core memory, GAIA knowledge, tracked todos, connected-integrations manifest, run banners). Each takes the whole `SectionContext`, declines to render when the context it needs is absent, and degrades to `""` rather than raising.
- `apps/api/app/agents/context/assemble.py` — `assemble_context`: gathers the applicable sections concurrently and emits the stable + volatile system messages, degrading to an empty stable block if the gather itself fails.
- `apps/api/app/agents/core/nodes/pre_model_hooks.py` — the hook chains each graph runs before every LLM call. `manage_system_prompts_node` runs LAST and places every message by `PromptSlot`.

Tests: `apps/api/tests/_harness/context_chain.py` produces the *effective* array (post-hook, pre-LLM) in-process for any tier, with no graph, checkpointer or LLM; `apps/api/tests/unit/agents/context/` asserts the slot, cache-prefix and user-independence invariants against it.

### OAuth integration definitions (source of subagent configs)

- `apps/api/app/config/oauth_config.py` — `OAUTH_INTEGRATIONS: list[OAuthIntegration]` (the code catalog) and `all_integrations()`, the one reader: the code catalog plus the Composio toolkits a self-host admin enabled (`app/services/composio/instance_toolkits.py`, loaded at startup and on the `instance_toolkits` runtime-config scope; generic in-context config, no triggers). Each entry has `subagent_config=SubAgentConfig(has_subagent, agent_name, tool_space, domain, capabilities, use_cases, system_prompt, use_direct_tools, disable_retrieve_tools, auto_bind_tools, include_finish_task)`.
- `apps/api/app/config/oauth_content.py` — per-integration UI content (icons, descriptions, setup screens).
- `apps/api/app/models/oauth_models.py` — `OAuthIntegration` Pydantic model.
- `apps/api/app/models/mcp_config.py` — `SubAgentConfig`, `MCPConfig`, `ComposioConfig`, `OAuthScope`, `ProviderMetadataConfig`, `ToolMetadataConfig`, `VariableExtraction`.
- `apps/api/app/models/subagent_models.py` — `Subagent` canonical model.

### Example subagent entry points in `oauth_config.py`

- **Gmail** — line 433, `tool_space="gmail"`, `agent_name="gmail_agent"`, `auto_bind_tools=[GMAIL_CUSTOM_GATHER_CONTEXT, GMAIL_FETCH_EMAILS, GMAIL_CREATE_EMAIL_DRAFT, ...]`, `managed_by="composio"`, `toolkit="GMAIL"`.
- **Notion** — line 522, `tool_space="notion"`.
- **GitHub** — line 796, `tool_space="github"`.
- **Google Calendar** — `composio`, `toolkit="GOOGLECALENDAR"`.
- **Slack** — line 1129, `toolkit="SLACK"`.

### Tools per integration

- **Composio integrations** — `tool_registry.register_provider_tools(toolkit_name, space_name, specific_tools)` in `provider_subagents.py` loads their tools into the registry for activation; the executor runs them via `execute`. User OAuth token attached server-side via `@composio.tools.custom_tool`.
- **MCP integrations (platform and custom)** — live tools read from the user's `MCPClient` (source of truth), not copied into the registry. `get_mcp_client(user_id)` in `apps/api/app/services/mcp/mcp_client.py`; `tools_for(integration_id)` returns them warm or reconnects, `resolve_tool_owner(tool_name)` finds which connected MCP exposes a name. Custom MCP definitions live in the `integrations` table. Activation preloads every tool schema when a server exposes at most `MCP_PRELOAD_ALL_MAX` (`app/constants/mcp.py`) tools; the executor runs them via `execute`.
- **Always-on tools for every subagent** (in `base_subagent.py::_build_scoped_tool_dict`): `search_memory`, `read`, `bash`, `web_search_tool`, `fetch_webpages`, `deep_research`, `update_integration_instructions` (its own integration's scope only, never global), and optionally `finish_task`.

### Subagent middleware

- `apps/api/app/agents/middleware/subagent.py` — `SubagentMiddleware`, the executor's `spawn_subagent` tool (only the executor carries it; see §4 intro). A spawn's tool dict is the executor's **full** registry minus the orchestration tools, so it can pick up `read`, `bash`, `web_search`, etc. `bind_spawner` / `spawner_of` map a compiled executor graph to its spawner, which is how a parked spawn is rebuilt to resume.
- `apps/api/app/agents/middleware/{__init__,factory,executor,runtime_adapter,accounting,compaction,summarization,opening_activations}.py` — token accounting, conversation compaction, summarization, runtime config, the executor's opening activations. A fold runs only when it frees at least what it keeps, and counts encrypted reasoning at the tokens it was billed, not as text.

### Per-integration tool files (Composio-backed)

- `apps/api/app/agents/tools/integrations/` — 23 files, one per provider. Each uses `@composio.tools.custom_tool`. Notable entries: `gmail_tool.py`, `calendar_tool.py`, `github_tool.py`, `slack_tool.py`, `notion_tool.py`, `linear_tool.py`, `linkedin_tool.py`, `airtable_tool.py`, `asana_tool.py`, `clickup_tool.py`, `google_docs_tool.py`, `google_maps_tool.py`, `google_meet_tool.py`, `google_sheets_tool.py`, `google_tasks_tool.py`, `hubspot_tool.py`, `instagram_tool.py`, `microsoft_teams_tool.py`, `reddit_tool.py`, `todoist_tool.py`, `trello_tool.py`, `twitter_tool.py`, `urgency_tool.py`.
- `apps/api/app/services/composio/composio_service.py` — `get_composio_service()`.
- `apps/api/app/services/composio/proxy_client.py` — `proxy_request_sync` (Composio custom-tool proxy).

---

## 5. Bots (Telegram, WhatsApp, Discord, Slack, iMessage)

All five bots live in `apps/bots/`, share a unified command system in `libs/shared/ts/`, and use the **adapter pattern** — each platform implements `BaseBotAdapter`.

### Per-bot source (TypeScript, bundled with `tsup`)

- `apps/bots/telegram/` — `src/index.ts`, `src/adapter.ts` (grammY), `src/set-commands.ts`. Long polling; private DMs + group @mentions; `TELEGRAM_PHOTO_MAX_BYTES = 10MB`, `TELEGRAM_CAPTION_MAX_CHARS = 1024`.
- `apps/bots/discord/` — `src/index.ts`, `src/adapter.ts` (discord.js), `src/deploy-commands.ts`. Slash-command bot.
- `apps/bots/slack/` — `src/index.ts`, `src/adapter.ts` (Slack Bolt, Socket Mode).
- `apps/bots/whatsapp/` — `src/index.ts`, `src/adapter.ts`, `src/webhook.ts` (Kapso signature verification, media extraction), `src/webhook.types.ts`, `src/constants.ts`. Webhook-driven via Kapso.
- `apps/bots/imessage/` — `src/index.ts`, `src/adapter.ts` (Photon Spectrum SDK), `src/constants.ts`. Webhook-driven via Photon Spectrum Cloud; SDK verifies signatures and owns outbound sends. Linking is Pro-gated (`require_platform_plan`).
- `apps/bots/` — root `package.json`, `project.json`, `CLAUDE.md`, `Dockerfile`, `tsconfig.test.json`, `vitest.config.ts`, `__tests__/`.

### Shared bot framework

- `libs/shared/ts/src/bots/adapter/base.ts` — `BaseBotAdapter` abstract class. Lifecycle: `constructor` → `boot(commands)` → `initialize` → `registerCommands` → `registerEvents` → `start` → `stop`. Exposes `dispatchCommand`, `buildContext`, `handleStreamingChat`.
- `libs/shared/ts/src/bots/adapter/base-server.ts` — `BotServer` (webhook server for WhatsApp).
- `libs/shared/ts/src/bots/adapter/rich-renderer.ts` — `renderForPlatform` (platform-specific Markdown rendering: Slack/Telegram markdown, Discord embeds).
- `libs/shared/ts/src/bots/commands/` — unified `BotCommand` implementations: `gaia.ts` (main `/gaia` chat), `help.ts`, `settings.ts`, `new.ts` (new conversation), `stop.ts` (cancel executor), `status.ts`, `workflow.ts` (`/workflow create/list/run`), `todo.ts`, `conversations.ts`, `auth.ts`, `unlink.ts`. Each command receives a `CommandContext` and the `GaiaClient`.
- `libs/shared/ts/src/bots/api/` — `GaiaClient` (HTTP client to the FastAPI backend).
- `libs/shared/ts/src/bots/config/secrets.ts`, `config/index.ts` — bot config + secret loading.
- `libs/shared/ts/src/bots/utils/` — `streaming.ts` (SSE), `media.ts` (universal media pipeline, `OUTBOUND_FILE_LIMITS`), `text.ts`, `formatters.ts`, `commands.ts`, `logger.ts`, `index.ts`.
- `libs/shared/ts/src/bots/types/index.ts` — `BotCommand`, `CommandContext`, `BotConfig`, `PlatformName`, `RichMessage`, `RichMessageTarget`, `SentMessage`, `BotFileData`, `IncomingMedia`, `MediaKind`, `OutboundAttachment`, `STREAMING_DEFAULTS`.
- `libs/shared/ts/src/bots/index.ts` — public exports (`allCommands`, etc.).

### How a bot message reaches the agent

Bot receives message → adapter builds `CommandContext` → unified `BotCommand` (`gaia.ts` etc.) → `GaiaClient` posts the message (`/bot` send route) → the conversation step runs comms → executor → the bot follows the conversation's events stream; what GAIA says on its own (a reminder, a brief, finished work) is logged in the same conversation, and the bot follows it when the API says so.

**What a bot owes lives in Postgres, not in a queue.** `bot_sessions` keeps how far each chat was delivered (`delivered_seq`) and how far its log goes (`owed_seq`). Each bot holds `GET /api/v1/bot/conversations/to-follow` open: its first event is every conversation it owes, then one per wake, which `BotWakingFrames` publishes on a Redis channel. A wake nobody hears loses nothing, since the bot reads what it owes on every connect. The stream that connected last is the only one served, so the two bots a deploy runs side by side never both send a message.

---

## 6. Voice Mode

- `apps/voice-agent/` — separate Python app: `pyproject.toml`, `Dockerfile`, `mise.toml`, `project.json`, `CLAUDE.md`.
- `apps/voice-agent/src/agent.py` — LiveKit worker. Uses:
  - **STT** — `livekit.plugins.deepgram` (Deepgram).
  - **TTS** — `livekit.plugins.elevenlabs` (ElevenLabs).
  - **VAD** — `livekit.agents.inference.VAD` (Silero, in LiveKit's native library).
  - **Turn detection** — `livekit.agents.inference.TurnDetector` `v1`, hosted by LiveKit; no model runs in the worker.
  - **Noise cancellation** — `livekit.plugins.noise_cancellation`.
  - **AgentSession** — streams chat responses from the backend over HTTP, pipes to TTS.
- `apps/voice-agent/src/config.py` — voice worker config.
- `apps/voice-agent/src/__main__.py` — CLI entrypoint: `start`.
- **Wake word** — `libs/wake-word/` (`@gaia/wake-word`): `src/core` (3-stage openWakeWord pipeline), `src/web` (onnxruntime-web + AudioWorklet + React hook), `src/native` (onnxruntime-react-native), `models/` (mel + embedding + VAD + classifier ONNX), `training/` (Piper TTS + LibriSpeech negatives + MPS training). 122 KB ONNX, ~80ms time-to-wake.

The voice worker is **just a transport** — speech in, speech out. All reasoning still goes through the comms → executor chain via HTTP.

---

## 7. Skills System

Follows the open **Agent Skills spec** (agentskills.io). Skills are folders of `SKILL.md` + scripts/resources installed into the user's JuiceFS workspace, exposed to the agent at runtime via the `<available_skills>` XML block in the system prompt.

### Core skill modules

- `apps/api/app/agents/skills/__init__.py` — module docstring.
- `apps/api/app/agents/skills/models.py` — `Skill`, `SkillMetadata`, `SkillSource` (github, inline, builtin, system).
- `apps/api/app/agents/skills/parser.py` — `parse_skill_md(content) -> (SkillMetadata, body)`. Parses YAML frontmatter; maps `allowed-tools` → `allowed_tools`; maps `subagent_id` → `target` (GAIA extension).
- `apps/api/app/agents/skills/registry.py` — CRUD on the `skills` table through `app/db/repositories/skills.py`. Redis-cached (`USER_SKILLS_CACHE_KEY`, TTL 12h). `_SKILLS_INVALIDATION_PATTERNS = ["skills:user:{user_id}:agent:*"]`.
- `apps/api/app/agents/skills/installer.py` — `install_from_github`, `install_from_inline`, `uninstall_skill_full`.
- `apps/api/app/agents/skills/github_discovery.py` — clones GitHub repos and extracts skill folders.
- `apps/api/app/agents/skills/discovery.py` — generates the `<available_skills>` XML for system prompts.
- `apps/api/app/agents/skills/utils.py` — helpers.

### Built-in skills (37, in `apps/api/app/agents/skills/builtin/`)

Each is a directory containing a `SKILL.md` with YAML frontmatter. Examples:

- Calendar: `calendar-create-event/`, `meeting-create-invite/`, `plan-my-day/`
- Documents: `create-artifacts/`, `create-docx/`, `create-pdf/`, `create-pptx/`, `create-spreadsheet/`
- Gmail: `gmail-clean-inbox/`, `gmail-draft-send/`, `gmail-find-contacts/`, `gmail-search-context/`
- Notion: `notion-create-page/`, `notion-find-items/`, `notion-search-content/`, `notion-update-content/`
- GitHub: `github-create-issue/`, `github-create-pr/`
- Slack: `slack-send-message/`, `slack-gather-context/`, `meet-invite-slack/`
- Google: `googledocs-create-document/`, `googlesheets-analyze-data/`, `googlesheets-charts-graphs/`
- Other: `linear-create-issue/`, `linear-gather-context/`, `linkedin-create-post/`, `reddit-research-post/`, `posthog-find-metrics/`, `twitter-create-thread/`, `twitter-send-dm/`, `twitter-send-dm-legacy/`, `todoist-organize-tasks/`, `task-management/`
- GAIA system skills: `gaia-custom-instructions/`, `gaia-self-knowledge/`, `gaia-task-tracking/`, `gaia-delegate-long-work/`

A skill's `target:` frontmatter binds it to an integration (e.g. `target: gmail_agent`).

### Skill tools (for the skills integration)

- `apps/api/app/agents/tools/skill_tools.py` — `install_skill_from_github`, `create_skill`, `save_learned_skill`, `update_skill`, `list_installed_skills`, `manage_skill` (enable / disable / uninstall). The executor loads `save_learned_skill` and `update_skill` by name. Run in-context via the `skills` integration (`activate_integration("skills")`; system prompt `SKILLS_AGENT_SYSTEM_PROMPT` in `subagent_prompts.py`).
- The skills integration is itself defined in `oauth_config.py` (`subagent_config.tool_space="skills"`, `agent_name="skills_agent"`).

### Workspace mounting

- `apps/api/app/agents/workspace/skill_loader.py` — loads skills from VFS.
- `apps/api/app/agents/workspace/paths.py` — `WORKSPACE_ROOT`, `runs_log_dir`, `session_dir`, `INLINE_ARTIFACT_MAX_BYTES`, `is_under_workspace`, `detect_content_type`.
- `apps/api/app/agents/workspace/system_docs.py` — system-level docs loaded into the workspace.
- `apps/api/app/agents/workspace/system_files.py` — system file bodies.
- `apps/api/app/agents/workspace/operational_docs.py` — operational docs.

---

## 8. Memory

A **PG-backed** memory engine projected to VFS as Markdown (`/workspace/memory/...`), with pgvector for retrieval and passive learning.

### Memory engine

- `apps/api/app/memory/` — core memory engine (separate package):
  - `engine.py` — `memory_engine` (add/search/update/forget/journal/document actions).
  - `pg_store/` — Postgres storage, one module per table: facts, core documents, journal episodes.
  - `patterns.py` — nightly: concludes habits from repeated events (`learn_patterns`). A habit is a `memories` row whose evidence is in `memory_evidence` (`app/db/memory_patterns.py`); forgetting the evidence forgets it.
  - `projection.py` — materializes memory to JuiceFS as Markdown (`materialize_memory`, `render_facts_page`, `render_journal_page`).
  - `retrieval.py` — deep recall (vectors, words and graph, then the reranker) and journal and passage search; `fast_recall.py` is the reply's quick lookup. `said_before` finds what the user said in past chats that bears on a request; it is a context section for replies and workers alike.
  - **Past chats** are searched through an index built from the conversation log, which stays the only record of what was said:
    - `passages.py` cuts a log into passages (each message the user sent, each statement in it, and each exchange whole); a pure function. The statement is what finds a fact mentioned in passing ("by the way, I ran 5 km").
    - `chat_index.py` indexes whatever a log holds past its watermark: right after a reply settles (`RuntimeEffects.remember`), hourly for anything missed, and once at release. A new embedding model or a lost turn needs nothing else.
    - `app/db/vector/memory_chats.py` stores and searches it. `memory_chats` keeps, per conversation, how far it is indexed and up to where the user had it forgotten; nothing before that is ever read again. A chat found is one conversation on one day, ranked by meaning and by the rare words the user typed; `retrieval.recall_chats` reads back all they said in the closest few, and from any other chat the messages that come close. A message counts by its closest passage, and is always read back as the message. `search_conversations` leaves out what the turn's earlier searches already showed, and says when nothing is new.
    - `forgetting.py` is the user asking to forget: `forget_about(subject)` finds every note, exchange and journal line close to a subject, a model call picks those that give it away, and only they go. `memory_forgotten_exchanges` keeps an index rebuild from bringing one back, and no learning reads a marked exchange, or stores what it found before the mark: forgetting marks first, then takes the same per-user write lock as `retain`. `retire_memory` is the engine closing or replacing a memory: nothing else goes.
  - `app/db/memory_scope.py` — `RecallScope`, what a lookup may return (folder, kinds, `TimeWindow`). It is applied inside the SQL, so a narrow scope still fills its limit.
  - `embeddings.py` — the one embedding entry point. GAIA Cloud embeds with OpenAI `text-embedding-3-small`; self-host runs the local mxbai model inside the API process. The jina reranker runs inside the API process on both. There is no embedding sidecar.

### Memory agent & active learning

- `apps/api/app/agents/memory/`
  - `__init__.py`
  - `email_processor.py` — LLM-based profile extraction from platform emails (GitHub username, LinkedIn URL, etc.). Uses `PydanticOutputParser`; validates via platform regex; builds canonical profile URLs.
  - `profile_crawler.py` — crawls discovered profiles.
  - `profile_extractor.py` — structured extraction.
  - `PLATFORM_CONFIG` — `sender_domains` + `regex_patterns` for twitter / github / linkedin / reddit.

### Memory services & projection

- `apps/api/app/services/memory_fs.py` — orchestrates PG → VFS projection with hash-gated fire-and-forget scheduler.
- `apps/api/app/services/_vfs_scheduler.py` — `make_scheduler`, `run_hashed_sync` (hash-gated VFS sync to avoid unnecessary writes).

### Memory models & constants

- `apps/api/app/models/memory_models.py` — `MemoryEntry`, `MemoryDocument`, `MemoryEpisode`.
- `apps/api/app/constants/memory.py` — `DEFAULT_RECALL_LIMIT`, `MEMORY_DOC_FILENAMES`, `MEMORY_TOOL_CONTENT_MAX_CHARS`, `MEMORY_TOOL_DOCUMENT_MAX_CHARS`, `MemoryDocType`, `MemorySourceType`, `ReconcileOutcome`, `PROJECTION_JOURNAL_DAYS`.

### Memory tools (comms + subagents)

- `apps/api/app/agents/tools/memory_tools.py` — LangChain tools: `add_memory`, `search_memory`, `update_memory`, `forget_memory`, `get_journal`, `search_journal`, `read_memory_document`. Each emits a `memory_data` stream event with a discriminated `action` field (the frontend contract).

### Memory prompts & docs

- `apps/api/app/agents/prompts/memory_prompts.py` — `SEARCH_MEMORY`, `ADD_MEMORY`, `FORGET_MEMORY`, `GET_JOURNAL`, `SEARCH_JOURNAL`, `READ_MEMORY_DOCUMENT` + per-integration `*_MEMORY_PROMPT` for context.
- `apps/api/app/templates/docstrings/memory_tool_docs.py` — tool docstrings.
- `apps/api/app/agents/workspace/system_docs.py` — `MEMORY_GUIDE_MD`.

### Active learning

`memory_node` (`apps/api/app/agents/core/nodes/memory_node.py`) is the end-graph hook on the comms turn. It runs LLM-based memory extraction passively, so conversational disclosures become durable memories without explicit `add_memory` calls. Subagents do NOT run it — they see the same thread comms already ingested.

Each run learns only what the thread gained since its mark, one run per thread at a time. The mark moves only once `retain` returns, and `retain` raises when extraction failed, so an outage is retried on the next turn. The new exchanges are stored verbatim first, whatever extraction finds. `gaia_memory_job_total` counts how each run ended, which the `gaia-memory-jobs-failing` alert reads.

### Frontend types

- `libs/shared/ts/src/types/memory.ts`.

---

## 9. Tools

### 9.1 Coding / sandbox tools (executor + subagents)

- `apps/api/app/agents/tools/coding/bash_tool.py` — `bash` (persistent shell, runs in user's E2B sandbox, base64 artifact publish, `truncate_head_tail` output cap, Prometheus `Counter`, `with_rate_limiting`).
- `apps/api/app/agents/tools/coding/read_tool.py` — `read` (reads via host-side JuiceFS mount to avoid sandbox spin-up; falls back to sandbox read in native dev; cap `MAX_SANDBOX_READ_BYTES = 10 MB`, `DEFAULT_LIMIT = 2000`, `MAX_LIMIT = 10_000`).
- `apps/api/app/agents/tools/coding/edit_tool.py` — in-place edits.
- `apps/api/app/agents/tools/coding/write_tool.py` — file writes.
- `apps/api/app/agents/tools/coding/_artifacts.py` — `publish_artifact` (sends inline files to frontend).
- `apps/api/app/agents/tools/coding/_context.py` — `get_session_id`, `get_user_id`, `safe_emit`, `canonical_path`, `sh_quote`.
- `apps/api/app/agents/tools/file_tools.py` — higher-level file ops.
- `apps/api/app/agents/tools/context_tool.py` — file/context gathering.

### 9.1b The execute proxy & code mode

Integration tools (Composio + MCP — the thousands) are **never bound** to the model. `retrieve_tools` returns their **schema docs**, and one proxy runs them:

- `apps/api/app/agents/tools/execute/dispatch.py` — `dispatch_tool(user_id, tool_name, data, config)`: the single resolve → validate (`args_schema`, stands in for provider constrained decoding) → invoke → analytics core. Instrumented: Prometheus `gaia_execute_dispatch_total{outcome}`, PostHog `tool:execute_failed` + `tool:used{via=execute|bound}` — invalid_args/ok is the migration's retries-per-successful-action health ratio.
- `apps/api/app/agents/tools/execute/resolver.py` — name → BaseTool across the registry, the per-user `MCPClient`, and on-demand Composio catalog materialization (`get_tools_by_name`).
- `apps/api/app/agents/tools/execute/execute_tool.py` — `execute(task_description, tool_name, data)`, bound to executor + subagents. `task_description` is the tool card's display label.
- `apps/api/app/agents/tools/execute/schema_docs.py` — compact budgeted schema docs: description + depth-pruned args JSON only (construction needs constraints; never clipped mid-JSON). **Return shapes are deliberately NOT in discovery docs** — they are explored on demand so context pays for a shape only when something consumes it. Shapes are never invented: provider-supplied (`wrap_tool` copies Composio's `output_parameters` onto `tool.metadata`) or **observed** (`app/services/tool_shape_service.py` + `tool_output_shapes` table, contract-tested — every successful integration dispatch fire-and-forgets a genson merge of the real output's structure; keys/types only, arrays sampled, wide/value-keyed dicts collapsed to maps, never values). **Observed shapes are scoped** (`ResolvedTool.shape_scope`): `global` for catalog tools, `mcp:<integration_id>` for MCP — a private server's shapes never cross users; the resolver is the access gate. Shapes render as **compact type notation** (`{data:{messages:{id?:str}[]}, successful:bool}`, 10-500x smaller than schema JSON).
- The shape lookup — one assembler (`apps/api/app/agents/tools/execute/tool_info.py::full_tool_info`), two transports: host-side bound tool `get_tool_schema(tool_name)` (`schema_tool.py`, bound wherever execute is; returns args JSON + type notation, never raw schema JSON — a provider schema can be 306K chars) and `POST /api/v1/sandbox/tool-schema` (token-authed, shares the execute budget) consumed by `gaia.schema("TOOL")`, cached one-file-per-tool at `/workspace/.gaia/tools/` (TTL cache of the host store, in GAIA's workspace dot-dir; when E2B<->JuiceFS is reliable the global-scope set moves to the shared `_system` overlay and is symlinked in, MCP scopes stay in the user workspace).
- `apps/api/app/agents/tools/execute/unwrap.py` — `unwrap_execute_call`: the ONE unwrap every name-keyed seam imports (HIL gate `hil/utils.py::unpack_tool_call` + sibling scan, streaming `agent_utils.py::format_tool_call_entry`, analytics, timeout exemption). Without it a destructive tool classifies as the harmless proxy.
- **Code mode (bash-driven)** — every `bash` invocation seeds a stdlib `gaia.execute()` client (`apps/api/app/services/sandbox/execute_client.py`) and injects a per-invocation HMAC token (`apps/api/app/services/sandbox/execute_token.py`) into that command's process env, TTL-bound to the command's own timeout. Scripts call GAIA tools via `from gaia import execute`; the sandbox's only door back is `POST /api/v1/sandbox/execute` (`apps/api/app/api/v1/endpoints/sandbox_execute.py`, token-auth, WorkOS-excluded) → the same dispatch core; credentials never enter the sandbox. **No approval gate by design** — the blast radius is bounded server-side instead: per-token call budget + per-minute rate limit + an audit entry per call (see `execute_client.py` for the threat model). Ships dark until `SANDBOX_EXECUTE_TOKEN_SECRET`/`SANDBOX_EXECUTE_CALLBACK_URL` are set.
- Internal tools (coding, orchestration, memory, todos, webpage/research) still bind directly, as does the `use_direct_tools` subagent fast path (which binds its whole space wholesale) — the proxy covers the retrieval-based long tail, and declared `auto_bind_tools`/`extra_initial_tools` split by kind: internal names bind at startup, integration names preload as schema docs in context and run via `execute`.

### 9.2 Tool discovery (`retrieve_tools`)

- `apps/api/app/agents/tools/core/registry.py` — `ToolRegistry`, `DynamicToolDict` (a `Mapping[str, BaseTool]` that lets tools added after graph compilation be visible to the agent), `get_tool_registry()` async singleton. `_CatalogToolMeta` — lightweight provider-tool metadata for warmup-time indexing.
- `apps/api/app/agents/tools/core/retrieval.py` — `get_retrieve_tools_function()` factory. Supports semantic search that loads its best matches (query mode), exact binding (exact_tool_names mode), namespace filtering by user's connected integrations, subagent filtering. `WEBPAGE_TOOLS = [web_search_tool, fetch_webpages, deep_research]`. `_user_mcp_tool_names(user_id)` reads live tools from `MCPClient._tools` (post-resilience refactor).
- `apps/api/app/db/vector/catalog_store.py` — `CatalogStore` (a LangGraph `BaseStore` over the `catalog_embeddings` pgvector table: tool, subagent-pointer and trigger documents, embedded with `app/embeddings/engine.py`'s `active_model()`) and `get_catalog_store()`. `catalog_provider.py` seeds it at boot by content hash (`tool_catalog.py`, `trigger_catalog.py`, `knowledge_catalog.py` for `docs/GAIA.md`, shipped in the API image); `index_tools_to_store` syncs one namespace on connect.
- `apps/api/app/agents/tools/core/tool_runtime_config.py` — `build_child_tool_runtime_config`, `build_create_agent_tool_kwargs`, `build_provider_parent_tool_runtime_config`, `build_executor_child_tool_runtime_config`.

### 9.3 Subagent coordination

- Background results need no join tool: a finished background subagent lands its result in the executor inbox (waking a rested executor), and the pre-model drain hook injects it before the next reasoning step. Steering is `list_running_subagents` / `message_subagent` / `cancel_subagent`. A background subagent parked on an approval announces itself the same way and resumes on its own when the user decides (see §4 Delegation).

### 9.4 Lifecycle / orchestration

- `apps/api/app/agents/tools/executor_tool.py` — `call_executor`, `cancel_executor` (see §3).
- `apps/api/app/agents/tools/finish_task_tool.py` — `finish_task` (subagents signal completion with the final answer; absence = normal AIMessage). The executor binds it too and declares an `outcome` (`OutcomeState`: done / schedule / subscribe).
- `apps/api/app/agents/tools/ask_user_tool.py` — `ask_user`, the executor's other ending: one question only the user can answer (an integration, a resource to pick or share, a login, a plan choice, a yes before an irreversible action), optionally `resume_when_connected=<integration>`. It ends the run (the executor graph's `turn_ending`) with the question as its result; `WorkFinished.awaits_decision` marks it. The question is a wait (`WaitCondition.QUESTION_ANSWERED`, subject = the asking conversation, waiter = the run's chat, todo or workflow, live `QUESTION_TTL` = 3 days) in `services/wait_service.py`, told to the user on the approvals' path (`hil/notify.notify_question_pending`, only from GAIA's own chats). The next `call_executor` in that conversation takes it (`take_question`) and continues the same executor thread with the answer (`wait_prompts.question_answered_brief`); a met wait of the same waiter (connecting the integration) answers it by event: a todo runs on its parked thread, a workflow fire closes it. While it is open a todo's scheduled fires are held (`tracked_todo_tasks._asking_result`: next occurrence, or a one-time todo's check at the expiry) and a workflow's scheduled fire is skipped (`workflow_tasks._skip_asking_fire`). Expiry is quiet: the next fire runs normally.
- `apps/api/app/agents/core/outcome_review.py` — `review_outcome` checks that declared outcome against the delegation's successful tool calls (done needs work, schedule a reminder or a scheduled/recurring tracked todo, subscribe a trigger watch). An unbacked declaration is nudged once (`create_agent._after_finish_task`), then delivered under an "unverified" note; a verified one picks the reply shape (`comms_prompts.outcome_delivery_note`, appended in `executor_runner._review_outcome_note`). `app/agents/core/delegation_window.py` owns `current_delegation` / `running_turn_start`, the slice every per-run check counts over.
- `apps/api/app/agents/tools/skill_tools.py` — see §7.

### 9.5 Workflows, todos, notifications, etc.

- `apps/api/app/agents/tools/workflow_tool.py` + `workflow_shared_tools.py` — see §10.
- `apps/api/app/agents/tools/notification_tool.py` — see §11.
- `apps/api/app/agents/tools/reminder_tool.py` — reminders.
- `apps/api/app/agents/tools/todo_tool.py` — classic user-facing todos.
- `apps/api/app/agents/tools/todo_tools.py` — `plan_tasks`, `update_tasks` (in-state todo channel).
- `apps/api/app/agents/tools/tracked_todo_tools.py` — see §12.
- `apps/api/app/agents/tools/instructions_tools.py` — `get_user_instructions` / `update_user_instructions` (executor: any scope) and `update_integration_instructions` (subagents: an integration scope, never global); see §16 Prompt layers.
- `apps/api/app/agents/tools/integration_tool.py` — integration-agnostic tools.
- `apps/api/app/agents/tools/research_tool.py` — `deep_research` (Tavily + multi-source synthesis).
- `apps/api/app/agents/tools/webpage_tool.py` — `fetch_webpages`, `web_search_tool`.
- `apps/api/app/agents/tools/manual_tool.py` — `read_manual` (procedural docs).
- `apps/api/app/agents/tools/flowchart_tool.py` + `apps/api/app/agents/templates/flowchart_template.py` — flowchart rendering.
- `apps/api/app/agents/tools/image_tool.py` — image generation/handling.
- `apps/api/app/agents/tools/weather_tool.py` — weather.
- `apps/api/app/agents/tools/support_tool.py` — support ticket creation.

---

## 10. Workflows

- `apps/api/app/services/workflow/`
  - `service.py` — `WorkflowService` CRUD.
  - `trigger_service.py` — `TriggerService` (composio triggers: gmail, calendar, slack, github, linear, todoist, sheets, docs).
  - `scheduler.py` — cron-based scheduled workflow execution.
  - `queue_service.py` — workflow execution queue.
  - `execution_service.py` — execution records and the fire's failure types.
  - A fire runs on the conversation step: `WorkflowFired{run: WorkflowRun}` (`apps/api/app/models/conversation_log_models.py`) carries the workflow card, trigger context, execution id (the run-record key), the fire's busy-lock reservation and timezone; `comms_turn.build_comms_turn` builds the turn from it, and `await_outcome` reports the run back to the ARQ job.
  - `generation_service.py` — AI workflow generation from natural language.
  - `context_extractor.py` — `WorkflowContextExtractor` (extracts context from conversation).
  - `workflow_subagent.py` — `WorkflowSubagentRunner` (subagent that generates workflows).
  - `subagent_output.py` — parses subagent JSON responses.
  - `trigger_search.py` — trigger search for `search_triggers` tool.
  - `notifications.py` — workflow notification rules.
  - `validators.py` — workflow validation.
  - `conversation_service.py` — conversation-bound workflows.
- `apps/api/app/agents/tools/workflow_tool.py` — `create_workflow`, `list_workflows`, `search_triggers`, `run_workflow`, etc. Uses `WorkflowSubagentRunner`. Direct creation for simple triggers; confirmation-required for integration triggers with config fields.
- `apps/api/app/agents/tools/workflow_shared_tools.py` — `SUBAGENT_WORKFLOW_TOOLS` shared between executor and the workflow subagent.
- `apps/api/app/models/workflow_models.py` — `Workflow`, `CreateWorkflowRequest`, `UpdateWorkflowRequest`, `WorkflowExecutionRequest`, `WorkflowExecutionResponse`, `WorkflowStatusResponse`, `TriggerConfig`, `TriggerType`, `PublicWorkflowsResponse`.
- `apps/api/app/models/trigger_config.py` — `TriggerConfig`, `TriggerConfigFieldSchema`, `WorkflowTriggerSchema`.
- `apps/api/app/services/system_workflows/`
  - `provisioner.py` — auto-provisions workflows on integration connect.
  - `definitions/` — built-in workflows: `definitions/calendar.py` (calendar-triggered workflows). Gmail gets the Inbox desk tracked todo instead (`app/services/todos/inbox_desk.py`).
  - `behaviour.py` + `registry.py` — what each system workflow declares beside its definition (listed, pausable, notify on failure, its cron, the queue its fires run on, and the work each fire starts ahead of itself); the engine reads `behaviour_of(key)`. The briefs (`definitions/briefing.py`) run on the brief queue and refresh their scouts on the scout queue `SCOUT_REFRESH_LEAD` before the slot (`workers/tasks/scout_tasks.refresh_scouts_task`), so the brief takes the refreshed results and runs scouts itself only when none are waiting.
- `apps/api/app/workers/queue_workers.py` — the arq Workers serving their own queues inside the API process, each with its own concurrency (brief fires and scout refreshes: `brief_workers.py`, sized by `constants/brief_slots.py`). Started last by the API lifespan (`app/core/lifespan.py`), closed first; one that stops on its own takes the process down. There is no separate worker service: jobs run inside the API process (`gaia-backend`).
- `apps/api/app/services/scheduler_service.py` — `ScheduledTaskStatus` model + scheduler.
- `apps/api/app/agents/prompts/workflow_prompts.py` — `WORKFLOW_AUTO_NOTIFY_SECTION`, `WORKFLOW_SILENT_NOTIFY_SECTION`.
- Frontend: `libs/shared/ts/src/types/workflow.ts`, `libs/shared/ts/src/api/workflowsApi.ts`, `libs/shared/ts/src/hooks/useWorkflowsBase.ts`, `libs/shared/ts/src/workflows/`.

---

## 11. Notifications

- `apps/api/app/agents/tools/notification_tool.py` — `get_notifications`, `search_notifications`, `mark_notifications_read`, `send_notification`, `get_notification_count`, `get_notification_preferences`. Uses `get_stream_writer` to push real-time updates.
- `apps/api/app/services/notification_service.py` — `NotificationService` facade around `NotificationOrchestrator`.
- `apps/api/app/services/notification/`
  - `orchestrator.py` — multi-channel routing.
  - `channels.py` — `ChannelAdapter`.
  - `actions.py` — `ActionHandler`.
  - `channel_preferences.py` — per-channel user prefs.
- `apps/api/app/models/notification/notification_models.py` — `NotificationRecord`, `NotificationRequest`, `NotificationType`, `NotificationStatus`, `NotificationSourceEnum`, `ChannelConfig`, `BulkActions`.
- `apps/api/app/constants/notifications.py` — `ALL_AUTO_INJECTED_CHANNELS`, `CHANNEL_TYPE_INAPP`.
- `apps/api/app/services/outbound_delivery.py` — proxies notifications to the right channel (in-app, email, bot, push).
- Frontend: `libs/shared/ts/src/types/notification.ts`, `libs/shared/ts/src/api/notificationsApi.ts`, `libs/shared/ts/src/hooks/useNotificationsBase.ts`.

---

## 12. Todos (three parallel systems)

### A) Lightweight in-conversation todos (in-state task list)

- `apps/api/app/agents/tools/todo_tools.py` — `plan_tasks`, `update_tasks`. Uses `InjectedState` and `Command(update=...)` to write directly to the `todos` channel. Emits `todo_progress` events via `get_stream_writer()`.
- `create_todo_pre_model_hook` injects task context into the latest non-memory SystemMessage before each LLM call.

### B) Tracked todos (durable, file-backed notes, cross-conversation)

- `apps/api/app/agents/tools/tracked_todo_tools.py` — `create_tracked_todo`, `update_tracked_todo`, `complete_tracked_todo`, `search_todo_context`, `list_tracked_todos` (lifecycle + metadata only). Backed by `apps/api/app/services/tracked_todo_service.py`, with completion and run scheduling in `apps/api/app/services/todos/tracked_lifecycle.py` (below both it and `todo_service.py`). Supports cron recurrence + timezone-aware fire times.
- Every scheduled or triggered run (`apps/api/app/workers/tasks/tracked_todo_tasks.py`) runs on the executor directly, never through comms, from the todo's canvas, activity and references (`apps/api/app/agents/core/background/todo_run.py`). Tracked todos never get a workflow (a playbook replay would freeze the calls); classic todos (C) still auto-generate one.
- A scheduled fire runs only if the todo's stored `scheduled_at` still names it: ARQ cannot cancel a deferred job, so that check is how a reschedule retires the old one.
- A trigger subscription may end on its own (`apps/api/app/services/triggers/subscription_lifetime.py`): `max_fires` is spent by one atomic claim per matching event (the last fire's run is told, then the watch is deleted; a failed fire gives its claim back), and `expires_at` is an ARQ job per subscription (`apps/api/app/workers/tasks/trigger_expiry_tasks.py`) that wakes the todo with `gaia_subscription_expired` when the watch never fired and deletes it quietly when it did. A cron sweep re-arms an expiry whose job was lost.
- The run's result is delivered once, by `apps/api/app/agents/core/background/todo_run_delivery.py`: comms decides whether it is worth a message (or calls `stay_silent`), `notify_on_run` is read at the end of the run, and activity.md records the outcome either way. A todo whose kind sets its own report form (`ExternalRefSource.owns_report_form`: the Inbox desk, an email thread) has its report sent as written, so its run says when that report holds nothing for the user: `finish_task(nothing_for_user=true)`, read by `outcome_review`, sends nothing without asking comms.
- Working notes are two files per todo, `/workspace/gaia-tasks/<slug>-<shortid>/canvas.md` (recall doc) and `activity.md` (dated log), which the executor reads and edits with the generic `read`/`edit`/`write` tools.
- Ownership: every tracked todo carries `## Done when` and `## Evidence` canvas sections (`create_tracked_todo(done_when=, evidence=)`), and is never left open with nothing to wake it. `outcome_review.todo_left_asleep` flags a delegation that creates one with no schedule, recurrence or watch and arms nothing after, or a run whose brief carries `TODO_REARM_TAG` (added by `todo_run_prompt` when the todo has no recurrence and no watch sure to wake it: a watch with an `expires_at` that has fired ends quietly at that deadline, `TriggerSubscription.assures_a_wake`) and neither closes nor re-arms it; both get one completion nudge, then deliver as unverified. Comms hands news about an active tracked todo to the executor bound to it, which checks Done when and closes or moves it.
- `apps/api/app/services/gaia_task_files.py` — routes those paths inside the file tools to the todo document (`canvas_content` / `activity_content`), so the notes work in native dev with no JuiceFS and the disk tree stays a read-only projection.
- `apps/api/app/services/todo_canvas_storage.py` — read/write/append, through the todos repository, for canvas, activity and log bodies; every write re-embeds the todo's canvas in Postgres (`canvas_embeddings`).
- `apps/api/app/services/todo_activity.py` — the code-written half of activity.md: every lifecycle event (schedule and delivery changes with who made them, runs and their outcome, watches, trigger fires, retries, failure, completion) as `- <time> [event] detail`. The agent's own writes to activity.md are append-only, and canvas.md writes must keep the template's sections once each with no log inside (`canvas_markdown.canvas_problems`).
- `apps/api/app/services/canvas_markdown.py` — section helpers, the canvas shape rules, and `normalize_canvas` (activity-like sections and dated blocks → activity.md, repeated sections merged, missing sections added), which creation and the maintenance sweep apply.
- `apps/api/app/db/repositories/todos.py` — `todo_repository` over the `todos` table.
- `apps/api/app/services/user_todos_fs.py` — VFS projection of todos.
- `apps/api/app/services/gaia_tasks_fs.py` — VFS projection of GAIA tasks.
- `apps/api/app/models/todo_models.py` — `TodoModel`, `TodoUpdateRequest`, `TodoResponse`, `Priority`, `ProjectCreate`, `SubTask`.
- `apps/api/app/constants/todos.py` — `GAIA_TRACKED_LABEL`.
- `apps/api/app/db/vector/canvas_vectors.py` — pgvector-backed `search_canvas_context` for cross-todo semantic search; `todo_vector_utils.py` does the same for todos. `scripts/reindex_vectors.py` (release step `fill_user_vectors`) re-derives todo, canvas, document and public-integration vectors from their Postgres rows.

### C) Classic user-facing todos (CRUD UI)

- `apps/api/app/agents/tools/todo_tool.py` — `create_todo`, `update_todo`, `delete_todo`, `bulk_complete_todos`, `bulk_move_todos`, etc.
- `apps/api/app/services/todos/todo_service.py`, `todo_bulk_service.py`, `sync_service.py` — service layer.
- Frontend: `libs/shared/ts/src/types/todo.ts`, `libs/shared/ts/src/api/todosApi.ts`, `libs/shared/ts/src/hooks/useTodosBase.ts`, `libs/shared/ts/src/todos/`.

---

## 13. Sandbox (E2B)

- `apps/api/app/services/sandbox/`
  - `pool.py` — `SandboxPool` (per-user `AsyncSandbox` pool with `asyncio.Lock` and refcount; Prometheus `set_sandbox_pool_size` gauge; per-shard tracking for `JUICEFS_NUM_SHARDS`).
  - `lifecycle.py` — acquire / release / pause-on-idle (refcount-based kill timer).
  - `shard_router.py` — `shard_for(user_id)` distributes users across E2B sandboxes.
  - `__init__.py` — `acquire_sandbox(user_id)` entrypoint + `SandboxAcquisitionError`.
- `apps/api/app/constants/sandbox.py` — `BASH_DEFAULT_TIMEOUT_SECONDS`, `BASH_MAX_COMMAND_LENGTH`, `BASH_MAX_TIMEOUT_SECONDS`, `WORKSPACE_TMP_SUFFIX`.
- All coding tools (bash, read, edit, write) target the user's E2B sandbox + JuiceFS mount — on GAIA Cloud.
- Self-host: `local_sandbox.py` (`LocalDockerSandbox`) runs them in local containers when `use_local_sandbox()` (`lifecycle.py`) says so (opted in with `gaia up --code-sandbox`, no E2B key saved); files live in the `local_workspace` volume; `legacy_workspace_migration.py` moves an older layout. Its image is built on the host from `local_sandbox.Dockerfile` (tagged by the file's hash) and shares E2B's `/home/user` agents' home, so coding-agent runs take one path on both backends; their hooks report to `LOCAL_SANDBOX_LAB_EVENTS_CALLBACK_URL` (the proxy via the host gateway, set by `docker-compose.sandbox.yml`).

---

## 14. MCP

- `apps/api/app/services/mcp/mcp_client.py` — `MCPClient` (source of truth for live per-user MCP tools; owns the warm sessions). A server tool named like a GAIA tool (Dodo Payments' `execute`) is renamed `<integration>_<name>` at connect (`_rename_shadowing_tools`), else GAIA's tool shadows it unreachably; the same rename applies when another of the user's MCP servers already holds the name (`posthog_search` beside `context7_search`), so `execute` resolves one tool per name per user. The adapter still calls the server by its own `mcp_name`.
- `apps/api/app/services/mcp/mcp_token_store.py` — `MCPTokenStore(user_id)` (stores OAuth tokens for auth-required MCP integrations).
- `apps/api/app/constants/mcp.py` — `INSTACART_MCP_SERVER_URL`, `YELP_MCP_SERVER_URL`, etc.

---

## 15. LLM Layer & LangGraph Override

- `apps/api/app/agents/llm/client.py` — `init_llm()`, `chat_routes()` / `one_shot_route()` (which configured provider serves a use), `resolve_model()`.
- `apps/api/app/agents/llm/lane.py` — `ModelLane`, `resolve_lane()`: the model each agent role runs on; `dev_lane.py` is the development model picker.
- `apps/api/app/agents/llm/vision/` — describing images for models without vision; `model_catalog.py` — model metadata.
- `apps/api/app/constants/providers.py` — provider catalog: `CredentialProviderName`, `PRESETS`, `ProviderFeature` / `PROVIDER_FEATURES`.
- `apps/api/app/agents/llm/chatbot.py` — chatbot-specific client.
- The graphs' retry policy is the `RetryPolicy()` in `apps/api/app/override/langgraph_bigtool/create_agent.py`.
- `apps/api/app/override/langgraph_bigtool/create_agent.py` — custom `create_agent` that integrates with the tool registry.
- `apps/api/app/override/langgraph_bigtool/hooks.py` — `HookType`.

---

## 16. Cross-Cutting Concerns

- **Tracing** — LangSmith (`@traceable` decorators in `executor_runner.py`) + Langfuse (`trace_id_for_message` in `app/config/langfuse.py`).
- **Rate limiting** — `apps/api/app/api/v1/middleware/tiered_rate_limiter.py`, `apps/api/app/decorators/rate_limiting.py`. Used by `notification_tool`, `workflow_tool`, `bash`, `read`, etc.
- **Entitlements (paid-only gate)** — `apps/api/app/api/v1/middleware/entitlement.py` + `entitlement_allowlist.py`. Deny-by-default: **every new authenticated route 402s unless its prefix is added to `FREE_PATH_PREFIXES`**. Distinct from rate limiting — that caps how much a plan may use, this blocks a plan with none at all. Workers and the bot router are outside the middleware and gate themselves with `app/decorators/entitlements.py`. See `apps/api/CLAUDE.md` § Entitlements.
- **WebSocket** — `apps/api/app/core/websocket_manager.py` (real-time bot/event push).
- **Caching** — `apps/api/app/decorators/caching.py` (`Cacheable`, `CacheInvalidator`).
- **API client (TS)** — `libs/shared/ts/src/api/apiClient.ts`, `queryBuilder.ts`, `responseNormalizer.ts`.
- **Validation schemas (TS)** — `libs/shared/ts/src/validation/` (Zod for workflowSchemas, todoSchemas, reminderSchemas).
- **Workspace path helpers** — `apps/api/app/agents/workspace/paths.py` (canonical `/workspace/...` paths, session_dir, runs_log_dir).
- **Namespace derivation** — `apps/api/app/helpers/namespace_utils.py` (derives tool namespace from integration_id + server_url).
- **Wide-event logging** — `libs/shared/py/wide_events.py` (used throughout for structured logging with `log.set(...)`).

### Prompt layers and precedence

What an agent sees, in injection order:

| Layer | Source | Slot | Who edits it |
|---|---|---|---|
| Platform rules (safety, privacy, approvals, tool and output contracts) | static prompts (`comms_prompts.py`, `subagent_prompts.py`, `agent_template.py`) | `STATIC` | engineers |
| Product defaults (tone, format, proactivity) | same static prompts | `STATIC` | engineers |
| Standing instructions: `global` scope for every tier, an integration's scope for that integration's work | `user_instructions` table via `app/services/user_instructions_service.py`, rendered by `app/agents/prompts/user_instructions_prompts.py` | `DYNAMIC_STABLE` (sections `global_instructions`, `integration_instructions`) | the user (`/api/v1/instructions/{scope}`, revision-guarded) and the agent (`update_user_instructions`) |
| Task context (active tracked todo, workflow brief, memory recall, time) | `app/agents/context/fetchers.py` | `TODO_CONTEXT` / `MEMORY_RECALL` / `TIME` | nobody; injected per run |
| Skill instructions | `skills` collection + builtin skills, read on demand | tool results | the user and the agent (`save_learned_skill`, `update_skill`) |

Precedence (`INSTRUCTION_PRECEDENCE_RULES`, in the comms, executor and base subagent static prompts): platform rules always win; among user-level sources the more specific wins (current message, then the active task's notes, then the skill for the task, then standing instructions); memories and tracked-todo notes are facts and state, never instructions.

Enforcement: the boundaries that matter are code, not prompt text (the HIL gate, tool permissions, integration scoping), so no instruction can switch them off. Standing instructions are fenced in a `<user_instructions scope="...">` block whose tags are escaped inside user text, so the content cannot close the fence. Routing: a lasting preference about how GAIA behaves is a standing instruction; a reusable procedure is a skill; ongoing work and its state is a tracked todo; facts about the user are memory.

---

## Self-host

- **CLI and installer**: `packages/cli/` (`gaia up` and every self-host command; see `packages/cli/CLAUDE.md`), `packages/cli/install.sh` hands its screen to `gaia up`.
- **Stack**: `packages/cli/selfhost/` (`docker-compose.selfhost.yml`, the sandbox, bot and build overlays, Caddyfile, bot override); one-click templates in `deploy/` and `render.yaml` (see `infra/docker/CLAUDE.md`).
- **Deployment profile**: `apps/api/app/config/deployment.py` (capabilities off `ENV` / `AUTH_MODE` / `BLOB_STORE`) and `capability_requirements.py` (keys each capability needs).
- **Instance credentials**: `apps/api/app/services/providers/` (one read path, one write path; see `apps/api/CLAUDE.md` → Providers & credentials), `services/runtime/` + `core/runtime_config_subscriber.py` (cross-pod invalidation).
- **Endpoints**: `setup.py`, `setup_composio.py`, `setup_composio_toolkits.py` (first-run wizard, providers, Composio catalog), `auth_local.py` (local accounts), `members.py` (invites), `readiness.py`, `blob.py` (`services/blob_store.py`); `dependencies/instance_admin.py` guards admin routes.
- **Composio on self-host**: `services/composio/toolkit_catalog.py`, `toolkit_enablement.py`, `instance_toolkits.py`, `auth_config_*.py`.
- **Web**: `apps/web/src/features/setup-wizard/`, Settings → Providers & Tools (`features/settings/components/providers/`), Integrations setup and Members (`features/settings/components/`).

---

## Browser automation

The executor drives a real browser itself, by writing Python, inside its own run: no separate browser agent, no background job. A conversation has one main browser and any number of named ones (`browser="Tally form"` on every tool, keyed by `services/browser/names.py`; at most `BROWSER_MAX_LIVE_PER_USER` live per user, a waiting named one paused to make room). A spawned subagent drives a named browser of its own, so several forms are filled side by side; the executor finds each by name (`services/browser/chat_browsers.py` lists them in its context and comms') and asks for their final steps. A browser outlives the run that opened it, so the next turn (or the next run) reattaches to it.

- Tools: `apps/api/app/agents/tools/browser_tools.py`. `browser_open` (start a browser on a page, with optional `secrets`), `browser_python` (one cell of Python on the live browser), `browser_submit` (let one held final step through, HIL-gated), `browser_handoff` (give a step to the user) and `browser_close` (end it, with the result card). The executor carries only `browser_open` until a browser is open (`BrowserSessionToolsMiddleware`, `app/agents/middleware/browser_session_tools.py`); `BrowserStopMiddleware` (`browser_stop.py`) answers in the model's place once the run hits its time cap (`services/browser/run_rules.py`, `run_stop.py`). The tools are registered as the `browser` category when the deployment has `browser_automation`, and rate-limited as `browser_automation`. Their descriptions are `app/templates/docstrings/browser_docs.py`; their constants and messages `app/constants/browser.py`.
- Cells: `browser_python` (`services/browser/python_cell.py`) runs the cell in the user's E2B sandbox through `sandbox_runner.py`, which keeps GAIA's runner there (`apps/api/scripts/sandbox_browser/gaia_browser.py`: browser-use's own `Browser` and REPL, pinned by `BROWSER_USE_VERSION` in `app/constants/browser_sandbox.py`) attached to the host's gated CDP route for this session. A cell answers with its output, the page as a numbered list (`page_list.py`: whole on a new page, only what changed on the same one), the tab it left, other tabs and any screenshot; `click(n)` and `fill(n, text)` act by those numbers. While it runs it may ask GAIA two questions on stdout (answered on stdin, so the sandbox needs no route to the API): check held page JavaScript, or type a secret. No `browser_use` import exists in the API itself.
- The gate: the host's CDP proxy (`browser_host/proxy.py`) gates the sandbox's connection. `cdp_policy.py` says which commands are gated and which events never reach the sandbox (request bodies, typed secrets masked everywhere); `proxy_gate.py` reads the page through the client's own session and decides each gated input with `irreversible.py` (the one owner of what is plainly a final step, by its English words or its form, and what is plainly harmless, by what the element is and never by words) and `user_only.py` (CAPTCHAs, security warnings, password and code fields). A refusal is kept in the session's `GateRecord` (`gate_records.py`) and its id relayed to the API. Page JavaScript that changes the page, and a press neither rule settles, are held as `needs_check`: `page_check.py` asks Jev, which clears only what it is sure is harmless (permitted once on the host); a second model (`ModelUse.HELPER`) words anything else for the user, never downgrades the step Jev named, and decides alone when Jev is unsure or gives no answer. The `page-check` eval suite is its proof. A final step stops the cell; `browser_submit` asks the user and arms a permit for exactly that action, which the next cell repeats. The gate fails closed: what it cannot read is refused.
- Files: a cell's `attach(n, path)` sends a file of the user's to the host in parts (`browser_host/attaching.py`), which asks the user as a final step of kind `send` for exactly that file in exactly that field, then hands Chrome its path. The host keeps attached files until the session ends. A page's downloads land in the session's own directory on the host (`browser_host/downloads.py`, Chrome only; 25 MB a file, 10 a session) and a cell's `save_download(path)` copies the newest one into the sandbox. Chrome reports every session's downloads to every connection, so the proxy withholds those events and a session lists only files that landed in its own directory.
- Live browser lifecycle: `live.py` keeps this process's session and reattaches any other process over the Redis record (`store.py`), whose TTL is the idle window (`BROWSER_IDLE_SECONDS`): every tool call restarts it, and a lapsed record is released, its logins saved (`storage_persistence.py`). Every write of the record, from whichever process, holds the host context for the record's own lifetime (`live._save`, `host_client.renew_session_lease`), so a deploy or a crash never costs a waiting browser its context; the process holding it checks its deadline and releases or pauses it. Every tool call runs under the browser's lock.
- Cards: `cards.py` shows the `browser_task_data` cards (session, steps with photos via `screenshots.py` and `shot_store.py`, handoff, result with its replay via `replay.py`) on the executor run's own stream, for the web chat and the bots alike. `browser_close` emits `browser:task_finished` after its result card.
- Handoff: `browser_handoff` records a pending handoff on the browser's record (`services/browser/handoff.py`), shows its card with a live view (`live_view.py`, with a capability link for bot users; one opened after it lapsed offers Reopen, which asks GAIA in the user's chat for a new one: `handoff_buttons.py`), and returns at once: the executor ends its run with an ask. The user answers by the card's buttons (`handoff_buttons.py`), the bot live-view page, or in chat: a reply wakes comms, which hands it to a new executor run, and that run's first browser call settles the handoff as carried on (`live._answered`). Comms has no browser tools. A Stop covering the task that drove the browser, or a full Stop that spared no run driving it, closes the browser and its handoff (`work_cancel.py`).
- Engines: the browser opens on the Chrome host (`session.chrome_host_url`: `BROWSER_CHROME_HOST_URL`, else `BROWSER_HOST_URL`). Chrome is Playwright's headless shell (or `CHROMIUM_BIN`) unless a deployment sets `BROWSER_HOST_FORTRESS=true` (off by default, self-host and dev included): then the host launches Fortress (`tiliondev/fortress`, a Chromium fork that sets the fingerprint in C++), which only the `gaia-fortress` image (`apps/api/Dockerfile`'s `fortress` target; the default `gaia` image never downloads it) installs as a pinned, SHA-256-checked release at `/opt/fortress`; a host with the flag on and no Fortress fails at startup naming that image. CI installs from the same pin (`FORTRESS_BIN`, `scripts/ci/browser.sh`) for Fortress's own identity test only; the browser stack runs Chrome. Production's Chrome host runs it (the `gaia-fortress` image, set in gaia-infra). A reported hang of the whole engine when Enter submits a form did not reproduce on the pinned v156 in 10 variants (GET and POST forms, password fields, slow POSTs, headless and headed) through the real host path (measured 2026-12-03); it is untested only against CI's local test site with `BROWSER_HOST_TEST_CA_FILE`. The host runs one engine for every user, so Fortress launches with every `--uxr-*` surface pinned to one persona (`app/constants/fortress.py`): every context presents the same identity, page-side values equal to its headers; only canvas/audio noise differs per context. `FORTRESS_TIMEZONE` and `FORTRESS_LANGUAGES` are settings, because a pinned timezone turns off Fortress's egress-geo matching: production sets them to its egress country's, and the languages must start with `en-US`. `TILION_LICENSE_KEY` is passed to Fortress when set; the pinned v156 runs its strongest engine with or without it (measured 2026-12-03). GAIA adds no fingerprint script and no User-Agent of its own on either engine. Fortress ships no macOS build of the pinned release. The host can also run Obscura (`BROWSER_ENGINE=obscura` on `BROWSER_HOST_URL`); Browser-Use patches that work around Obscura gaps apply to Obscura sessions only (`app/patches/obscura_sessions.py`).
- Egress: `BROWSER_HOST_EGRESS_PROXY` (`http://[user:password@]host:port`, a secret the host reads like its key) sends every engine's traffic, Chrome, Fortress and Obscura alike, through one proxy; unset, the engines reach sites directly. The engines never see the credential: Chrome refuses one in `--proxy-server` and Obscura logs its proxy URL, so the host runs a loopback relay (`app/browser_host/egress_proxy.py`) that adds `Proxy-Authorization` to each CONNECT tunnel and plain-HTTP request, and points each engine at it (Chrome's `--proxy-server` with no loopback bypass and WebRTC held to proxied UDP; Obscura's `OBSCURA_PROXY`). Before any engine launches, the host asks the proxy for a tunnel and refuses to start unless it opens one, so a down or misconfigured proxy never means direct egress. The crawl4ai Obscura (`utils/crawl_obscura.py`) stays direct.

---

## 17. Quick-Reference: "Where do I change X?"

| If you want to… | Go to |
|---|---|
| Change the user-facing chat prompt / behavior | `apps/api/app/agents/core/graph_builder/build_graph.py` (comms) + `apps/api/app/agents/core/nodes/*` |
| Make a new endpoint reachable without a subscription | `apps/api/app/api/v1/middleware/entitlement_allowlist.py` (add the prefix **with its reason**) |
| Change the executor's tool set | `apps/api/app/agents/core/graph_builder/build_graph.py` (executor) + `apps/api/app/agents/tools/executor_tool.py` |
| Add a new integration | `apps/api/app/config/oauth_config.py` (register `SubAgentConfig`) + `apps/api/app/agents/tools/integrations/<provider>_tool.py` + `apps/api/app/agents/core/subagents/provider_subagents.py` |
| Add a new tool the executor can use | `apps/api/app/agents/tools/<your_tool>.py` + register in `apps/api/app/agents/tools/core/registry.py` |
| Change how integration tools run (the execute proxy / code mode) | `apps/api/app/agents/tools/execute/` + `apps/api/app/services/sandbox/execute_client.py` + `apps/api/app/api/v1/endpoints/sandbox_execute.py` |
| Add a built-in skill | `apps/api/app/agents/skills/builtin/<skill_name>/SKILL.md` |
| Change how a user's standing instructions reach the prompt | `apps/api/app/services/user_instructions_service.py` + `apps/api/app/agents/prompts/user_instructions_prompts.py` + `apps/api/app/agents/context/sections.py` |
| Change bot command behavior | `libs/shared/ts/src/bots/commands/<command>.ts` |
| Change voice STT/TTS/VAD | `apps/voice-agent/src/agent.py` + `apps/voice-agent/src/config.py` |
| Change memory projection | `apps/api/app/memory/projection.py` + `apps/api/app/services/memory_fs.py` |
| Change workflow triggers | `apps/api/app/services/workflow/trigger_service.py` + `apps/api/app/models/trigger_config.py` |
| Change tracked-todo notes (canvas.md / activity.md) | `apps/api/app/services/gaia_task_files.py` + `apps/api/app/services/todo_canvas_storage.py` |
| Change sandbox behavior | `apps/api/app/services/sandbox/{pool,lifecycle,shard_router}.py` |
| Change notification routing | `apps/api/app/services/notification/orchestrator.py` + `apps/api/app/services/outbound_delivery.py` |
