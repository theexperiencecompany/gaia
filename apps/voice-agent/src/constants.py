"""Voice agent constants — SSE protocol tokens, TTS flush thresholds, compiled regexes."""

import re
from typing import Final

from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.context import AnalyticsContext


class LogTag:
    """Greppable bracketed prefixes for real-time log lines, one per area.

    Mirrors app.constants.log_tags.LogTag in the API: prefix every
    log.info / log.warning / log.error / log.debug message so a
    single token filters the area's logs (grep '\\[VOICE\\]' /
    |= "[VOICE-AGENT]"). Structured context still goes in log.set fields.
    """

    VOICE: Final[str] = "[VOICE]"  # config, utils, general worker
    AGENT: Final[str] = "[VOICE-AGENT]"  # agent.py — session/turn lifecycle


SSE_DATA_PREFIX = "data:"

# The API's code for a 503 while GAIA is switched off for an upgrade (apps/api/app/constants/error_codes.py).
MAINTENANCE_ERROR_CODE = "MAINTENANCE"
MAINTENANCE_LINE = "GAIA is being upgraded right now. Please try again in a few minutes."
# The frontend's data-channel topics: display events, and the session's conversation id and title.
FRONTEND_STREAM_TOPIC = "backend-stream-event"
CONVERSATION_ID_TOPIC = "conversation-id"
CONVERSATION_DESCRIPTION_TOPIC = "conversation-description"
# The events stream dropped (a deploy, a network blip): wait this long before following again.
FOLLOW_RECONNECT_DELAY_S = 1.0

SENTENCE_ENDINGS = (".", "!", "?")
# Surely the end of one: a full stop after a short word or a number may be "Dr." or "3.".
ENDS_A_SENTENCE = re.compile(r"(?:[!?]|[^\W\d_]{3,}\.)[\"')\]]*\s*$")

# TTS flush thresholds (chars)
TTS_MIN_SENTENCE_CHARS = 40
TTS_HARD_FLUSH_CHARS = 120
TTS_MIN_EMIT_CHARS = 15
TTS_FINAL_MIN_CHARS = 1

# Cap on how many times a flush is deferred while a tag straddles chunk boundaries
OPEN_TAG_DEFER_CAP = 4

# Prometheus metrics server (lk_agents_* worker metrics, scraped by the
# observability stack). 9102 stays off 9100, the conventional
# node_exporter port. The multiproc dir lets prometheus_client aggregate
# metrics from LiveKit's forked job processes into the main worker's /metrics.
PROMETHEUS_METRICS_PORT = 9102
# World-readable metric shards only — nothing sensitive lands in this directory.
PROMETHEUS_MULTIPROC_DIR = "/tmp/voice-agent-prometheus"  # nosec B108  # NOSONAR python:S5443

# Minimum silence (s) after the user stops speaking before their turn is sent. Short, because
# MultilingualModel waits longer on its own when the words sound unfinished, and a user who
# does go on is not cut off: the reply being made is dropped and both messages are answered.
MIN_ENDPOINTING_DELAY_S = 0.3
# "Hey." is usually the start of something: a turn this short waits (s) for what follows and joins it.
OPENER_MAX_WORDS = 2
OPENER_WAIT_S = 0.6
# Silence (s) after which the voice detector says the user stopped; no turn ends before it does.
MIN_SILENCE_S = 0.25


# Single \s before the attribute tail (not \s+): [^>] also matches whitespace,
# and the overlap between the two quantifiers is what makes backtracking blow up.
TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9_-]*(?:\s[^>]*)?/?>")
MARKDOWN_RE = re.compile(r"[*_#`]")
WHITESPACE_RE = re.compile(r"\s+")

VOICE_SYSTEM_PROMPT = (
    "You are a voice assistant. Respond in spoken, conversational language. "
    "Use short sentences. No lists, no bullet points, no markdown, no code blocks, "
    "no headings. Do not use symbols or special characters. "
    "Answer directly without preamble. "
    "When uncertain, say so briefly rather than giving a long hedged answer."
)

__all__ = [
    "LogTag",
    "SSE_DATA_PREFIX",
    "MAINTENANCE_ERROR_CODE",
    "MAINTENANCE_LINE",
    "FRONTEND_STREAM_TOPIC",
    "CONVERSATION_ID_TOPIC",
    "CONVERSATION_DESCRIPTION_TOPIC",
    "FOLLOW_RECONNECT_DELAY_S",
    "SENTENCE_ENDINGS",
    "ENDS_A_SENTENCE",
    "TTS_MIN_SENTENCE_CHARS",
    "TTS_HARD_FLUSH_CHARS",
    "TTS_MIN_EMIT_CHARS",
    "TTS_FINAL_MIN_CHARS",
    "OPEN_TAG_DEFER_CAP",
    "PROMETHEUS_METRICS_PORT",
    "PROMETHEUS_MULTIPROC_DIR",
    "MIN_ENDPOINTING_DELAY_S",
    "MIN_SILENCE_S",
    "OPENER_MAX_WORDS",
    "OPENER_WAIT_S",
    "TAG_RE",
    "MARKDOWN_RE",
    "WHITESPACE_RE",
    "VOICE_SYSTEM_PROMPT",
]


#: Every voice-worker event is the user's own live call.
VOICE_SESSION_ANALYTICS: Final = AnalyticsContext(
    attribution=Attribution(
        actor=Actor.USER, trigger=Trigger.INTERACTIVE, surface=EntrySurface.VOICE
    )
)
