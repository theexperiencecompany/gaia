# A worker run folds its oldest turns once its foldable history passes this; the fixed prefix
# never counts. Kept at 96K so multi-turn chats preserve 90-99% prompt cache instead of paying
# a 10x cache-write penalty mid-conversation while still bounding marathon runs.
WORKER_FOLD_TRIGGER_TOKENS = 96_000
# History a worker keeps word for word after a fold.
WORKER_FOLD_KEEP_TOKENS = 16_000
# History at which a worker starts summarizing in the background. Set close to the
# trigger so runs finishing under the trigger do not pay a wasted speculative fold.
WORKER_FOLD_PREPARE_TOKENS = 88_000
# Up to this size a worker's summary is only added to: the model writes what is new and
# the rest stays word for word. Past it the next fold rewrites it whole, shorter.
WORKER_SUMMARY_APPEND_MAX_TOKENS = 8_000
# A prepared summary its run never reached the trigger to use is dropped after this.
PREPARED_FOLD_TTL_SECONDS = 900
# Share of the summary model's input window the summary prompt may fill, measured
# on the XML it is actually sent as; the rest covers the estimate's error.
SUMMARY_INPUT_BUDGET_FRACTION = 0.80
# Comms' foldable history; the prompt slots (~34K in a real chat) and the open request
# never count. Raised from 30k so warm chats keep reading cached tokens ($0.02/1M)
# instead of paying 12.5x cache writes after folding mid-conversation.
COMMS_SUMMARIZATION_TRIGGER_TOKENS = 64_000
# The fold runs inside a turn only past this (a ~128K request): turns came faster than
# background folds landed.
COMMS_SUMMARIZATION_CEILING_TOKENS = 94_000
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
# Agent context compaction triggers earlier (~8k tokens) to avoid carrying huge tails
# without thrashing web/search pages that fit comfortably inline.
COMPACTION_MAX_OUTPUT_CHARS = 32_000
# Outputs up to COMPACTION_LLM_DIGEST_MIN_CHARS return a deterministic inline
# preview capped at COMPACTION_INLINE_HEAD_CHARS with zero extra LLM calls.
COMPACTION_INLINE_HEAD_CHARS = 16_000
COMPACTION_LLM_DIGEST_MIN_CHARS = 100_000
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
