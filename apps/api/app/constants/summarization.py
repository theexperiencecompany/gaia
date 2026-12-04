# A worker run (executor, provider and spawned subagents) folds its oldest turns once a
# request passes this, so no call exceeds it by more than one tool output.
WORKER_CONTEXT_BUDGET_TOKENS = 64_000
# Recent turns a worker keeps word for word after a fold.
WORKER_SUMMARIZATION_KEEP_TOKENS = 12_000
# Share of the summary model's input window the summary prompt may fill, measured
# on the XML it is actually sent as; the rest covers the estimate's error.
SUMMARY_INPUT_BUDGET_FRACTION = 0.80
# Comms' whole request, prompt slots (~34K in a real chat) included: every comms call
# reads it, so once a turn settles past this its oldest turns fold into the rolling
# summary in the background (130K → ~50K).
COMMS_SUMMARIZATION_TRIGGER_TOKENS = 64_000
# The fold runs inside a turn only past this: turns came faster than background folds landed.
COMMS_SUMMARIZATION_CEILING_TOKENS = 2 * COMMS_SUMMARIZATION_TRIGGER_TOKENS
# Recent turns comms keeps word for word after a fold; open requests stay on top of it.
COMMS_SUMMARIZATION_KEEP_TOKENS = 12_000

# Aggressive compaction sheds stale tool observations earlier so per-step
# input tokens stay low and implicit prompt caching keeps hitting on long
# multi-step runs.
COMPACTION_THRESHOLD = 0.40
# Single tool output > ~30k tokens → compact to a workspace file immediately.
# (~4 chars/token, the same estimate this middleware uses for context usage.)
# Also the most of an output a tool card keeps (conversation/tool_cards.py).
MAX_OUTPUT_CHARS = 120000
# What one stored tool card, and one log entry's cards together, keep of outputs and thinking.
MAX_CARD_TEXT_CHARS = 4 * MAX_OUTPUT_CHARS
MAX_ENTRY_TEXT_CHARS = 8 * MAX_OUTPUT_CHARS

# Floor for the context-pressure trigger: over the compaction threshold, outputs
# above this size compact even under MAX_OUTPUT_CHARS; below it, tiny outputs stay inline.
MIN_COMPACTION_SIZE = 500

# LLM-summary tier: compacted ToolMessage carries a model-written digest instead
# of only a file pointer. Input is sampled head+tail; single-attempt with a
# timeout so a slow endpoint can't stall the tool loop (else falls back below).
COMPACTION_SUMMARY_INPUT_HEAD_CHARS = 24_000  # ~6k tokens of prompt
COMPACTION_SUMMARY_INPUT_TAIL_CHARS = 8_000  # ~2k tokens of prompt
COMPACTION_SUMMARY_MAX_CHARS = 4_000  # ~1k tokens in context, vs 30k before
COMPACTION_SUMMARY_TIMEOUT_SECONDS = 30

# Fallback tier: when the workspace is unavailable, truncate in place instead
# of spilling. Head and tail are both kept — dropping either loses schema/first
# records or the totals/errors at the end. ~4 chars/token, ~1k tokens kept.
COMPACTION_FALLBACK_HEAD_CHARS = 3000
COMPACTION_FALLBACK_TAIL_CHARS = 1000
