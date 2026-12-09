---
name: debt-review
description: >
  GAIA's one code-health review of a PR, a gh stack or an area: tech debt, code quality,
  hygiene, design patterns, architecture, code smells, and what will bite us later. Thirteen
  lenses (structure, duplication, design, rot, types, lifecycle, data realism, LLM
  visibility, security, scale and cost, ops and config, analytics, tests), each searching
  the whole repo rather than only the diff; every finding verified, ranked, and sorted into
  fix today, clean as you go, or the founder's call, with file:line and the clean fix. Run
  it when a PR is code-ready, when a stack reaches about 3 PRs, and before any handoff. Use
  for "debt review", "deep review", "code quality audit", "tech debt audit", "review this
  stack", "what will bite us", "is this ready to hand over", or when CLAUDE.md asks for it.
---

# Debt review

A diff review catches the bug in the lines it shows you. It does not catch a second
copy of a pipeline that already exists, a constant mirrored by hand in four runtimes, a
query with no index, or a test that only proves its fixture. One review of the briefing
stack found about 150 of those. They came from the same few habits, and thirteen lenses
cover them.

The reviewer did not write the code and changes nothing. The orchestrator (you) verifies
each finding before it reaches the list, and the list ends in a decision for every item:
fixed now, fixed as the area is next touched, or named to the founder.

## Modes

- **One reviewer (the default).** One read-only agent on the strongest model works through
  every lens in order, one lens per pass, and writes the lens's findings before starting
  the next. The founder does not want a swarm of reviewers: one deep agent, briefed well,
  is the default for any PR or stack.
- **Fan-out.** One reviewer per lens, in parallel. Only when the founder asks for it, or
  the target is a whole subsystem (thousands of lines) that one context cannot hold.

Either way, never the agent that wrote the code, and the reviewer never edits.

## When to run

- **Code-ready.** The PR does what it says, tests pass locally, and you are about to call
  it done.
- **The stack reaches about 3 PRs.** Debt compounds up a stack: PR 3 builds on PR 1's
  shape. Review before PR 4 builds on it too.
- **Before any handoff**: to the founder, to the merge queue, to another agent, or at
  the end of a session.

Run it again after a fix round that changed the design, not after every push.

## 1. Fix the scope

```bash
gh stack view --json                                  # a stack: bottom to top, with each PR's base
git diff --stat <base>...<head>                       # one PR: base is its stack parent, else master
git diff --name-only <bottom-base>...<top-head>       # a whole stack, as one change
```

Write down: the target (PR numbers or branch), the base ref, the changed files, and the
design note in `.agents/plans/` if there is one. Every reviewer gets the same four facts.

## 2. Spawn the reviewer

Spawn one subagent (see Modes) with read-only tools (the `Explore` type, or any type with
no edit tools), on the strongest model available. It may run read-only probes (`rg`,
`git log -S`, `wc -l`, `git show <base>:<path>`), never tests, builds, type-checks or
anything that writes. On a PR of under about 200 changed lines it may skip a lens the
change cannot reach (no prompt text means no LLM-visibility lens), naming each skipped
lens and why.

### Brief template

```text
You are the reviewer in a debt review of <TARGET> (base <BASE>), working through the
lenses <LENSES> one at a time. You did not write this code. Read only: change nothing,
run no tests, builds or type-checks.

Scope: these changed files: <FILES>. Design note: <PLAN PATH or "none">.
Read first: CLAUDE.md, .claude/rules/general.md, and the CLAUDE.md of each app the diff
touches (apps/api, apps/web, apps/bots, ...). They are the bar.

Read .agents/skills/debt-review/SKILL.md in full: the lens charters, the smell catalog
and the triage buckets are your bar. Start with lens 0 (structure): its findings are the
ones a diff review never surfaces.

Search the WHOLE repo, not only the diff: rg, the code-review-graph MCP tools, and
codegraph_explore when .codegraph/ exists. A finding about something that "should
exist" must name the existing thing, at its file:line.

Report only findings you confirmed by reading the code at the cited line. For each:
- id: <LENS-PREFIX>-<n>
- severity: P0 | P1 | P2 (definitions below)
- bucket: today | as-you-go | founder (definitions in the skill)
- where: file:line (every site, if it is a duplication or drift)
- evidence: the line(s) quoted, plus what it duplicates or contradicts, at file:line
- why it is debt: one sentence on what breaks, or what gets harder, and when
- clean fix: the root fix (the canonical owner, the one type, the index), never a patch
- test: for a bug, the test that fails before the fix, and its tier (unit, integration, e2e)

Severity: P0 = a user hits it, or data, money, security or privacy is at risk. P1 = debt
that compounds: a second implementation, a second source of truth, a missing index on a
hot path, a test that cannot fail. P2 = local debt: a magic value, a weak assertion, a
misleading name. No style nits and no theoretical races (CLAUDE.md, "Reporting Issues").
If you find nothing real, say so. Do not pad. Return at most 40 findings, worst first,
grouped by lens, then a five-line summary: the three findings that most change the code's
shape, and what you checked and found clean.
```

### Lens charters

**0. Structure and code judo (STRUCT).** Hold the code to the bar of "inevitable in
hindsight". For each module the change adds or grows, ask whether a reframing deletes
whole branches, helpers, modes or layers rather than rearranging them, and name that move
concretely: which functions go, which file shrinks, what the one entry point becomes.
Flag: a caller choreographing an object step by step (calling five of its methods in an
order only the caller knows) where one call on the object belongs; the same input parsed
or validated again in every method instead of once at the edge; the same exit block
(log, build the error, return) copied into every branch; a function given two fields of
an object at every call site instead of the object; a file past 300 lines doing more than
one job (general.md), and any file crossing 1000; orchestration that is sequential for no
reason, or a multi-step update that can be left half-applied. Prefer deleting complexity
to centralising it.

**1. Duplication and one canonical way (DUP).** For each new function, type, constant,
hook, service, query, prompt fragment and test fixture, search the repo for the thing that
already does it and name it. Look for: two copies of one pipeline that already drift (a
daily and a weekly runner, where only one has the timeout); a constant or rule hand-synced
across Python, web, the Worker and the CLI; a second date or day-window helper; a parallel
model that re-declares fields an existing model owns; a new helper next to an existing
one with a different name. The fix extends or reuses the existing one, or merges the two.

**2. Design and boundaries (DES).** Who owns each concept and each rule, and is there
exactly one owner? Look for: god modules (a 500-line file with five jobs); a feature
reaching into another feature's internals instead of its `index.ts` or public service;
a client re-deriving a decision the server already made (the web re-computing which items
the API left out); special-casing (`if kind == "weekly"` scattered through shared code
instead of a spec object); pass-through wrappers (general.md, "No Pass-Through Wrappers").

**3. Rot patterns (ROT).** Look for: a boolean flag or string mode steering behaviour
through many call sites; magic values; silent fallbacks (`or ""`, `.get(k, default)`
hiding a missing key, a client that returns `""` where its twin throws); catch and
continue; `except` that logs and returns `None`; shims, compatibility aliases or "legacy"
paths with no removal step; commented-out code; TODOs that return fake success.

**4. Types and vocabulary (TYP).** Closed sets are enums or `Literal`s, never bare
`str`. One name and one type per concept across the API, web, bots, CLI and docs (one
word that means five things, like "dormancy" across five modules, is a finding). No
hand-written TypeScript mirroring a Pydantic model (types come from
`@gaia/shared/api/generated`); no `Any`, no `dict[str, Any]` crossing a boundary; no new
entries in `scripts/ci/baselines/api-shape-twins.txt`.

**5. State and lifecycle (LIFE).** Build the lifecycle table for each stateful thing the
change adds: create, change, delete, fail, retry, pause, resume. Then check the edges the
table exposes: timezone and DST changes; a plan upgrade or downgrade mid-cycle; account
deletion and chat deletion (does the new data go too?); a worker killed mid-step (is the
retry idempotent, or does it double-send or drop?); a disabled integration.

**6. Data realism (DATA).** Walk each input through: empty, exactly one, huge (10k items,
a 2 MB email), stale (weeks old), malformed (a missing field, a legacy row with the old
shape), and source down (the integration times out). Does each produce a correct, honest
result, or a crash, a blank screen, or confident output built on nothing?

**7. LLM-facing visibility (LLM).** For each prompt or tool the change touches: which
facts must the model guess because nobody gave them to it (the current time, the user's
timezone, what was already sent, why an item was left out)? Does untrusted text (email
bodies, web pages, calendar descriptions, user names) reach a prompt without being
delimited and marked as data? Does code parse model prose where a structured output
belongs?

**8. Security and privacy (SEC).** Authorization on every new route and every query
(scoped by `user_id`; one user's ids cannot read another's); entitlements on new routes
(apps/api/CLAUDE.md, "Entitlements"); secrets out of logs; PII out of logs and analytics;
SSRF on any user-supplied URL; signed and expiring share links; prompt injection reaching
a tool with side effects.

**9. Performance and cost at about 10k users (PERF).** For every new query, name the index
that serves it (user_id first, then the filter, then the sort), or the finding is a missing
index. Look for: unbounded reads (no limit, full documents where ids would do); N+1 (a
query per user, per item); fan-out (one cron tick touching every user at once); LLM calls,
browser renders or storage growth per user per day, priced; work that is not idempotent
under retry.

**10. Ops and config (OPS).** Deploy order: can the new code read old data, and can the
old code survive new data during the rollout? Migrations and backfills, and who runs them.
Config parity: every new setting exists in the API config, `.env.example`, the self-host
compose and the CLI's config schema, with the same default. Docs that the change made
false. Failures that nobody sees: a job that can fail with no log, metric or alert; an
index build failure that is only logged.

**11. Analytics (ANA).** Every user-facing feature ships an event in the catalog
(`libs/shared/py/analytics/catalog/`), emitted server-side after success, once, with
no PII in properties, and with an `Expect` in its journey in
`apps/api/scripts/analytics_ops/e2e.py` (CLAUDE.md, "Product Analytics"). Flag a client
event for something the server sees, and a missing failure event.

**12. Tests (TEST).** Each test must be able to fail: name the line of product code
whose deletion turns it red, or it is a finding. Look for: mocking the subject; a fake
LLM that regex-parses prompt prose; assertions on prompt wording; fixtures that disagree
with production ("airmail" in the fixture, "postal" in the code); one subject tested in
two or three files with copied mock blocks; hand-rolled fixtures where
`tests/factories.py` or `tests/helpers.py` already has one; a bug fix with no test that
was seen red.

## Smell catalog: what has already bitten this repo

Each of these was found in a real GAIA review. A reviewer that sees the pattern names it
by this catalog's heading.

- **A wire defined by key strings.** A message crossing processes (sandbox to API, host to
  API, worker to API, Python to TypeScript) whose keys (`"kind"`, `"summary"`,
  `"permitted"`) are written out separately on each side. The shape belongs to one owner:
  a Pydantic model behind OpenAPI, or, where one side may use only the standard library,
  `TypedDict`s in a shared stdlib module that every side imports and validates against.
- **Twins of one concept.** Two or three models of the same thing (`Refusal`,
  `RefusalInfo`, `RefusalNote`) hand-mapped field by field. One owns the fields; the others
  derive (subclass, a projection method) or go.
- **Parse at every step.** Each method of a class re-validates the same raw input, each
  with its own `try` and a different exception tuple. Parse once at the boundary; pass the
  typed value in.
- **Orchestration leaking out of the owner.** The caller knows the owner's protocol (check,
  then prepare, then send, then check the reply). The owner exposes one operation, given
  the dependency it needs (a send function) as a parameter.
- **Feature logic in a shared layer.** A generic module (HIL, the agent middleware, the
  wide-event layer) reading one feature's record and making that feature's decisions. The
  feature exports one function; the shared layer calls it.
- **Split arguments.** Every call passes `x.session_id, ..., x.host_url`. Take the object.
- **Copied endpoint preamble.** Each route repeats the same auth check and lookup: a
  FastAPI dependency.
- **Stringly errors next to enums.** One response says `"session_not_found"` while its
  neighbours use an enum. One vocabulary per surface.
- **The same code string in two places.** A generated snippet, prompt fragment or command
  line built twice. One constant or one builder.
- **Pass-through wrappers** (general.md): a function whose body only renames another call.
- **Parsing someone else's message text** (`ast.literal_eval(str(error))`) to recover
  structure. Sometimes forced by a dependency; then it is pinned to that dependency's
  version and tested against its real output, and the finding says so.
- **A wire half-typed.** The sandbox side builds TypedDicts while the API keeps a Pydantic
  twin of each, or the API validates a TypedDict and then reads it through untyped locals.
  One declaration: the TypedDicts, validated with a `TypeAdapter` (a discriminated union
  for messages told apart by a `type` field) and read through names annotated with them.
  A shape an outside library owns (browser-use's REPL result) stays a Pydantic model with
  defaults: its keys are not ours to promise.
- **A gate that misreads a correct shape.** A lint flags code that is already typed (a key
  read through an alias of a TypedDict union) and the author contorts the code or reaches
  for the baseline. Fix the tool in its own PR off master, with a test, and carry that
  commit in the branch until it lands (CLAUDE.md, "Fix the tool, not just the task").
- **Shared test harness importing what only this branch has.** `tests/factories.py` or a
  conftest importing a new module breaks base collection for every regression test under
  it. New domains get their own factory module.
- **A regression mark on a bug the branch itself introduced.** Nothing on base can go red;
  the mark only breaks the regression-proof lane.
- **Constants hand-synced across runtimes**, **a second pipeline that drifts**, **a query
  with no index**, **a test that only proves its fixture**: see the lenses above; each was
  a finding in the briefing review.

## Triage buckets

Every finding gets exactly one bucket, and the report groups by it.

- **today**: consolidate or refactor in this PR or stack. Anything P0; any second source of
  truth, second implementation, or wire without an owner; any structural move whose cost
  only grows as more code is built on the current shape; anything in a file this change
  already rewrites.
- **as-you-go**: local debt in code this change does not otherwise touch, cheap and
  self-contained (a magic value, a misleading name, a wrapper). It is fixed by the next
  change that touches the file; the report names the file so that change finds it. It is
  never written down as "later" in a commit or a TODO.
- **founder**: a product or behaviour change, a cross-team contract, a cost or risk trade,
  or a cleanup too large to fold in. Named to the founder, with a recommendation.

## 3. Verify, merge, rank

1. **Verify every finding yourself.** Open the cited file:line. A finding whose evidence
   is not there, or whose "existing helper" does not exist, is dropped. Reviewers
   sometimes return a confident finding that is wrong. This step is where you catch it.
2. **Merge duplicates across lenses.** The same root cause often appears as DUP, TYP and
   OPS (a constant hand-synced in four places). Keep one finding, list every site, and
   tag every lens that found it.
3. **Rank.** Group by bucket (today, as-you-go, founder); within each, P0 first, then
   P1, then P2, then by how many places each finding touches.
4. **Write the list** to `.agents/plans/<target>-debt-review.md` (gitignored). Each
   finding has its id, severity, sites, the clean fix and the test. Report the counts per
   severity and the P0s to the caller.

## 4. What happens to the findings

- **Fix every "today" finding at the root, in this PR or stack.** No finding is deferred
  silently: it is fixed, left for the next change in a named file (as-you-go), or raised
  to the founder as a decision, by name (CLAUDE.md, "Never defer cleanup to a separate PR").
- **Prove each refactor kept behaviour**: the touched tests, mutation on the changed
  modules (`mise mutation:one`), and the real surface where the code has one.
- **Every bug gets a test that fails before the fix**, seen red, at the tier that
  catches it (CLAUDE.md, "The bug loop").
- **A ratchet baseline never grows to make a finding pass.** `baseline-growth` fails the
  PR, and only the founder's explicit approval permits the approval line
  (`scripts/ci/CLAUDE.md`, "baselines/").
- After the fixes, run the lenses the fixes touched again, not the whole review.
