"""Unit tests for app.memory.retrieval — the hybrid recall read path.

Every external boundary (pgvector, Postgres, the embedding/rerank models, Redis)
is mocked; the fusion, filtering, scoring and assembly logic under test is real.
"""

import asyncio
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from datetime import UTC, date as date_type, datetime, time, timedelta
from fnmatch import fnmatch
import json
import math
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from freezegun import freeze_time as _freeze_time
import httpx
import pytest

from app.constants.memory import (
    ANN_CANDIDATES,
    CHAT_EXCHANGES,
    CHAT_MESSAGES,
    CHAT_SAID_MAX_CHARS,
    CHATS_READ_WHOLE,
    CONFIDENT_RERANK_LOGIT,
    DEFAULT_RECALL_LIMIT,
    EPISODE_SEARCH_DAYS,
    EPISODE_SEARCH_MIN_TOKEN_LENGTH,
    FTS_CANDIDATES,
    GRAPH_EXPANSION_MAX_SIBLINGS,
    GRAPH_EXPANSION_SOURCE_RESULTS,
    HOSTED_EMBEDDING_MODEL,
    IMPORTANCE_BOOST_BASE,
    IMPORTANCE_BOOST_WEIGHT,
    MAX_WEAK_RESULTS,
    MEMORY_SEARCH_CACHE_PATTERN,
    RECENCY_BOOST_DECAY_DAYS,
    RECENCY_BOOST_WEIGHT,
    RELEVANCE_DROPOFF_RATIO,
    RERANK_CANDIDATES,
    SAID_BEFORE,
    SAID_BEFORE_MIN_SIMILARITY,
    SAID_MAX_CHARS,
    MemoryKind,
    MemoryRelationType,
)
from app.db.memory_scope import EVERYTHING, RecallScope, TimeWindow
from app.db.tables.memory import MemoryRecord
from app.db.vector import memory_chats, memory_vectors
from app.db.vector.memory_chats import ChatDay, ChatPassage, PassageSearch
from app.embeddings.engine import active_model
from app.memory import pg_store, retrieval
from app.memory.retrieval import (
    EpisodeHit,
    RecalledChat,
    _cap_weak_results,
    _drop_below_relevance,
    _elapsed_ms,
    _episode_summary_search,
    _importance_boost,
    _recall_cache_key,
    _recency_boost,
    _rerank_and_boost,
    build_entries,
    invalidate_recall_cache,
    recall,
    recall_chats,
    recall_episodes,
    said_before,
    tokenize,
)
from app.utils.log_identifiers import user_text_shape
from shared.py.wide_events import wide_task
from tests.helpers import WideEventRecorder, captured_wide_event, last_await, unchecked

#: recall is cached: each test starts with nothing in it.
pytestmark = pytest.mark.usefixtures("fake_redis")

USER = "507f1f77bcf86cd799439011"
MARCH = TimeWindow(date_type(2026, 3, 1), date_type(2026, 3, 31))


def freeze_time(*args, **kwargs):
    """Freeze time while skipping transformers, whose lazy attributes trip the module-restore walk."""
    kwargs.setdefault("ignore", ["transformers"])
    return _freeze_time(*args, **kwargs)


def make_row(content: str = "a fact", **overrides: object) -> MemoryRecord:
    """Build a detached MemoryRecord — no session, no DB; override any field via kwargs."""
    now = datetime.now(UTC)
    fields: dict[str, object] = {
        "id": uuid.uuid4(),
        "user_id": USER,
        "kind": MemoryKind.FACT.value,
        "content": content,
        "category_path": "work",
        "importance": 0.5,
        "version": 1,
        "is_latest": True,
        "is_forgotten": False,
        "forget_after": None,
        "parent_id": None,
        "relation_type": None,
        "mentioned_at": now,
        "created_at": now,
        "updated_at": now,
        "source_type": "conversation",
    }
    return MemoryRecord(**{**fields, **overrides})


# ---------------------------------------------------------------------------
# _sigmoid
# ---------------------------------------------------------------------------


class TestSigmoid:
    # Replaced min-max normalization: the pinned invariant is now the stronger
    # one — the mapping is absolute (a logit always maps to the same relevance
    # regardless of what else is in the pool) and gap-preserving.

    def test_zero_logit_is_the_midpoint(self) -> None:
        assert retrieval._sigmoid(0.0) == pytest.approx(0.5)

    def test_is_strictly_monotonic(self) -> None:
        assert (
            retrieval._sigmoid(-5.0)
            < retrieval._sigmoid(-1.0)
            < retrieval._sigmoid(0.0)
            < retrieval._sigmoid(1.0)
            < retrieval._sigmoid(5.0)
        )

    def test_stays_within_the_unit_interval(self) -> None:
        for logit in (-12.0, -3.0, 0.0, 3.0, 12.0):
            assert 0.0 < retrieval._sigmoid(logit) < 1.0

    def test_a_thin_raw_gap_stays_thin(self) -> None:
        # Min-max would stretch 2.01 vs 2.00 to 1.0 vs 0.0; the sigmoid keeps
        # near-identical logits at near-identical relevance.
        assert retrieval._sigmoid(2.01) - retrieval._sigmoid(2.00) < 0.01

    def test_is_symmetric_around_zero(self) -> None:
        assert retrieval._sigmoid(3.0) + retrieval._sigmoid(-3.0) == pytest.approx(1.0)

    def test_extreme_logits_saturate_without_overflow(self) -> None:
        assert retrieval._sigmoid(1000.0) == pytest.approx(1.0)
        assert retrieval._sigmoid(-1000.0) == pytest.approx(0.0)

    def test_each_side_of_zero_matches_the_closed_form_exactly(self) -> None:
        # The two stable branches are algebraically equal but not bit-equal
        # (e.g. at ±0.03), so exact equality pins which closed form serves
        # which side — this calibrated relevance feeds the blend verbatim.
        assert retrieval._sigmoid(0.03) == 1.0 / (1.0 + math.exp(-0.03))
        assert retrieval._sigmoid(-0.03) == math.exp(-0.03) / (1.0 + math.exp(-0.03))


# ---------------------------------------------------------------------------
# boosts
# ---------------------------------------------------------------------------


class TestRecencyBoost:
    def test_fresh_memory_gets_the_full_weight(self) -> None:
        now = datetime.now(UTC)
        assert _recency_boost(make_row(mentioned_at=now), now) == pytest.approx(
            1.0 + RECENCY_BOOST_WEIGHT
        )

    def test_boost_decays_with_age(self) -> None:
        now = datetime.now(UTC)
        one_half_life = make_row(mentioned_at=now - timedelta(days=RECENCY_BOOST_DECAY_DAYS))
        assert _recency_boost(one_half_life, now) == pytest.approx(
            1.0 + RECENCY_BOOST_WEIGHT * math.exp(-1.0)
        )

    def test_older_memory_scores_strictly_below_a_newer_one(self) -> None:
        now = datetime.now(UTC)
        old = _recency_boost(make_row(mentioned_at=now - timedelta(days=365)), now)
        new = _recency_boost(make_row(mentioned_at=now - timedelta(days=1)), now)
        assert old < new

    def test_future_mention_is_clamped_not_amplified(self) -> None:
        now = datetime.now(UTC)
        future = make_row(mentioned_at=now + timedelta(days=10))
        # Without the max(..., 0.0) clamp a future timestamp would inflate the
        # exponential above 1 and let a mis-dated memory outrank everything.
        assert _recency_boost(future, now) == pytest.approx(1.0 + RECENCY_BOOST_WEIGHT)

    def test_falls_back_to_created_at_when_never_mentioned(self) -> None:
        now = datetime.now(UTC)
        row = make_row(created_at=now - timedelta(days=365))
        unchecked(row).mentioned_at = None  # column is NOT NULL; the ``or`` is the guard
        assert _recency_boost(row, now) == pytest.approx(
            1.0 + RECENCY_BOOST_WEIGHT * math.exp(-365.0 / RECENCY_BOOST_DECAY_DAYS)
        )


class TestImportanceBoost:
    def test_zero_importance_is_the_base(self) -> None:
        assert _importance_boost(make_row(importance=0.0)) == pytest.approx(IMPORTANCE_BOOST_BASE)

    def test_max_importance_adds_the_full_weight(self) -> None:
        assert _importance_boost(make_row(importance=1.0)) == pytest.approx(
            IMPORTANCE_BOOST_BASE + IMPORTANCE_BOOST_WEIGHT
        )

    def test_is_monotonic_in_importance(self) -> None:
        assert _importance_boost(make_row(importance=0.2)) < _importance_boost(
            make_row(importance=0.9)
        )


# ---------------------------------------------------------------------------
# tokenize / _elapsed_ms
# ---------------------------------------------------------------------------


class TestTokenize:
    def test_a_symbol_is_not_part_of_a_word(self) -> None:
        # The currency sign and the emoji are in no letter, mark or number category.
        assert tokenize("cost€sixty🙂today") == ["cost", "sixty", "today"]

    def test_drops_tokens_below_the_minimum_length(self) -> None:
        assert EPISODE_SEARCH_MIN_TOKEN_LENGTH == 3
        assert tokenize("I am at the gym") == ["the", "gym"]

    def test_lowercases_and_strips_punctuation(self) -> None:
        assert tokenize("Nadia's BIRTHDAY, March!") == ["nadia's", "birthday", "march"]

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("query", "words"),
        [
            ("Où est l'hôtel à München?", ["est", "l'hôtel", "münchen"]),
            ("मेरी बहन का जन्मदिन", ["मेरी", "बहन", "जन्मदिन"]),
            ("What\u2019s Nadia\u2019s size", ["what's", "nadia's", "size"]),
        ],
    )
    def test_words_in_any_script_are_kept_whole(self, query: str, words: list[str]) -> None:
        """Only a-z and 0-9 counted, so a Hindi message matched no memory by word."""
        assert tokenize(query) == words

    def test_symbols_and_underscores_end_a_word(self) -> None:
        assert tokenize("room #204_b!") == ["room", "204"]

    def test_query_of_only_short_words_yields_no_tokens(self) -> None:
        assert tokenize("hi ok up") == []

    def test_empty_query_yields_no_tokens(self) -> None:
        assert tokenize("") == []

    def test_digits_are_kept_as_tokens(self) -> None:
        assert tokenize("ticket 4821") == ["ticket", "4821"]


def test_elapsed_ms_is_non_negative_integer() -> None:
    import time

    value = _elapsed_ms(time.perf_counter())
    assert isinstance(value, int)
    assert value >= 0


# ---------------------------------------------------------------------------
# _drop_below_relevance
# ---------------------------------------------------------------------------


def _cand(
    base: float,
    content: str = "c",
    *,
    relevance: float | None = None,
    score: float | None = None,
    confident: bool = False,
) -> retrieval._ScoredCandidate:
    return retrieval._ScoredCandidate(
        row=make_row(content),
        base=base,
        relevance=base if relevance is None else relevance,
        score=base if score is None else score,
        confident=confident,
    )


class TestDropBelowRelevance:
    # Survival reads calibrated ``relevance``, never blended ``base`` or boosted
    # ``score``. Confident candidates are exempt as the escape hatch for shapes
    # the cross-encoder misjudges.

    def test_empty_input_returns_empty(self) -> None:
        assert _drop_below_relevance([]) == []

    def test_drops_the_tail_below_the_dropoff_floor(self) -> None:
        top = 1.0
        keep = top * RELEVANCE_DROPOFF_RATIO  # exactly at the floor -> kept
        drop = top * RELEVANCE_DROPOFF_RATIO - 0.01
        scored = [_cand(top, "top"), _cand(keep, "keep"), _cand(drop, "drop")]
        kept = _drop_below_relevance(scored)
        assert [item.row.content for item in kept] == ["top", "keep"]

    def test_always_keeps_the_top_result(self) -> None:
        scored = [_cand(0.001, "only")]
        assert len(_drop_below_relevance(scored)) == 1

    def test_non_positive_top_relevance_disables_the_filter(self) -> None:
        scored = [_cand(0.0, "a"), _cand(0.0, "b")]
        assert len(_drop_below_relevance(scored)) == 2

    def test_exactly_zero_top_relevance_disables_the_filter_for_negatives(self) -> None:
        # Boundary: top == 0.0 must disable the filter (not just top < 0) —
        # a floor of exactly 0.0 would silently drop a negative-relevance
        # candidate instead of switching off.
        scored = [_cand(0.0, "zero"), _cand(-0.5, "negative")]
        assert len(_drop_below_relevance(scored)) == 2

    @pytest.mark.regression
    def test_a_high_blended_base_cannot_save_below_floor_relevance(self) -> None:
        """Measured: the sibling kept 72% blended base but only 9% relevance — survives on base, dies on relevance."""
        scored = [
            _cand(0.473, "birthday", relevance=0.122, confident=True),
            _cand(0.341, "sibling", relevance=0.011, confident=False),
        ]
        assert [item.row.content for item in _drop_below_relevance(scored)] == ["birthday"]

    def test_a_boosted_score_cannot_save_below_floor_relevance(self) -> None:
        scored = [_cand(1.0, "top"), _cand(0.1, "marginal", score=2.0)]
        assert [item.row.content for item in _drop_below_relevance(scored)] == ["top"]

    def test_a_confident_candidate_is_never_dropped(self) -> None:
        """The escape hatch: a keyword/cosine-anchored result the cross-encoder hates still reaches the prompt."""
        scored = [_cand(1.0, "top"), _cand(0.01, "anchored", confident=True)]
        assert [item.row.content for item in _drop_below_relevance(scored)] == [
            "top",
            "anchored",
        ]


# ---------------------------------------------------------------------------
# _cap_weak_results
# ---------------------------------------------------------------------------


class TestCapWeakResults:
    def test_confident_results_are_never_capped(self) -> None:
        scored = [
            retrieval._ScoredCandidate(
                row=make_row(f"c{i}"),
                base=1.0 - i / 100,
                relevance=1.0 - i / 100,
                score=1.0 - i / 100,
                confident=True,
            )
            for i in range(MAX_WEAK_RESULTS + 5)
        ]
        assert len(_cap_weak_results(scored)) == MAX_WEAK_RESULTS + 5

    def test_weak_results_are_capped_at_the_limit(self) -> None:
        scored = [
            retrieval._ScoredCandidate(
                row=make_row(f"w{i}"),
                base=1.0 - i / 100,
                relevance=1.0 - i / 100,
                score=1.0 - i / 100,
                confident=False,
            )
            for i in range(MAX_WEAK_RESULTS + 5)
        ]
        assert len(_cap_weak_results(scored)) == MAX_WEAK_RESULTS

    def test_a_confident_result_after_the_weak_cap_is_still_kept(self) -> None:
        """Hitting the weak cap must skip further weak results, not stop the scan — a confident result behind it still belongs."""
        scored = [
            _cand(1.0 - i / 100, f"w{i}", confident=False) for i in range(MAX_WEAK_RESULTS + 1)
        ] + [_cand(0.5, "anchored-last", confident=True)]

        kept = _cap_weak_results(scored)

        assert [row.content for row, _ in kept][-1] == "anchored-last"
        assert len(kept) == MAX_WEAK_RESULTS + 1

    def test_weak_cap_does_not_consume_the_confident_budget(self) -> None:
        scored = [
            retrieval._ScoredCandidate(
                row=make_row("w1"), base=0.9, relevance=0.9, score=0.9, confident=False
            ),
            retrieval._ScoredCandidate(
                row=make_row("s1"), base=0.8, relevance=0.8, score=0.8, confident=True
            ),
            retrieval._ScoredCandidate(
                row=make_row("w2"), base=0.7, relevance=0.7, score=0.7, confident=False
            ),
            retrieval._ScoredCandidate(
                row=make_row("s2"), base=0.6, relevance=0.6, score=0.6, confident=True
            ),
        ]
        kept = _cap_weak_results(scored)
        assert [row.content for row, _ in kept] == ["w1", "s1", "w2", "s2"]

    def test_ranking_order_and_scores_survive_the_cap(self) -> None:
        scored = [
            retrieval._ScoredCandidate(
                row=make_row("first"), base=0.9, relevance=0.9, score=0.9, confident=True
            ),
            retrieval._ScoredCandidate(
                row=make_row("second"), base=0.5, relevance=0.5, score=0.5, confident=True
            ),
        ]
        assert _cap_weak_results(scored) == [
            (scored[0].row, 0.9),
            (scored[1].row, 0.5),
        ]

    def test_empty_input_returns_empty(self) -> None:
        assert _cap_weak_results([]) == []


# ---------------------------------------------------------------------------
# _recall_cache_key
# ---------------------------------------------------------------------------


class TestRecallCacheKey:
    def test_key_matches_the_invalidation_glob(self) -> None:
        # invalidate_recall_cache deletes MEMORY_SEARCH_CACHE_PATTERN; a key
        # outside that glob would be cached forever and never invalidated.
        key = _recall_cache_key("recall", USER, "query")
        assert fnmatch(key, MEMORY_SEARCH_CACHE_PATTERN.format(user_id=USER))

    def test_positional_and_keyword_calls_agree(self) -> None:
        assert _recall_cache_key("recall", USER, "q") == _recall_cache_key(
            "recall", user_id=USER, query="q"
        )

    def test_default_limit_matches_an_explicit_default_limit(self) -> None:
        assert _recall_cache_key("recall", USER, "q") == _recall_cache_key(
            "recall", USER, "q", limit=DEFAULT_RECALL_LIMIT
        )

    @pytest.mark.parametrize(
        "knob",
        [
            {"limit": 3},
            {"scope": RecallScope(folder="work")},
            {"scope": RecallScope(kinds=[MemoryKind.EXPERIENCE])},
            {"scope": RecallScope(window=TimeWindow(since=date_type(2026, 3, 1)))},
            {"scope": RecallScope(window=TimeWindow(until=date_type(2026, 3, 1)))},
            {"include_graph_expansion": False},
        ],
    )
    def test_every_knob_changes_the_key(self, knob: dict) -> None:
        base = _recall_cache_key("recall", USER, "q")
        assert _recall_cache_key("recall", USER, "q", **knob) != base

    def test_different_query_changes_the_key(self) -> None:
        assert _recall_cache_key("recall", USER, "a") != _recall_cache_key("recall", USER, "b")

    def test_different_user_changes_the_key(self) -> None:
        # A collision here would serve one user's memories to another.
        assert _recall_cache_key("recall", "user-a", "q") != _recall_cache_key(
            "recall", "user-b", "q"
        )


async def test_invalidate_recall_cache_deletes_the_user_scoped_pattern() -> None:
    with patch.object(retrieval, "delete_cache", new=AsyncMock()) as mock_delete:
        await invalidate_recall_cache(USER)
    mock_delete.assert_awaited_once_with(MEMORY_SEARCH_CACHE_PATTERN.format(user_id=USER))


# ---------------------------------------------------------------------------
# _rerank_and_boost
# ---------------------------------------------------------------------------


class TestRerankAndBoost:
    async def test_empty_candidates_short_circuits_without_calling_the_model(self) -> None:
        rerank = AsyncMock()
        with patch.object(retrieval, "rerank", new=rerank):
            assert await _rerank_and_boost("q", [], ann_similarity={}, fts_ids=set()) == []
        rerank.assert_not_awaited()

    async def test_sorts_by_blended_score_descending(self) -> None:
        weak, strong = make_row("weak"), make_row("strong")
        with patch.object(retrieval, "rerank", new=AsyncMock(return_value=[-8.0, 4.0])):
            scored = await _rerank_and_boost("q", [weak, strong], ann_similarity={}, fts_ids=set())
        assert [item.row.content for item in scored] == ["strong", "weak"]

    async def test_rerank_timeout_falls_back_to_retrieval_order(self) -> None:
        # A slow/overloaded sidecar must not fail the user's turn: recall
        # degrades to dense-retrieval order (by cosine) instead of raising.
        low, high = make_row("low"), make_row("high")
        with patch.object(
            retrieval, "rerank", new=AsyncMock(side_effect=httpx.ReadTimeout("slow"))
        ):
            scored = await _rerank_and_boost(
                "q",
                [low, high],
                ann_similarity={str(low.id): 0.3, str(high.id): 0.9},
                fts_ids=set(),
            )
        assert [item.row.content for item in scored] == ["high", "low"]
        assert len(scored) == 2
        # In the fallback branch relevance IS the retrieval score, and a weak
        # cosine with no FTS anchor is not confident (no rerank signal to lean on).
        low_scored = next(item for item in scored if item.row.content == "low")
        assert low_scored.relevance == low_scored.base
        assert low_scored.confident is False

    async def test_rerank_operation_timeout_falls_back_to_retrieval_order(self) -> None:
        # The whole-operation deadline raises TimeoutError (not an httpx error);
        # the fallback must catch it too, not just HTTP failures.
        low, high = make_row("low"), make_row("high")
        with patch.object(retrieval, "rerank", new=AsyncMock(side_effect=TimeoutError)):
            scored = await _rerank_and_boost(
                "q",
                [low, high],
                ann_similarity={str(low.id): 0.3, str(high.id): 0.9},
                fts_ids=set(),
            )
        assert [item.row.content for item in scored] == ["high", "low"]

    async def test_importance_boost_is_applied_to_the_final_score(self) -> None:
        now = datetime.now(UTC)
        dull = make_row("dull", importance=0.1, mentioned_at=now)
        vital = make_row("vital", importance=1.0, mentioned_at=now)
        # Identical rerank logits and identical cosines: the ONLY separator
        # left is the importance boost, and the higher-importance row is
        # deliberately last in the input so a missing boost keeps it last.
        with patch.object(retrieval, "rerank", new=AsyncMock(return_value=[1.0, 1.0])):
            scored = await _rerank_and_boost(
                "q",
                [dull, vital],
                ann_similarity={str(dull.id): 0.6, str(vital.id): 0.6},
                fts_ids=set(),
            )
        assert [item.row.content for item in scored] == ["vital", "dull"]

    async def test_recency_boost_is_applied_to_the_final_score(self) -> None:
        now = datetime.now(UTC)
        stale = make_row("stale", mentioned_at=now - timedelta(days=400))
        fresh = make_row("fresh", mentioned_at=now)
        with patch.object(retrieval, "rerank", new=AsyncMock(return_value=[1.0, 1.0])):
            scored = await _rerank_and_boost(
                "q",
                [stale, fresh],
                ann_similarity={str(stale.id): 0.6, str(fresh.id): 0.6},
                fts_ids=set(),
            )
        assert [item.row.content for item in scored] == ["fresh", "stale"]

    async def test_strong_cosine_marks_a_candidate_confident(self) -> None:
        row = make_row()
        with patch.object(retrieval, "rerank", new=AsyncMock(return_value=[-9.0])):
            scored = await _rerank_and_boost(
                "q",
                [row],
                ann_similarity={str(row.id): HOSTED_EMBEDDING_MODEL.confident_cosine},
                fts_ids=set(),
            )
        assert scored[0].confident is True

    async def test_cosine_just_below_the_threshold_is_not_confident(self) -> None:
        row = make_row()
        with patch.object(retrieval, "rerank", new=AsyncMock(return_value=[-9.0])):
            scored = await _rerank_and_boost(
                "q",
                [row],
                ann_similarity={str(row.id): HOSTED_EMBEDDING_MODEL.confident_cosine - 0.001},
                fts_ids=set(),
            )
        assert scored[0].confident is False

    async def test_strong_raw_logit_marks_a_candidate_confident(self) -> None:
        row = make_row()
        with patch.object(
            retrieval, "rerank", new=AsyncMock(return_value=[CONFIDENT_RERANK_LOGIT])
        ):
            scored = await _rerank_and_boost("q", [row], ann_similarity={}, fts_ids=set())
        assert scored[0].confident is True

    async def test_keyword_anchor_marks_a_candidate_confident(self) -> None:
        row = make_row()
        with patch.object(retrieval, "rerank", new=AsyncMock(return_value=[-9.0])):
            scored = await _rerank_and_boost("q", [row], ann_similarity={}, fts_ids={str(row.id)})
        assert scored[0].confident is True

    async def test_no_signal_leaves_a_candidate_unconfident(self) -> None:
        row = make_row()
        with patch.object(retrieval, "rerank", new=AsyncMock(return_value=[-9.0])):
            scored = await _rerank_and_boost("q", [row], ann_similarity={}, fts_ids=set())
        assert scored[0].confident is False

    async def test_fts_only_candidate_falls_back_to_its_rank_position(self) -> None:
        # No cosine for either row: both fall back to rank position, so the
        # earlier (better-fused) row must win on an otherwise-flat rerank.
        first, second = make_row("first", importance=0.5), make_row("second", importance=0.5)
        now = datetime.now(UTC)
        first.mentioned_at = second.mentioned_at = now
        with patch.object(retrieval, "rerank", new=AsyncMock(return_value=[1.0, 1.0])):
            scored = await _rerank_and_boost("q", [first, second], ann_similarity={}, fts_ids=set())
        assert scored[0].row.content == "first"
        assert scored[0].score > scored[1].score
        # The fallback is 1 - index/total, on the same 0-1 scale as the cosine
        # ratio — a shifted scale (e.g. 2 - index/total) would rank FTS-only
        # rows above a perfect cosine match.
        sig = 1.0 / (1.0 + math.exp(-1.0))
        assert scored[0].base == 0.6 * sig + 0.4 * (1.0 - 0 / 2)
        assert scored[1].base == 0.6 * sig + 0.4 * (1.0 - 1 / 2)

    async def test_base_blends_sigmoid_and_cosine_ratio_at_60_40(self) -> None:
        # base = 0.6 * sigmoid(logit) + 0.4 * (cosine / best cosine) — exact
        # equality on purpose: the blend weights and best-cosine normalization
        # are the recall contract.
        best, other = make_row("best"), make_row("other")
        with patch.object(retrieval, "rerank", new=AsyncMock(return_value=[1.25, -0.75])):
            scored = await _rerank_and_boost(
                "q",
                [best, other],
                ann_similarity={str(best.id): 0.8, str(other.id): 0.4},
                fts_ids=set(),
            )
        by_content = {item.row.content: item for item in scored}
        assert by_content["best"].base == 0.6 * (1.0 / (1.0 + math.exp(-1.25))) + 0.4 * (0.8 / 0.8)
        # ``relevance`` is the sigmoid leg alone — it is what survival reads.
        assert by_content["best"].relevance == 1.0 / (1.0 + math.exp(-1.25))
        assert by_content["other"].relevance == math.exp(-0.75) / (1.0 + math.exp(-0.75))
        assert by_content["other"].base == 0.6 * (
            math.exp(-0.75) / (1.0 + math.exp(-0.75))
        ) + 0.4 * (0.4 / 0.8)

    async def test_a_zero_top_cosine_contributes_no_retrieval_signal(self) -> None:
        # A degenerate pool whose best cosine is 0.0 must neither divide by it
        # nor award free retrieval relevance: base is the sigmoid term alone.
        row = make_row("flat")
        with patch.object(retrieval, "rerank", new=AsyncMock(return_value=[1.0])):
            scored = await _rerank_and_boost(
                "q", [row], ann_similarity={str(row.id): 0.0}, fts_ids=set()
            )
        assert scored[0].base == 0.6 * (1.0 / (1.0 + math.exp(-1.0)))

    async def test_the_query_reaches_the_reranker_with_candidate_contents(self) -> None:
        rows = [make_row("alpha"), make_row("beta")]
        rerank = AsyncMock(return_value=[0.0, 0.0])
        with patch.object(retrieval, "rerank", new=rerank):
            await _rerank_and_boost("my query", rows, ann_similarity={}, fts_ids=set())
        rerank.assert_awaited_once_with("my query", ["alpha", "beta"], interactive=True)


# ---------------------------------------------------------------------------
# _graph_siblings
# ---------------------------------------------------------------------------


def _entity(entity_id: uuid.UUID | None = None, name: str = "Nadia") -> MagicMock:
    entity = MagicMock()
    entity.id = entity_id or uuid.uuid4()
    entity.name = name
    entity.entity_type = "person"
    return entity


class TestBuildEntries:
    async def test_maps_rows_to_entries_with_rounded_scores(self) -> None:
        row = make_row("mapped")
        fetch_entities = AsyncMock(return_value={})
        with patch.object(pg_store, "get_entities_for_memories", new=fetch_entities):
            entries = await build_entries([(row, 0.123456789)])
        assert entries[0].content == "mapped"
        assert entries[0].id == str(row.id)
        assert entries[0].relevance_score == 0.1235
        # Entities must be fetched for exactly these rows: an unscoped fetch
        # returns nothing and every entry silently loses its entity refs.
        assert last_await(fetch_entities).args == ([row.id],)

    async def test_updated_entry_carries_the_superseded_content(self) -> None:
        parent = make_row("lives in Bengaluru")
        child = make_row(
            "lives in San Francisco",
            parent_id=parent.id,
            relation_type=MemoryRelationType.UPDATES.value,
        )
        with (
            patch.object(
                pg_store, "get_entities_for_memories", new=AsyncMock(return_value={})
            ) as fetch_entities,
            patch.object(
                pg_store, "get_memories_by_ids", new=AsyncMock(return_value=[parent])
            ) as fetch_parents,
        ):
            entries = await build_entries([(child, 0.9)])

        # The liveness fetch must be scoped to the OWNER of the recalled rows:
        # unscoped (None) it returns nothing and every parent silently reads
        # as deleted, dropping previous_content across the board.
        assert last_await(fetch_parents).args[0] == child.user_id
        # Both lookups must target exactly these rows: an unscoped fetch
        # silently drops every parent and every entity ref.
        assert last_await(fetch_parents).args == (child.user_id, [str(parent.id)])
        assert last_await(fetch_entities).args == ([child.id],)
        assert entries[0].previous_content == "lives in Bengaluru"

    async def test_extends_relation_does_not_fetch_a_previous_version(self) -> None:
        parent = make_row("original")
        child = make_row(
            "extension", parent_id=parent.id, relation_type=MemoryRelationType.EXTENDS.value
        )
        fetch = AsyncMock(return_value=[parent])
        with (
            patch.object(pg_store, "get_entities_for_memories", new=AsyncMock(return_value={})),
            patch.object(pg_store, "get_memories_by_ids", new=fetch),
        ):
            entries = await build_entries([(child, 0.9)])
        fetch.assert_awaited_once_with(USER, [])
        assert entries[0].previous_content is None

    async def test_parent_expiring_exactly_now_is_already_expired(self) -> None:
        # forget_after == now is the deletion boundary: deleted content must
        # not ride back into the prompt for even one instant past its expiry.
        now = datetime(2026, 8, 27, 12, 0, 0, tzinfo=UTC)
        parent = make_row("expired at this instant", forget_after=now)
        child = make_row(
            "successor", parent_id=parent.id, relation_type=MemoryRelationType.UPDATES.value
        )
        with (
            freeze_time(now),
            patch.object(pg_store, "get_entities_for_memories", new=AsyncMock(return_value={})),
            patch.object(
                pg_store, "get_memories_by_ids", new=AsyncMock(return_value=[parent])
            ) as fetch_parents,
        ):
            entries = await build_entries([(child, 0.9)])

        # The liveness fetch must be scoped to the OWNER of the recalled rows:
        # unscoped (None) it returns nothing and every parent silently reads
        # as deleted, dropping previous_content across the board.
        assert last_await(fetch_parents).args[0] == child.user_id
        assert entries[0].previous_content is None

    async def test_missing_parent_row_leaves_previous_content_empty(self) -> None:
        child = make_row(
            "orphan", parent_id=uuid.uuid4(), relation_type=MemoryRelationType.UPDATES.value
        )
        with (
            patch.object(pg_store, "get_entities_for_memories", new=AsyncMock(return_value={})),
            patch.object(pg_store, "get_memories_by_ids", new=AsyncMock(return_value=[])),
        ):
            entries = await build_entries([(child, 0.9)])
        assert entries[0].previous_content is None

    async def test_entities_are_attached_to_their_own_entry(self) -> None:
        row = make_row("with entities")
        entity = MagicMock()
        entity.id = uuid.uuid4()
        entity.name = "Nadia"
        entity.entity_type = "person"
        with patch.object(
            pg_store,
            "get_entities_for_memories",
            new=AsyncMock(return_value={row.id: [entity]}),
        ):
            entries = await build_entries([(row, 0.5)])
        assert [ref.name for ref in entries[0].entities] == ["Nadia"]

    async def test_empty_input_returns_no_entries(self) -> None:
        with patch.object(pg_store, "get_entities_for_memories", new=AsyncMock(return_value={})):
            assert await build_entries([]) == []

    async def test_entity_and_parent_fetches_overlap(self) -> None:
        """The entity and parent lookups must start concurrently, not in sequence."""
        parent = make_row("parent content")
        child = make_row(
            "child content",
            parent_id=parent.id,
            relation_type=MemoryRelationType.UPDATES.value,
        )
        parents_started = asyncio.Event()

        async def slow_entities(_ids: object) -> dict:
            await asyncio.wait_for(parents_started.wait(), timeout=5)
            return {}

        async def fast_parents(_user_id: object, _ids: object) -> list:
            parents_started.set()
            return [parent]

        with (
            patch.object(pg_store, "get_entities_for_memories", new=slow_entities),
            patch.object(pg_store, "get_memories_by_ids", new=fast_parents),
        ):
            entries = await build_entries([(child, 0.9)])
        assert entries[0].previous_content == "parent content"


# ---------------------------------------------------------------------------
# recall (end to end, mocked stores)
# ---------------------------------------------------------------------------


class _RecallHarness:
    """Drives the real recall pipeline with every I/O boundary faked."""

    def __init__(self) -> None:
        self.rerank_inputs: list[list[str]] = []
        self.rerank_scores: dict[str, float] = {}

    async def fake_rerank(
        self, _query: str, documents: list[str], *, interactive: bool = False
    ) -> list[float]:
        self.rerank_inputs.append(list(documents))
        return [self.rerank_scores.get(document, 0.0) for document in documents]

    def patches(
        self,
        *,
        ann: list[tuple[str, float]],
        fts: list[tuple[MemoryRecord, float]],
        rows: list[MemoryRecord],
        entities: dict | None = None,
        siblings: list[MemoryRecord] | None = None,
    ):
        return (
            patch.object(retrieval, "embed_query", new=AsyncMock(return_value=[0.1] * 8)),
            patch.object(
                memory_vectors,
                "nearest_memories",
                new=AsyncMock(
                    return_value=[
                        (row, similarity)
                        for memory_id, similarity in ann
                        for row in rows
                        if str(row.id) == memory_id
                    ]
                ),
            ),
            patch.object(pg_store, "fts_search", new=AsyncMock(return_value=fts)),
            patch.object(pg_store, "get_memories_by_ids", new=AsyncMock(return_value=rows)),
            patch.object(
                pg_store,
                "get_entities_for_memories",
                new=AsyncMock(return_value=entities or {}),
            ),
            patch.object(
                pg_store,
                "get_sibling_memories",
                new=AsyncMock(return_value=siblings or []),
            ),
            patch.object(retrieval, "rerank", new=self.fake_rerank),
        )


async def _run_recall(harness: _RecallHarness, patches, *, query: str = "the query", **kwargs):
    with ExitStack() as stack:
        for patcher in patches:
            stack.enter_context(patcher)
        return await recall(USER, query, **kwargs)


class TestRecallCaching:
    """recall is cached per query, but only when the full pipeline produced the result."""

    @staticmethod
    async def _recall_twice(harness: _RecallHarness, patches) -> list:
        results = []
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            for _ in range(2):
                results.append(await recall(USER, "the query", include_graph_expansion=False))
        return results

    async def test_full_result_is_cached_and_served_to_the_next_call(self, fake_redis) -> None:
        row = make_row("the answer")
        harness = _RecallHarness()
        harness.rerank_scores = {"the answer": 5.0}
        patches = harness.patches(ann=[(str(row.id), 0.9)], fts=[], rows=[row])
        first, second = await self._recall_twice(harness, patches)

        assert first.degraded is False
        assert [m.content for m in second.memories] == ["the answer"]
        assert len(harness.rerank_inputs) == 1  # second call was a cache hit

    @pytest.mark.regression
    async def test_timed_out_embed_is_not_cached_and_the_next_call_recomputes(
        self, fake_redis
    ) -> None:
        row = make_row("the answer")
        harness = _RecallHarness()
        harness.rerank_scores = {"the answer": 5.0}
        patches = harness.patches(ann=[(str(row.id), 0.9)], fts=[], rows=[row])
        embed = AsyncMock(side_effect=[httpx.ReadTimeout("slow"), [0.1] * 8])
        patches = (patch.object(retrieval, "embed_query", new=embed), *patches[1:])
        async with captured_wide_event() as event:
            first, second = await self._recall_twice(harness, patches)

        assert first.degraded is True
        assert first.memories == []
        assert second.degraded is False
        assert [m.content for m in second.memories] == ["the answer"]
        assert embed.await_count == 2
        assert {
            "msg": "memory_recall_degraded",
            "reasons": ["embed_query_skipped"],
            "result_count": 0,
        } in event["warnings"]

    async def test_skipped_rerank_is_not_cached(self, fake_redis) -> None:
        row = make_row("the answer")
        harness = _RecallHarness()
        patches = harness.patches(ann=[(str(row.id), 0.9)], fts=[], rows=[row])
        rerank = AsyncMock(side_effect=TimeoutError)
        patches = (*patches[:-1], patch.object(retrieval, "rerank", new=rerank))
        async with captured_wide_event() as event:
            first, second = await self._recall_twice(harness, patches)

        assert first.degraded is True
        assert second.degraded is True
        assert rerank.await_count == 2
        assert await fake_redis.keys("user:*:memories:*") == []
        assert {
            "msg": "memory_recall_degraded",
            "reasons": ["rerank_skipped"],
            "result_count": 1,
        } in event["warnings"]


class TestRecall:
    async def test_returns_hydrated_ranked_entries(self) -> None:
        best, worst = make_row("the answer"), make_row("unrelated")
        harness = _RecallHarness()
        harness.rerank_scores = {"the answer": 5.0, "unrelated": -9.0}
        result = await _run_recall(
            harness,
            harness.patches(
                ann=[(str(best.id), 0.9), (str(worst.id), 0.1)],
                fts=[],
                rows=[best, worst],
            ),
            include_graph_expansion=False,
        )
        assert [memory.content for memory in result.memories] == ["the answer"]
        assert result.total_count == 1

    @pytest.mark.parametrize(("logit", "confident"), [(5.0, True), (-9.0, False)])
    async def test_it_reports_whether_anything_matched_confidently(
        self, logit: float, confident: bool
    ) -> None:
        row = make_row("a fact")
        harness = _RecallHarness()
        harness.rerank_scores = {"a fact": logit}
        result = await _run_recall(
            harness,
            harness.patches(ann=[(str(row.id), 0.1)], fts=[], rows=[row]),
            include_graph_expansion=False,
        )
        assert result.memories
        assert result.has_confident_match is confident

    async def test_empty_index_returns_an_empty_result(self) -> None:
        harness = _RecallHarness()
        result = await _run_recall(
            harness, harness.patches(ann=[], fts=[], rows=[]), include_graph_expansion=False
        )
        assert result.memories == []
        assert result.total_count == 0

    async def test_limit_truncates_the_result_set(self) -> None:
        rows = [make_row(f"fact {i}") for i in range(6)]
        harness = _RecallHarness()
        harness.rerank_scores = {row.content: 5.0 - index * 0.01 for index, row in enumerate(rows)}
        result = await _run_recall(
            harness,
            harness.patches(ann=[(str(row.id), 0.9) for row in rows], fts=[], rows=rows),
            limit=2,
            include_graph_expansion=False,
        )
        assert len(result.memories) == 2

    async def test_graph_expansion_is_skipped_when_disabled(self) -> None:
        base = make_row("base")
        sibling = make_row("sibling")
        harness = _RecallHarness()
        harness.rerank_scores = {"base": 5.0, "sibling": 5.0}
        result = await _run_recall(
            harness,
            harness.patches(
                ann=[(str(base.id), 0.9)],
                fts=[],
                rows=[base],
                entities={base.id: [_entity()]},
                siblings=[sibling],
            ),
            include_graph_expansion=False,
        )
        assert [memory.content for memory in result.memories] == ["base"]

    async def test_graph_sibling_survives_a_full_base_candidate_pool(self) -> None:
        """A sibling appended to the end of the pool must not be discarded when slicing to RERANK_CANDIDATES."""
        base = [make_row(f"base fact {i}") for i in range(RERANK_CANDIDATES + 5)]
        sibling = make_row("the sibling that answers the query")
        harness = _RecallHarness()
        # Base rows rerank very low, the sibling very high: under absolute
        # scoring the sibling must come out on top (the old min-max assertion
        # that it was the ONLY survivor pinned relative-deletion behavior).
        harness.rerank_scores = {row.content: -9.0 for row in base}
        harness.rerank_scores[sibling.content] = 5.0
        result = await _run_recall(
            harness,
            harness.patches(
                ann=[(str(row.id), 0.4) for row in base],
                fts=[],
                rows=base,
                entities={base[0].id: [_entity()]},
                siblings=[sibling],
            ),
            include_graph_expansion=True,
        )
        assert sibling.content in harness.rerank_inputs[0], (
            "graph sibling never reached the reranker"
        )
        assert result.memories[0].content == sibling.content

    def test_rerank_pool_cap_is_sixteen(self) -> None:
        """Pin the rerank pool cap: sidecar load dominates ranking cost."""
        assert RERANK_CANDIDATES == 16

    async def test_recall_reports_per_stage_timings(self) -> None:
        """Every pipeline stage must report its own timing bucket."""
        best = make_row("the answer")
        harness = _RecallHarness()
        harness.rerank_scores = {"the answer": 5.0}
        async with captured_wide_event() as event:
            await _run_recall(
                harness,
                harness.patches(
                    ann=[(str(best.id), 0.9)],
                    fts=[],
                    rows=[best],
                ),
                include_graph_expansion=False,
            )
        assert set(event["memory"]["timings"]) == {
            "embed_ms",
            "ann_ms",
            "fts_ms",
            "siblings_ms",
            "rerank_ms",
            "total_ms",
        }

    async def test_base_pool_is_still_capped_at_the_rerank_budget(self) -> None:
        base = [make_row(f"base fact {i}") for i in range(RERANK_CANDIDATES + 5)]
        harness = _RecallHarness()
        result = await _run_recall(
            harness,
            harness.patches(ann=[(str(row.id), 0.4) for row in base], fts=[], rows=base),
            include_graph_expansion=False,
        )
        assert len(harness.rerank_inputs[0]) == RERANK_CANDIDATES
        assert result.memories

    async def test_pool_never_smaller_than_the_requested_limit(self) -> None:
        """A search asking for more than the cap must not be truncated by it."""
        base = [make_row(f"base fact {i}") for i in range(RERANK_CANDIDATES + 5)]
        harness = _RecallHarness()
        harness.rerank_scores = {row.content: 5.0 for row in base}
        result = await _run_recall(
            harness,
            harness.patches(ann=[(str(row.id), 0.4) for row in base], fts=[], rows=base),
            limit=RERANK_CANDIDATES + 4,
            include_graph_expansion=False,
        )
        assert len(harness.rerank_inputs[0]) == RERANK_CANDIDATES + 4
        assert len(result.memories) == RERANK_CANDIDATES + 4

    async def test_every_leg_searches_only_the_callers_scope(self) -> None:
        """Filtering the nearest 30 afterwards found nothing when all 30 sat outside the folder."""
        row = make_row("the answer")
        scope = RecallScope(folder="work", window=TimeWindow(since=date_type(2026, 3, 1)))
        harness = _RecallHarness()
        patches = harness.patches(ann=[(str(row.id), 0.9)], fts=[], rows=[row])
        with ExitStack() as stack:
            _, nearest, fts, _, _, siblings, _ = [stack.enter_context(p) for p in patches]
            await recall(USER, "the query", scope=scope)

        assert nearest.await_args.kwargs["scope"] == scope
        assert fts.await_args.kwargs["scope"] == scope
        # A related memory may be filed in another folder, but not in another time.
        assert siblings.await_args.kwargs["scope"] == RecallScope(window=scope.window)

    async def test_the_strongest_matches_supply_the_siblings_and_the_whole_pool_is_excluded(
        self,
    ) -> None:
        base = [make_row(f"fact {i}") for i in range(GRAPH_EXPANSION_SOURCE_RESULTS + 2)]
        patches = _RecallHarness().patches(
            ann=[(str(row.id), 0.9 - i * 0.1) for i, row in enumerate(base)], fts=[], rows=base
        )
        with ExitStack() as stack:
            siblings = [stack.enter_context(p) for p in patches][5]
            await recall(USER, "the query")

        ids = [row.id for row in base]
        siblings.assert_awaited_once_with(
            USER,
            ids[:GRAPH_EXPANSION_SOURCE_RESULTS],
            exclude_ids=ids,
            limit=GRAPH_EXPANSION_MAX_SIBLINGS,
            scope=EVERYTHING,
        )

    async def test_fts_only_hit_is_recalled_without_any_ann_hit(self) -> None:
        row = make_row("PROJ-4821 tracks the refactor")
        harness = _RecallHarness()
        harness.rerank_scores = {row.content: 5.0}
        result = await _run_recall(
            harness,
            harness.patches(ann=[], fts=[(row, 0.8)], rows=[]),
            include_graph_expansion=False,
        )
        assert [memory.content for memory in result.memories] == [row.content]

    @pytest.mark.regression
    async def test_recall_degrades_to_fts_only_when_the_embed_sidecar_fails(self) -> None:
        """A failed interactive embedding degrades recall to the FTS order instead of sinking it."""
        row = make_row("PROJ-4821 tracks the refactor")
        harness = _RecallHarness()
        harness.rerank_scores = {row.content: 5.0}
        patches = harness.patches(ann=[], fts=[(row, 0.8)], rows=[])
        # Swap the success-returning embed patch for one that fails fast.
        patches = (
            patch.object(
                retrieval, "embed_query", new=AsyncMock(side_effect=httpx.ReadTimeout("slow"))
            ),
            *patches[1:],
        )
        result = await _run_recall(harness, patches, include_graph_expansion=False)
        assert [memory.content for memory in result.memories] == [row.content]


class TestRecallAsksEachStoreForThisUser:
    async def test_each_step_gets_the_user_the_query_and_the_scope(self) -> None:
        found, sibling = make_row("found"), make_row("sibling")
        embed = AsyncMock(return_value=[0.1])
        scope = RecallScope(folder="work")
        nearest = AsyncMock(return_value=[(found, 0.9)])
        words = AsyncMock(return_value=[(found, 1.0)])
        siblings = AsyncMock(return_value=[sibling])
        entities = AsyncMock(return_value={})
        scored = AsyncMock(return_value=[])
        with (
            patch.object(retrieval, "embed_query", embed),
            patch.object(memory_vectors, "nearest_memories", nearest),
            patch.multiple(
                pg_store,
                fts_search=words,
                get_sibling_memories=siblings,
                get_entities_for_memories=entities,
                get_memories_by_ids=AsyncMock(return_value=[]),
            ),
            patch.object(retrieval, "_rerank_and_boost", scored),
        ):
            await recall(USER, "the query", scope=scope)

        assert last_await(embed).args[0] == "the query"
        nearest.assert_awaited_once_with(
            USER, active_model().name, [0.1], ANN_CANDIDATES, scope=scope
        )
        words.assert_awaited_once_with(USER, "the query", FTS_CANDIDATES, scope=scope)
        siblings.assert_awaited_once_with(
            USER,
            [found.id],
            exclude_ids=[found.id],
            limit=GRAPH_EXPANSION_MAX_SIBLINGS,
            scope=scope.across_folders(),
        )
        scored.assert_awaited_once_with(
            "the query",
            [found, sibling],
            ann_similarity={str(found.id): 0.9},
            fts_ids={str(found.id)},
        )
        entities.assert_awaited_once_with([found.id, sibling.id])

    @pytest.mark.parametrize(
        ("meant", "typed", "ranked"),
        [("ab", "b", "ba"), ("ab", "c", "acb")],
        ids=["found by both comes first", "the two searches count alike"],
    )
    async def test_the_two_searches_are_ranked_together(
        self, meant: str, typed: str, ranked: str
    ) -> None:
        rows = {name: make_row(name) for name in "abc"}
        scored = AsyncMock(return_value=[])
        with (
            patch.object(retrieval, "embed_query", AsyncMock(return_value=[0.1])),
            patch.object(
                memory_vectors,
                "nearest_memories",
                AsyncMock(return_value=[(rows[name], 0.9) for name in meant]),
            ),
            patch.multiple(
                pg_store,
                fts_search=AsyncMock(return_value=[(rows[name], 1.0) for name in typed]),
                get_entities_for_memories=AsyncMock(return_value={}),
            ),
            patch.object(retrieval, "_rerank_and_boost", scored),
        ):
            await recall(USER, "q", include_graph_expansion=False)

        assert [row.content for row in last_await(scored).args[1]] == list(ranked)

    async def test_a_recall_that_finds_nothing_is_empty_not_an_error(self) -> None:
        with (
            patch.object(retrieval, "embed_query", AsyncMock(return_value=[0.1])),
            patch.object(memory_vectors, "nearest_memories", AsyncMock(return_value=[])),
            patch.object(pg_store, "fts_search", AsyncMock(return_value=[])),
        ):
            details = await retrieval._entry_details([])
            result = await recall(USER, "q")

        assert (details.entities, details.replaced, result.memories) == ({}, {}, [])


class TestRecallLogsNoUserText:
    async def test_the_chat_turn_event_records_the_query_shape_and_never_its_words(self) -> None:
        """Recall runs inside the chat turn's boundary, so its query is the user's own message."""
        query = "my therapist said the divorce papers arrive friday"
        row = make_row("a fact")
        harness = _RecallHarness()
        recorder = WideEventRecorder()
        with patch("shared.py.wide_events._loguru", recorder):
            async with wide_task("chat_stream"):
                await _run_recall(
                    harness,
                    harness.patches(ann=[(str(row.id), 0.9)], fts=[], rows=[row]),
                    query=query,
                    include_graph_expansion=False,
                )

        assert "divorce" not in json.dumps(recorder.events, default=str)
        assert recorder.event("chat_stream")["memory"]["query"] == user_text_shape(query)


class TestRecallQualityRegressions:
    """Audited recall-quality defects — each test failed before its fix."""

    @pytest.mark.regression
    async def test_thin_raw_gap_keeps_the_runner_up(self) -> None:
        """Min-max normalization used to force a thin gap (cosine 0.72 vs 0.71) to 1.0 vs 0.0, cutting the runner-up."""
        dog = make_row("my dog is Rex")
        allergy = make_row("Rex is allergic to chicken")
        harness = _RecallHarness()
        harness.rerank_scores = {dog.content: 2.01, allergy.content: 2.00}
        result = await _run_recall(
            harness,
            harness.patches(
                ann=[(str(dog.id), 0.72), (str(allergy.id), 0.71)],
                fts=[],
                rows=[dog, allergy],
            ),
            include_graph_expansion=False,
        )
        assert sorted(memory.content for memory in result.memories) == sorted(
            [dog.content, allergy.content]
        )

    @pytest.mark.regression
    async def test_boosts_decide_ordering_but_never_survival(self) -> None:
        """The dropoff floor used to be computed post-boost, so a 1.38x-boosted top hit could bury an 0.8x un-boosted answer."""
        now = datetime.now(UTC)
        old_relevant = make_row(
            "user is allergic to peanuts",
            importance=0.0,
            mentioned_at=now - timedelta(days=400),
            created_at=now - timedelta(days=400),
        )
        boosted_marginal = make_row(
            "user tried a new peanut butter brand", importance=1.0, mentioned_at=now
        )
        noise = make_row("user's favorite color is green", importance=0.5, mentioned_at=now)
        harness = _RecallHarness()
        harness.rerank_scores = {
            old_relevant.content: 0.0,
            boosted_marginal.content: 3.0,
            noise.content: -5.0,
        }
        result = await _run_recall(
            harness,
            harness.patches(
                ann=[
                    (str(boosted_marginal.id), 0.80),
                    (str(old_relevant.id), 0.55),
                    (str(noise.id), 0.30),
                ],
                fts=[],
                rows=[boosted_marginal, old_relevant, noise],
            ),
            include_graph_expansion=False,
        )
        contents = [memory.content for memory in result.memories]
        # Boosts still order the list; the relevant-but-un-boosted answer
        # survives; genuinely irrelevant noise is still cut.
        assert contents == [boosted_marginal.content, old_relevant.content]

    @pytest.mark.regression
    async def test_forgotten_parent_content_is_not_injected(self) -> None:
        """previous_content must not resurrect a version the user deleted."""
        parent = make_row("lives at the old address", is_forgotten=True)
        child = make_row(
            "lives at the new address",
            parent_id=parent.id,
            relation_type=MemoryRelationType.UPDATES.value,
        )
        with (
            patch.object(pg_store, "get_entities_for_memories", new=AsyncMock(return_value={})),
            patch.object(
                pg_store, "get_memories_by_ids", new=AsyncMock(return_value=[parent])
            ) as fetch_parents,
        ):
            entries = await build_entries([(child, 0.9)])

        # The liveness fetch must be scoped to the OWNER of the recalled rows:
        # unscoped (None) it returns nothing and every parent silently reads
        # as deleted, dropping previous_content across the board.
        assert last_await(fetch_parents).args[0] == child.user_id
        assert entries[0].previous_content is None

    async def test_expired_forget_after_parent_content_is_not_injected(self) -> None:
        parent = make_row(
            "temporary hotel address", forget_after=datetime.now(UTC) - timedelta(days=1)
        )
        child = make_row(
            "permanent address",
            parent_id=parent.id,
            relation_type=MemoryRelationType.UPDATES.value,
        )
        with (
            patch.object(pg_store, "get_entities_for_memories", new=AsyncMock(return_value={})),
            patch.object(
                pg_store, "get_memories_by_ids", new=AsyncMock(return_value=[parent])
            ) as fetch_parents,
        ):
            entries = await build_entries([(child, 0.9)])

        # The liveness fetch must be scoped to the OWNER of the recalled rows:
        # unscoped (None) it returns nothing and every parent silently reads
        # as deleted, dropping previous_content across the board.
        assert last_await(fetch_parents).args[0] == child.user_id
        assert entries[0].previous_content is None


# ---------------------------------------------------------------------------
# recall_episodes / _episode_summary_search / recall_chats
# ---------------------------------------------------------------------------


class TestRecallEpisodes:
    @pytest.fixture(autouse=True)
    def _pin_local_today(self):
        # recall_episodes anchors its window on the user's local day; pin it so
        # these tests stay hermetic (no user_repository lookup).
        with patch(
            "app.memory.retrieval.local_today", AsyncMock(return_value=date_type(2026, 3, 15))
        ):
            yield

    async def test_the_day_summaries_are_searched_for_this_user(self) -> None:
        summaries = AsyncMock(return_value=[])
        with (
            patch.object(pg_store, "search_episode_entries", AsyncMock(return_value=[])),
            patch.object(retrieval, "_episode_summary_search", summaries),
        ):
            await recall_episodes(USER, "the trip", limit=3, window=MARCH)

        summaries.assert_awaited_once_with(USER, "the trip", 3, MARCH)

    async def test_entry_hits_outrank_summary_hits(self) -> None:
        entry_day, summary_day = date_type(2026, 3, 12), date_type(2025, 1, 1)
        with (
            patch.object(
                pg_store,
                "search_episode_entries",
                new=AsyncMock(
                    return_value=[(entry_day, {"time": "09:30", "text": "shipped the API"})]
                ),
            ),
            patch.object(
                retrieval,
                "_episode_summary_search",
                new=AsyncMock(
                    return_value=[EpisodeHit(date=summary_day, text="a quiet day", score=0.7)]
                ),
            ),
        ):
            hits = await recall_episodes(USER, "shipped the api")
        assert [hit.date for hit in hits] == [entry_day, summary_day]
        assert hits[0].time == "09:30"
        assert hits[1].time is None

    async def test_summary_for_a_day_already_covered_by_entries_is_dropped(self) -> None:
        day = date_type(2026, 3, 12)
        with (
            patch.object(
                pg_store,
                "search_episode_entries",
                new=AsyncMock(return_value=[(day, {"time": "09:30", "text": "shipped"})]),
            ),
            patch.object(
                retrieval,
                "_episode_summary_search",
                new=AsyncMock(return_value=[EpisodeHit(date=day, text="day summary")]),
            ),
        ):
            hits = await recall_episodes(USER, "shipped")
        assert len(hits) == 1
        assert hits[0].text == "shipped"

    async def test_limit_truncates_the_combined_hit_list(self) -> None:
        day = date_type(2026, 3, 12)
        rows = [(day, {"time": f"0{i}:00", "text": f"entry {i}"}) for i in range(5)]
        with (
            patch.object(pg_store, "search_episode_entries", new=AsyncMock(return_value=rows)),
            patch.object(retrieval, "_episode_summary_search", new=AsyncMock(return_value=[])),
        ):
            hits = await recall_episodes(USER, "entry", limit=2)
        assert len(hits) == 2

    async def test_the_window_is_anchored_on_the_calling_users_local_day(self) -> None:
        # The anchor must be THIS user's local today — another user's timezone
        # (or a default one) shifts the window a day at timezone edges.
        local_today = AsyncMock(return_value=date_type(2026, 3, 15))
        with (
            patch("app.memory.retrieval.local_today", local_today),
            patch.object(pg_store, "search_episode_entries", new=AsyncMock(return_value=[])),
            patch.object(retrieval, "_episode_summary_search", new=AsyncMock(return_value=[])),
        ):
            await recall_episodes(USER, "anything")
        local_today.assert_awaited_once_with(USER)

    async def test_lookback_window_and_tokens_are_passed_to_the_store(self) -> None:
        from app.constants.memory import EPISODE_ENTRY_CANDIDATES, EPISODE_SEARCH_DAYS

        search = AsyncMock(return_value=[])
        with (
            patch.object(pg_store, "search_episode_entries", new=search),
            patch.object(retrieval, "_episode_summary_search", new=AsyncMock(return_value=[])),
        ):
            await recall_episodes(USER, "Nadia's BIRTHDAY at 5")
        assert last_await(search).args == (USER, ["nadia's", "birthday"])
        assert last_await(search).kwargs["limit"] == EPISODE_ENTRY_CANDIDATES
        expected_since = date_type(2026, 3, 15) - timedelta(days=EPISODE_SEARCH_DAYS)
        assert last_await(search).kwargs["window"] == TimeWindow(since=expected_since)

    @pytest.mark.parametrize(
        ("asked", "searched"),
        [
            (
                TimeWindow(date_type(2025, 6, 1), date_type(2025, 6, 30)),
                TimeWindow(date_type(2025, 6, 1), date_type(2025, 6, 30)),
            ),
            (
                TimeWindow(until=date_type(2025, 6, 30)),
                TimeWindow(
                    date_type(2025, 6, 30) - timedelta(days=EPISODE_SEARCH_DAYS),
                    date_type(2025, 6, 30),
                ),
            ),
        ],
    )
    async def test_a_named_time_replaces_the_default_lookback(
        self, asked: TimeWindow, searched: TimeWindow
    ) -> None:
        search, summaries = AsyncMock(return_value=[]), AsyncMock(return_value=[])
        with (
            patch.object(pg_store, "search_episode_entries", new=search),
            patch.object(retrieval, "_episode_summary_search", new=summaries),
        ):
            await recall_episodes(USER, "the trip", window=asked)
        assert last_await(search).kwargs["window"] == searched
        assert last_await(summaries).args[3] == asked


class TestEpisodeSummarySearch:
    async def test_returns_a_hit_per_summarized_day(self) -> None:
        nearest = AsyncMock(
            return_value=[
                memory_vectors.EpisodeHit(
                    date=date_type(2026, 3, 12), summary="a productive day", similarity=0.812345
                )
            ]
        )
        with (
            patch.object(retrieval, "embed_query", new=AsyncMock(return_value=[0.1])),
            patch.object(memory_vectors, "nearest_episodes", new=nearest),
        ):
            hits = await _episode_summary_search(USER, "productive", 5, MARCH)
        assert hits == [
            EpisodeHit(date=date_type(2026, 3, 12), text="a productive day", score=0.8123)
        ]
        nearest.assert_awaited_once_with(USER, active_model().name, [0.1], 5, window=MARCH)

    async def test_no_matching_days_gives_no_hits(self) -> None:
        with (
            patch.object(retrieval, "embed_query", new=AsyncMock(return_value=[0.1])),
            patch.object(memory_vectors, "nearest_episodes", new=AsyncMock(return_value=[])),
        ):
            assert await _episode_summary_search(USER, "q", 5, MARCH) == []


OLD, NEW = ("c-old", date_type(2026, 3, 2)), ("c-new", date_type(2026, 3, 12))


def _passage(chat: ChatDay, seq: int, content: str) -> ChatPassage:
    """Build a passage said seq minutes past nine."""
    return ChatPassage(chat, time(9, seq), seq, content)


@contextmanager
def _chat_store(
    *,
    best: dict[ChatDay, list[ChatPassage]] | None = None,
    messages: list[ChatPassage] | None = None,
    exchanges: list[ChatPassage] | None = None,
    embed: AsyncMock | None = None,
) -> Generator[MagicMock]:
    """Fake the chat index: best are the chats read back whole, with all the user said in each."""
    store = MagicMock()
    store.nearest_chats = AsyncMock(return_value=list(best or {}))
    store.said_in = AsyncMock(return_value=best or {})
    store.nearest_said = AsyncMock(return_value=messages or [])
    store.nearest_exchanges = AsyncMock(return_value=exchanges or [])
    with (
        patch.object(retrieval, "embed_query", new=embed or AsyncMock(return_value=[0.5])),
        patch.object(retrieval, "memory_chats", store),
    ):
        yield store


class TestRecallChats:
    async def test_the_closest_chats_come_whole_and_others_by_what_comes_close(self) -> None:
        with _chat_store(
            best={NEW: [_passage(NEW, 1, "which hotel?"), _passage(NEW, 3, "thanks")]},
            messages=[
                _passage(OLD, 9, "ran my second 10k"),
                _passage(NEW, 1, "which hotel?"),
                _passage(OLD, 2, "ran my first 10k"),
            ],
            exchanges=[_passage(NEW, 1, "user: which hotel?\ngaia: Casa Balthazar")],
        ):
            got = await recall_chats(USER, "hotel")

        assert got == [
            RecalledChat(
                began=datetime.combine(OLD[1], time(9, 2)),
                said=["ran my first 10k", "ran my second 10k"],
                whole=False,
                exchanges=[],
            ),
            RecalledChat(
                began=datetime.combine(NEW[1], time(9, 1)),
                said=["which hotel?", "thanks"],
                whole=True,
                exchanges=["user: which hotel?\ngaia: Casa Balthazar"],
            ),
        ]

    async def test_what_gaia_said_is_found_in_a_chat_the_user_said_nothing_close_in(self) -> None:
        with _chat_store(exchanges=[_passage(OLD, 1, "gaia: see you")]):
            [chat] = await recall_chats(USER, "q")

        assert (chat.said, chat.whole, chat.exchanges) == ([], False, ["gaia: see you"])

    async def test_the_search_covers_the_queries_words_and_the_asked_window(self) -> None:
        with _chat_store(best={OLD: [_passage(OLD, 1, "roses")]}) as store:
            await recall_chats(USER, "Rose rose garden", window=MARCH)

        model = active_model().name
        store.nearest_chats.assert_awaited_once_with(
            USER, model, [0.5], ["garden", "rose"], CHATS_READ_WHOLE, window=MARCH
        )
        store.nearest_said.assert_awaited_once_with(
            USER, model, [0.5], PassageSearch(CHAT_MESSAGES, MARCH)
        )
        store.said_in.assert_awaited_once_with(USER, [OLD])
        store.nearest_exchanges.assert_awaited_once_with(
            USER, model, [0.5], PassageSearch(CHAT_EXCHANGES, MARCH)
        )

    async def test_a_day_of_heavy_messaging_is_cut_where_it_stops_fitting(self) -> None:
        line = "x" * SAID_MAX_CHARS
        fits = CHAT_SAID_MAX_CHARS // SAID_MAX_CHARS
        with _chat_store(best={OLD: [_passage(OLD, n, line) for n in range(fits + 1)]}):
            [chat] = await recall_chats(USER, "q")

        assert chat.said == [line] * fits

    @pytest.mark.regression
    async def test_two_chats_of_one_day_come_in_the_order_they_were_had(self) -> None:
        """A count given at 05:26 and a newer one at 09:28 came back in no order."""
        morning, evening = ("z", OLD[1]), ("a", OLD[1])
        with _chat_store(
            messages=[_passage(evening, 20, "close to 1300"), _passage(morning, 5, "I have 1250")]
        ):
            chats = await recall_chats(USER, "followers")

        assert [chat.said for chat in chats] == [["I have 1250"], ["close to 1300"]]

    async def test_a_chat_read_whole_still_shows_the_sentence_a_long_message_was_found_by(
        self,
    ) -> None:
        long = "a" * SAID_MAX_CHARS
        with _chat_store(
            best={OLD: [_passage(OLD, 1, long)]},
            messages=[replace(_passage(OLD, 1, long), closest="By the way, I moved.")],
        ):
            [chat] = await recall_chats(USER, "where do I live")

        assert chat.said == [f"{long} ... By the way, I moved."]

    async def test_a_long_message_is_cut(self) -> None:
        with _chat_store(messages=[_passage(OLD, 1, "a" * (SAID_MAX_CHARS + 1))]):
            [chat] = await recall_chats(USER, "q")

        assert chat.said == ["a" * SAID_MAX_CHARS]


@pytest.mark.unit
class TestSaidBefore:
    async def test_the_closest_of_the_users_words_outside_this_chat_are_returned(self) -> None:
        near = [_passage(OLD, 0, "I moved to Berlin")]
        lookup = AsyncMock(return_value=near)
        embed = AsyncMock(return_value=[0.7])
        has_passages = AsyncMock(return_value=True)
        with (
            patch.object(memory_chats, "has_passages", new=has_passages),
            patch.object(retrieval, "embed_query", new=embed),
            patch.object(memory_chats, "nearest_said", new=lookup),
        ):
            assert await said_before(USER, "find me a flat", conversation_id="c-now") == near

        has_passages.assert_awaited_once_with(
            USER, active_model().name, exclude_conversation_id="c-now"
        )
        embed.assert_awaited_once_with("find me a flat", interactive=True)
        lookup.assert_awaited_once_with(
            USER,
            active_model().name,
            [0.7],
            PassageSearch(SAID_BEFORE, min_similarity=SAID_BEFORE_MIN_SIMILARITY, in_view="c-now"),
        )

    async def test_single_conversation_cache_skips_embed_for_same_conversation(self) -> None:
        from types import SimpleNamespace

        from app.constants.memory import CHAT_PASSAGES_EXIST_CACHE_KEY, PassageKind
        from app.db.vector.memory_chats import IndexedPassage, Passage, UnindexedChat

        store: dict[str, str] = {}
        redis_stub = SimpleNamespace(
            get=AsyncMock(side_effect=lambda k: store.get(k)),
            set=AsyncMock(side_effect=lambda k, v, ex=None: store.__setitem__(k, v)),
        )
        cache_key = CHAT_PASSAGES_EXIST_CACHE_KEY.format(user_id=USER, model="m")
        store[cache_key] = "0"
        today_passage = IndexedPassage(
            passage=Passage(
                seq=1, kind=PassageKind.SAID, part=0, at=datetime.now(UTC), content="x"
            ),
            said_at=datetime.now(UTC),
            embedding=[0.1],
        )
        with patch.object(memory_chats, "redis_cache", SimpleNamespace(redis=redis_stub)):
            # First chat indexed -> stores its conversation_id.
            await memory_chats._seed_passages_cache(
                UnindexedChat("c-first", USER, 2, 0), "m", [today_passage]
            )
            assert store[cache_key] == "c-first"
            assert (
                await memory_chats.has_passages(USER, "m", exclude_conversation_id="c-first")
                is False
            )
            assert (
                await memory_chats.has_passages(USER, "m", exclude_conversation_id="c-second")
                is True
            )
            assert await memory_chats.has_passages(USER, "m") is True

            # Second distinct chat indexed -> promotes to "multi".
            await memory_chats._seed_passages_cache(
                UnindexedChat("c-second", USER, 2, 0), "m", [today_passage]
            )
            assert store[cache_key] == "multi"
            assert (
                await memory_chats.has_passages(USER, "m", exclude_conversation_id="c-first")
                is True
            )

            # Legacy "1" value from a rolling deploy still behaves as "multi".
            store[cache_key] = "1"
            assert (
                await memory_chats.has_passages(USER, "m", exclude_conversation_id="c-first")
                is True
            )
        memory_chats._forget_passages_state(USER)

    async def test_a_failing_embedder_costs_the_words_and_not_the_turn(self) -> None:
        lookup = AsyncMock()
        with (
            patch.object(memory_chats, "has_passages", new=AsyncMock(return_value=True)),
            patch.object(retrieval, "embed_query", new=AsyncMock(side_effect=TimeoutError)),
            patch.object(memory_chats, "nearest_said", new=lookup),
        ):
            assert await said_before(USER, "find me a flat", conversation_id=None) == []

        lookup.assert_not_awaited()


class TestEpisodeSearchWindowFollowsTheUsersTimezone:
    async def test_the_lookback_window_starts_from_the_users_local_today(self) -> None:
        """Journal days are keyed by the user's LOCAL date; a UTC-based lookback would exclude the newest local day for a UTC+ user."""
        local = date_type(2026, 8, 27)
        search = AsyncMock(return_value=[])
        with (
            patch("app.memory.retrieval.local_today", AsyncMock(return_value=local)),
            patch.object(pg_store, "search_episode_entries", search),
            patch.object(retrieval, "_episode_summary_search", AsyncMock(return_value=[])),
        ):
            await retrieval.recall_episodes("u1", "ran the release")

        assert last_await(search).kwargs["window"] == TimeWindow(
            since=local - timedelta(days=EPISODE_SEARCH_DAYS)
        )


class TestInteractiveRecallEmbeds:
    """Recall embeds and reranks on the user's turn use the fail-fast budget; a slow sidecar warns instead of stalling."""

    async def test_ann_search_embeds_interactively_with_the_query_vector(self) -> None:
        seen: dict[str, object] = {}

        async def fake_embed(query: str, *, interactive: bool = False) -> list[float]:
            seen["embed"] = (query, interactive)
            return [0.42]

        async def fake_query(
            user_id: str, model: str, embedding: list[float], *args: object, **kwargs: object
        ):
            seen["vector"] = embedding
            seen["args"] = (user_id, model, args)
            return [("m1", 0.9)]

        with (
            patch.object(retrieval, "embed_query", new=fake_embed),
            patch.object(memory_vectors, "nearest_memories", new=fake_query),
        ):
            hits = await retrieval._ann_search(USER, "the query", EVERYTHING, {})

        assert seen["embed"] == ("the query", True)
        assert seen["vector"] == [0.42]
        assert seen["args"] == (USER, active_model().name, (ANN_CANDIDATES,))
        assert hits == [("m1", 0.9)]

    async def test_recall_chats_embeds_interactively(self) -> None:
        embed = AsyncMock(return_value=[0.7])
        with _chat_store(embed=embed):
            await recall_chats(USER, "the query")

        embed.assert_awaited_once_with("the query", interactive=True)

    async def test_episode_summary_search_embeds_interactively_with_the_query_vector(self) -> None:
        seen: dict[str, object] = {}

        async def fake_embed(query: str, *, interactive: bool = False) -> list[float]:
            seen["embed"] = (query, interactive)
            return [0.55]

        async def fake_episodes(
            user_id: str, model: str, embedding: list[float], limit: int, **_: object
        ):
            seen["vector"] = embedding
            return []

        with (
            patch.object(retrieval, "embed_query", new=fake_embed),
            patch.object(memory_vectors, "nearest_episodes", new=fake_episodes),
        ):
            await retrieval._episode_summary_search(USER, "the query", 5, MARCH)

        assert seen["embed"] == ("the query", True)
        assert seen["vector"] == [0.55]

    async def test_rerank_scores_warns_with_context_when_the_sidecar_fails(self) -> None:
        with patch.object(
            retrieval, "rerank", new=AsyncMock(side_effect=httpx.ReadTimeout("boom"))
        ):
            async with captured_wide_event() as event:
                result = await retrieval._rerank_scores("q", ["a", "b"])

        assert result is None
        assert event["warnings"] == [
            {
                "msg": "memory_rerank_skipped",
                "error": "boom",
                "error_type": "ReadTimeout",
                "document_count": 2,
            }
        ]

    @pytest.mark.regression
    async def test_ann_search_falls_back_to_no_hits_when_the_embed_sidecar_fails(self) -> None:
        # A slow/overloaded embedding sidecar must degrade recall to the FTS leg,
        # not fail the user's turn: _ann_search reports the skip (None) and never touches
        # pgvector. Before the fix the raw HTTP error propagated out of recall.
        query_similar = AsyncMock()
        with (
            patch.object(
                retrieval, "embed_query", new=AsyncMock(side_effect=httpx.ReadTimeout("slow"))
            ),
            patch.object(memory_vectors, "nearest_memories", new=query_similar),
        ):
            hits = await retrieval._ann_search(USER, "the query", EVERYTHING, {})
        assert hits is None
        query_similar.assert_not_awaited()

    @pytest.mark.regression
    async def test_a_chat_search_that_could_not_run_is_not_told_as_nothing_found(self) -> None:
        embed = AsyncMock(side_effect=httpx.ReadTimeout("slow"))
        with _chat_store(best={OLD: [_passage(OLD, 1, "x")]}, embed=embed) as store:
            with pytest.raises(httpx.ReadTimeout):
                await recall_chats(USER, "q")
        store.nearest_chats.assert_not_awaited()

    async def test_episode_summary_search_returns_empty_when_the_embed_sidecar_fails(self) -> None:
        query_episodes = AsyncMock()
        with (
            patch.object(
                retrieval, "embed_query", new=AsyncMock(side_effect=httpx.ReadTimeout("slow"))
            ),
            patch.object(memory_vectors, "nearest_episodes", new=query_episodes),
        ):
            assert await retrieval._episode_summary_search(USER, "q", 5, MARCH) == []
        query_episodes.assert_not_awaited()

    async def test_embed_query_interactive_warns_with_context_when_the_sidecar_fails(self) -> None:
        with patch.object(
            retrieval, "embed_query", new=AsyncMock(side_effect=httpx.ReadTimeout("boom"))
        ):
            async with captured_wide_event() as event:
                result = await retrieval._embed_query_interactive("q")

        assert result is None
        assert event["warnings"] == [
            {
                "msg": "memory_embed_query_skipped",
                "error": "boom",
                "error_type": "ReadTimeout",
            }
        ]

    async def test_embed_query_operation_timeout_is_also_handled(self) -> None:
        # The interactive budget can raise a bare TimeoutError, not only httpx
        # errors; the fallback must catch it too (mirrors the rerank leg).
        with patch.object(retrieval, "embed_query", new=AsyncMock(side_effect=TimeoutError)):
            assert await retrieval._embed_query_interactive("q") is None
