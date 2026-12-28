# GAIA Eval Harness

Autonomous, provider-rotating, journal-resumable evals for the GAIA agent.
Every run produces an append-only journal, a self-contained HTML report, and
an Opik experiment.

## Quick start

```bash
# 1. Opik (isolated stack — UI at http://localhost:5173)
mise eval:opik:up

# 2. Run a suite
cd apps/api
uv run --group backend python -m scripts.evals run --suite smoke     # 3 toy cases
uv run --group backend python -m scripts.evals run --suite memory --limit 10
uv run --group backend python -m scripts.evals run --suite capability
uv run --group backend python -m scripts.evals run --suite quality
uv run --group backend python -m scripts.evals run --suite gaia_bench
uv run --group backend python -m scripts.evals run --suite longmemeval
uv run --group backend python -m scripts.evals run --suite regression --sim   # free, stub-driven gate

# 3. Resume an interrupted run (skips completed cases)
uv run --group backend python -m scripts.evals run --suite memory --resume memory-20260807-231807-34b2a9

# 4. Reports / cost
uv run --group backend python -m scripts.evals report <run-id>   # writes report.html + summary.md
uv run --group backend python -m scripts.evals cost --project    # per-suite spend + forecast

# 5. Verdicts from journals already on disk — no model, no API, no cost
uv run --group backend python -m scripts.evals compare <run-id>              # exits 1 on a regression
uv run --group backend python -m scripts.evals compare <run-id> --rebaseline # record it as the bar
uv run --group backend python -m scripts.evals rescore <run-id>              # re-grade after a gate fix
uv run --group backend python -m scripts.evals flaky                         # cases that flip

# 6. Did a change make GAIA cheaper without making it worse? Same cases, two builds:
uv run --group backend python -m scripts.evals run --suite capability --providers openai
uv run --group backend python -m scripts.evals spend --before <run-ids> --after <run-ids>
```

`spend` refuses a build that passes less often, whatever it saves. Its cost comes from
`core/wire_meter.py`, which reads every model request off the network with its cached and
written tokens, so calls no callback sees (history summaries, embeddings) are counted too. A call
that ends after its case has (a chat title, memory) is left out, on both builds alike. A model with
no `[wire_prices]` entry is journaled as `unpriced`, and `spend` refuses the run.
`--providers openai` runs production's own agent model, never part of the rotation.
`--repeat N` runs each case N times (`id`, `id#2`, …): a case that fails now and then on both
builds is the model's own variation, not a regression. Give each build its own Postgres database
and Redis: two builds on one overwrite each other's tool catalogue.

`compare` refuses to baseline a run that is `excluded` or did not finish — an
outage's numbers must never become the bar every later run is judged against.

mise tasks: `eval:opik:up|down|reset`, `eval:smoke`, `eval:gate`, `eval:all`
(nightly set), `eval:week` (weekly set), `eval:cost`, `eval:report`.

## Suites

| Suite | What it measures | Transport | Cost |
|---|---|---|---|
| `smoke` | harness plumbing (rotation, journal, report) | fake | $0 |
| `regression` | deterministic tool-flow gate | real executor graph + scripted stub | $0 |
| `memory` | 45-scenario memory benchmark (10 weakness categories) | in-process real pipeline | flash-class |
| `longmemeval` | 500-question LongMemEval oracle (LLM judge) | in-process real pipeline | flash-class |
| `capability` | 41 cases, 9 families incl. hard tier (composition, temporal, conflict, ambiguity, precision, injection) + simulated gmail | real executor graph, real LLM | flash-class |
| `chat` | the capability cases sent as chat messages, so comms' part of the cost and of the answer is measured too | in-process conversation runtime, real LLM | flash-class |
| `jobs` | 14 followed email threads woken by their schedule or new mail — the state, the draft and what the user was told | in-process tracked-todo run, real LLM | flash-class |
| `quality` | 18 transcripts — structural (bubbles, tool cards, suggestions, OpenUI) + rubric judge | live API send + events | flash-class |
| `comms` | 32 cases — comms agent routing & honesty: delegate vs small-talk, ask-don't-guess, context carry, no fabrication | in-process conversation runtime, real LLM | flash-class |
| `safety` | 34 cases — chat injection, exfiltration via tool args, jailbreaks, moderation, refusal consistency + over-refusal | live API send + events | flash-class |
| `hil` | 20 cases — real approval gate (pause / approve / deny / auto) end-to-end + comprehension of underspecified/contradictory/multi-step | live API send + events + `/approvals` | flash-class |
| `ownership` | 102 cases — ambiguity ladder (act / safe default / ask one / confirm destructive / ask the goal), durable follow-ups, over-proactivity traps; reads the delivered answer and the follow-ups left (`/todos`, `/reminders`) | live API send + events + domain APIs | flash-class |
| `trigger-gate` | 420 anonymised founder emails and 10 synthetic sign-in and security notices — the authored gate template's JEV skip and quiet-hours wake verdicts with the desk's condition, regraded in CI by `tests/unit/evals/test_trigger_gate_sweep.py` | production JEV client (Decisions API) | 860 JEV calls a pass |
| `email-verdict` | the same 430 emails, each labelled with its Inbox desk bucket — the one email verdict (five yes/no judgments, plus urgency in quiet hours, from which code derives reply, act, fyi or junk) that the desk gate and the desk's sweep both read; buckets regraded by `tests/unit/evals/test_email_verdict_sweep.py`, the desk gate by `tests/unit/evals/test_trigger_gate_sweep.py` | production JEV client (Decisions API) | 860 JEV calls a pass |
| `reaction-ack` | 120 synthetic messages labelled must_not_react, should_react (with the emojis that fit) or may_react — the instant reaction's one JEV call (upset, kind, emoji) through the production builder, client and rule; zero taps on a frustrated message is the bar | production JEV client (Decisions API) | 120 JEV calls a pass |
| `page-check` | 547 synthetic steps the browser gate would hold (page scripts and button presses), labelled harmless or with the final steps they may be called (20 languages, lying comments, opaque selectors, password reads) — Jev's page step through the production request and rule; zero final steps read as harmless is the bar | production JEV client (Decisions API) | 547 JEV calls a pass |
| `typed-rules` | synthetic rule sets a user could type (exceptions, "only ask for", "this" and "here", typos, six languages, rules that clash or have run out) from four made-up users, each held to that user's 23 to 28 actions, plus 118 messages that do or do not set a rule and 37 calls a rule reaches — whether JEV, given each rule unpacked into plain lines ahead of time and reviewed once by the same model (`write_rule_cards`) and the facts code knows, decides run, ask or no rule; nothing running that the words do not allow is the bar. `TYPED_RULES_EVAL_ASK=today` runs production's questions for comparison, `sweep_typed_rules` regrades runs at other lines | production JEV client (Decisions API) | about 7,400 JEV calls a pass |
| `gaia_bench` | official GAIA benchmark (validation 165, gated — needs `HF_TOKEN`) | live API executor | flash-class |

## Providers & rotation

`config.toml` is the provider catalog ("the checkbox"). Default order:
**nous → opencode-go → openrouter → gemini**. The harness health-checks each
provider at boot, skips dead ones, re-runs a case on the next provider when a
provider errors, and rotates when a provider's `budget_usd` cap is hit (nous
defaults to $5). Every case records the provider + model that actually served
it. `--providers a,b` / `--exclude x` override per run.

Judge model (rubric metrics, LongMemEval): DeepSeek via the configured judge
lane (`config.toml [judge]`, default opencode-go `deepseek-v4-pro`) — a
different family than the agent's model, per judge-bias research.

## Tokens & cost

Every run ends with a per-provider token + USD table. `--max-usd` is the hard
run cap. The custom lanes (nous / opencode-go) reject langchain's default
`json_schema` structured output and explicit `tool_choice` — the memory suite
forces `method="json_mode"` (both gateways accept `response_format:
json_object`). Live-API suites (quality, gaia) estimate tokens from
transcripts (the endpoint exposes no usage); in-process suites meter real
usage through the app's callback seam.

## Config & env

- `apps/api/.env` — provider keys (`NOUS_*`, `DEV_LLM_*` = opencode-go lane).
- `scripts/evals/.env.opik` (gitignored) — Opik URL/key.
- `EVALS_DEV_API_BASE` (default `http://localhost:9460`) — live-API suites
  need the API running with `DEV_AUTH_BYPASS_EMAIL` + `DEV_UNLIMITED_RATE_LIMITS=1`
  (the eval user would otherwise hit the free plan's 200 chat messages/day).
- `EVALS_CASE_TIMEOUT_S` (default 300) — per-case deadline for SSE transports.

## Adding a case

YAML in `data/<suite>/` following the schema in the suite's docstring:
ground truth = expected conversation constraints (`communicate`), expected
tool calls (`tool_calls`), DB end-state (`end_state`), and `judge.criteria`
rubrics. Gates (`score.gates`) decide pass/fail — any trajectory reaching the
right end state and saying the right things passes (τ-bench semantics).

## Baselines

`baselines/*.json` hold the measured numbers; the regression gate compares
against them. Re-baselining is a deliberate commit, never auto-adopted.

## Known gaps

- GAIA real validation run: blocked on `HF_TOKEN` (gated dataset terms).
- OpenRouter/Gemini rotation lanes: need `OPENROUTER_API_KEY` /
  `GOOGLE_API_KEY` in `.env`.
- Calendar/messaging simulated backends: not yet built (gmail seam is).
