"""Adversarial recall tests — hybrid retrieval against a real seeded corpus.

The corpus deliberately plants distractors with overlapping vocabulary
("Nadia loves Italian food" / "Arjun ate Italian in SF" / "Marco is Arjun's
Italian colleague") so the rerank stage has to actually discriminate, not
just match keywords. Everything runs against real Postgres FTS, real pgvector
ANN and the real fastembed cross-encoder; only ingestion-time LLM calls are
canned (and none of these tests need one).
"""

from datetime import UTC, date, datetime, timedelta
import time

import pytest
from sqlalchemy import update

from app.constants.memory import ANN_CANDIDATES
from app.db.memory_scope import RecallScope, TimeWindow
from app.db.tables.memory import MemoryRecord
from app.memory.engine import memory_engine
from app.memory.pg_store._session import memory_session
from app.models.memory_models import MemorySearchResult
from tests.integration.real.memory.conftest import MakeMemoryUser
from tests.integration.real.memory.store import (
    MemorySpec,
    fetch_memory_rows,
    memory_vector_ids,
    seed_memories,
    vector_matches,
)

pytestmark = pytest.mark.memory

_BIRTHDAY_FACT = "Arjun's girlfriend Nadia's birthday is March 12."
_NADIA_ITALIAN = "Nadia loves Italian food."
_SF_ITALIAN_DISTRACTOR = "Arjun ate Italian food in San Francisco last week."
_MARCO_DISTRACTOR = "Marco is Arjun's Italian colleague on the platform team."
_JIRA_FACT = "Arjun's Jira ticket PROJ-4821 tracks the auth service refactor."

# Distinct probes for the latency test — `recall` is cached per (user, query),
# so reusing one query would measure Redis rather than the retrieval pipeline.
_LATENCY_PROBE_QUERIES = (
    "what are Arjun's morning routines",
    "what food does Arjun like",
    "which Jira ticket is Arjun working on",
)
# Prod target is <150ms P95 (see app/memory/retrieval.py); CI lands ~300-500ms
# (a 506ms run once failed a 500ms bound — the flake this replaced) and swings
# ~10x across hardware, so this is a loose ceiling, printed but never asserted.
_RECALL_LATENCY_SOFT_TARGET_MS = 1500

# 60+ memories across 10 folders. Several share vocabulary on purpose.
_CORPUS: list[MemorySpec] = [
    # relationships (7)
    {"content": _BIRTHDAY_FACT, "category": "relationships", "importance": 0.9},
    {"content": _NADIA_ITALIAN, "category": "relationships"},
    {
        "content": "Arjun and Nadia celebrated their second anniversary in October.",
        "category": "relationships",
    },
    {
        "content": "Nadia works as a pediatric nurse at Manipal Hospital.",
        "category": "relationships",
    },
    {"content": "Nadia is allergic to shellfish.", "category": "relationships", "importance": 0.8},
    {"content": "Arjun's sister Priya lives in Toronto.", "category": "relationships"},
    {"content": "Arjun's mother calls him every Sunday evening.", "category": "relationships"},
    # food-preferences (6)
    {"content": "Arjun is vegetarian.", "category": "food-preferences", "importance": 0.9},
    {"content": _SF_ITALIAN_DISTRACTOR, "category": "food-preferences"},
    {"content": "Arjun likes oat-milk lattes.", "category": "food-preferences"},
    {"content": "Arjun dislikes overly sweet desserts.", "category": "food-preferences"},
    {
        "content": "Arjun's favorite restaurant in Bengaluru is Burma Burma.",
        "category": "food-preferences",
    },
    {
        "content": "Arjun drinks two coffees a day, one before standup.",
        "category": "food-preferences",
    },
    # work (7)
    {"content": _MARCO_DISTRACTOR, "category": "work"},
    {"content": _JIRA_FACT, "category": "work"},
    {
        "content": "Arjun works as a software engineer at TechNova.",
        "category": "work",
        "importance": 0.9,
    },
    {"content": "Arjun's manager is Deepika Rao.", "category": "work"},
    {"content": "Arjun presents the quarterly platform review every January.", "category": "work"},
    {"content": "Arjun mentors two junior engineers, Rohan and Sam.", "category": "work"},
    {"content": "Arjun's standup is at 9:30 every weekday morning.", "category": "work"},
    # work/gaia (4)
    {
        "content": "Arjun is building GAIA, a personal AI assistant.",
        "category": "work/gaia",
        "importance": 0.9,
    },
    {"content": "GAIA's backend uses FastAPI and LangGraph.", "category": "work/gaia"},
    {
        "content": "Arjun plans to launch GAIA's mobile app in the third quarter.",
        "category": "work/gaia",
    },
    {"content": "GAIA stores canonical memory records in Postgres.", "category": "work/gaia"},
    # health (6)
    {
        "content": "Arjun goes to the gym at 7am on Mondays, Wednesdays and Fridays.",
        "category": "health",
    },
    {"content": "Arjun is mildly lactose intolerant but tolerates oat milk.", "category": "health"},
    {"content": "Arjun's optometrist appointment is every six months.", "category": "health"},
    {"content": "Arjun takes vitamin D supplements daily.", "category": "health"},
    {"content": "Arjun sleeps around midnight and wakes at 7:30am.", "category": "health"},
    {
        "content": "Arjun had knee surgery in 2021 and avoids running on concrete.",
        "category": "health",
    },
    # travel (6)
    {"content": "Arjun visited Lisbon in May and loved the tram rides.", "category": "travel"},
    {
        "content": "Arjun keeps a travel wishlist topped by Japan in cherry blossom season.",
        "category": "travel",
    },
    {"content": "Arjun prefers window seats on flights.", "category": "travel"},
    {"content": "Arjun has a Global Entry membership expiring in 2027.", "category": "travel"},
    {
        "content": "Arjun's preferred airline is Air India for domestic flights.",
        "category": "travel",
    },
    {"content": "Arjun gets motion sick on long bus rides.", "category": "travel"},
    # hobbies (6)
    {"content": "Arjun plays badminton on Saturday mornings.", "category": "hobbies"},
    {"content": "Arjun is learning to play the guitar.", "category": "hobbies"},
    {"content": "Arjun photographs street markets on weekend walks.", "category": "hobbies"},
    {"content": "Arjun reads science fiction before bed.", "category": "hobbies"},
    {"content": "Arjun maintains a sourdough starter named Doughvid.", "category": "hobbies"},
    {"content": "Arjun collects mechanical keyboards.", "category": "hobbies"},
    # finance (6)
    {"content": "Arjun's rent is due on the 5th of every month.", "category": "finance"},
    {"content": "Arjun invests monthly through a SIP on the 10th.", "category": "finance"},
    {"content": "Arjun splits utility bills with his flatmate Karan.", "category": "finance"},
    {"content": "Arjun's credit card statement closes on the 18th.", "category": "finance"},
    {"content": "Arjun is saving for a Japan trip next spring.", "category": "finance"},
    {"content": "Arjun uses Splitwise to track shared expenses.", "category": "finance"},
    # home (6)
    {
        "content": "Arjun lives in an apartment in Indiranagar, Bengaluru.",
        "category": "home",
        "importance": 0.9,
    },
    {"content": "Arjun's flatmate Karan works night shifts.", "category": "home"},
    {
        "content": "Arjun's apartment has a balcony garden with chillies and basil.",
        "category": "home",
    },
    {"content": "Arjun's landlord prefers rent via bank transfer.", "category": "home"},
    {"content": "Arjun's wifi router is in the living room closet.", "category": "home"},
    {"content": "Arjun's building has a power backup generator.", "category": "home"},
    # education (5)
    {"content": "Arjun graduated from BITS Pilani in computer science.", "category": "education"},
    {
        "content": "Arjun is taking an online course on distributed systems.",
        "category": "education",
    },
    {"content": "Arjun attended a LangGraph workshop in March.", "category": "education"},
    {"content": "Arjun wants to learn Japanese before the Japan trip.", "category": "education"},
    {"content": "Arjun's favorite professor taught compilers.", "category": "education"},
    # routines (5)
    {"content": "Arjun reviews his weekly agenda on Sunday nights.", "category": "routines"},
    {"content": "Arjun batch-cooks meals on Sunday afternoons.", "category": "routines"},
    {
        "content": "Arjun does a no-meetings deep-work block on Thursday mornings.",
        "category": "routines",
    },
    {"content": "Arjun waters the balcony garden every other day.", "category": "routines"},
    {"content": "Arjun journals for ten minutes after breakfast.", "category": "routines"},
]


@pytest.fixture
async def corpus_user(memory_user: str) -> str:
    """Seed the standard adversarial corpus for a dedicated user."""
    await seed_memories(memory_user, _CORPUS)
    return memory_user


def _contents(result: MemorySearchResult) -> list[str]:
    return [memory.content for memory in result.memories]


async def test_paraphrase_recall_indirect_girlfriend_gift_query(corpus_user: str) -> None:
    result = await memory_engine.recall(corpus_user, "when should I buy a gift for my girlfriend")
    contents = _contents(result)
    assert _BIRTHDAY_FACT in contents, (
        f"indirect paraphrase failed to surface the birthday fact; got: {contents}"
    )


async def test_distractors_do_not_outrank_the_target(corpus_user: str) -> None:
    result = await memory_engine.recall(
        corpus_user, "what food does my girlfriend Nadia like", limit=12
    )
    contents = _contents(result)
    assert _NADIA_ITALIAN in contents
    target_rank = contents.index(_NADIA_ITALIAN)
    for distractor in (_SF_ITALIAN_DISTRACTOR, _MARCO_DISTRACTOR):
        if distractor in contents:
            assert contents.index(distractor) > target_rank, (
                f"distractor outranked the target: {contents}"
            )


async def test_keyword_only_id_token_found_via_fts(corpus_user: str) -> None:
    # "PROJ-4821" appears in exactly one memory; an ID-like token is the
    # FTS plane's job — dense similarity alone has nothing to anchor on.
    result = await memory_engine.recall(corpus_user, "PROJ-4821")
    contents = _contents(result)
    assert _JIRA_FACT in contents, f"keyword token not recalled; got: {contents}"


async def test_category_prefix_filter_scopes_to_subtree(corpus_user: str) -> None:
    result = await memory_engine.recall(
        corpus_user, "Italian", limit=12, scope=RecallScope(folder="work")
    )
    assert result.memories, "category-scoped recall returned nothing"
    for memory in result.memories:
        assert memory.category_path == "work" or memory.category_path.startswith("work/"), (
            f"memory leaked from outside the prefix: {memory.category_path}"
        )
    assert _NADIA_ITALIAN not in _contents(result)


async def test_expired_forget_after_never_returned_even_with_live_vector(
    memory_user: str,
) -> None:
    now = datetime.now(UTC)
    expired, live = await seed_memories(
        memory_user,
        [
            {
                "content": "Arjun has a dentist appointment on June 5 at 3pm.",
                "category": "health",
                "forget_after": now - timedelta(days=1),
            },
            {
                "content": "Arjun's dentist is Dr. Mehta at Smile Care clinic.",
                "category": "health",
            },
        ],
    )
    # The expired memory keeps its vector (expiry is read-time only)...
    assert expired.id in await memory_vector_ids(memory_user)

    # ...but recall must filter it out at hydration.
    result = await memory_engine.recall(memory_user, "dentist appointment")
    contents = _contents(result)
    assert live.content in contents
    assert expired.content not in contents, "expired memory leaked into recall"


async def test_superseded_chain_returns_only_newest_version(memory_user: str) -> None:
    (old,) = await seed_memories(
        memory_user,
        [{"content": "Arjun lives in Bengaluru.", "category": "home"}],
    )
    updated = await memory_engine.update_memory(
        memory_user, str(old.id), "Arjun lives in San Francisco."
    )
    assert updated is not None

    result = await memory_engine.recall(memory_user, "which city does Arjun live in")
    contents = _contents(result)
    assert "Arjun lives in San Francisco." in contents
    assert "Arjun lives in Bengaluru." not in contents, "superseded version leaked into recall"

    assert not await vector_matches(memory_user, old.id)


async def test_cross_user_isolation_is_absolute(make_memory_user: MakeMemoryUser) -> None:
    user_a = await make_memory_user()
    user_b = await make_memory_user()
    await seed_memories(
        user_a,
        [
            {"content": "User A's secret project is codenamed BLUEBIRD.", "category": "work"},
            {
                "content": "User A's girlfriend Nadia's birthday is March 12.",
                "category": "relationships",
            },
            {"content": "User A is vegetarian.", "category": "food-preferences"},
        ],
    )
    await seed_memories(
        user_b,
        [
            {"content": "User B's cat is named Whiskers.", "category": "pets"},
            {"content": "User B works at a bakery.", "category": "work"},
        ],
    )
    b_ids = {str(row.id) for row in await fetch_memory_rows(user_b)}
    a_ids = {str(row.id) for row in await fetch_memory_rows(user_a)}

    result_b = await memory_engine.recall(user_b, "secret project codenamed BLUEBIRD")
    assert all(memory.id in b_ids for memory in result_b.memories), (
        f"user B saw foreign memories: {_contents(result_b)}"
    )
    assert all("BLUEBIRD" not in content for content in _contents(result_b))

    result_a = await memory_engine.recall(user_a, "cat named Whiskers")
    assert all(memory.id in a_ids for memory in result_a.memories), (
        f"user A saw foreign memories: {_contents(result_a)}"
    )
    assert all("Whiskers" not in content for content in _contents(result_a))


async def test_graph_expansion_surfaces_relevant_sibling_not_incidental(
    memory_user: str,
) -> None:
    # Both facts are excluded by the category filter; the only path back is
    # 1-hop entity expansion through "Nadia", reranked against the query.
    relevant_sibling = "Nadia's ideal birthday gift is a vintage film camera."
    incidental_sibling = "Nadia works at Stripe in the payments division."
    await seed_memories(
        memory_user,
        [
            {
                "content": _BIRTHDAY_FACT,
                "category": "relationships",
                "entities": [("Nadia", "person")],
            },
            {
                "content": relevant_sibling,
                "category": "preferences",
                "entities": [("Nadia", "person")],
            },
            {
                "content": incidental_sibling,
                "category": "work",
                "entities": [("Nadia", "person")],
            },
        ],
    )
    without = await memory_engine.recall(
        memory_user,
        "what gift should I get my girlfriend for her birthday",
        scope=RecallScope(folder="relationships"),
        include_graph_expansion=False,
    )
    assert _contents(without) == [_BIRTHDAY_FACT]

    with_expansion = await memory_engine.recall(
        memory_user,
        "what gift should I get my girlfriend for her birthday",
        scope=RecallScope(folder="relationships"),
        include_graph_expansion=True,
    )
    contents = _contents(with_expansion)
    assert _BIRTHDAY_FACT in contents
    assert relevant_sibling in contents, (
        f"expansion did not surface the gift-relevant sibling; got: {contents}"
    )
    # The incidental sibling sits at the weak-cap boundary, so whether it
    # appears at all is tie-break noise; the stable contract is RANKING — it
    # must never outrank the gift-relevant sibling.
    if incidental_sibling in contents:
        assert contents.index(relevant_sibling) < contents.index(incidental_sibling), (
            f"incidental sibling outranked the relevant one; got: {contents}"
        )


async def test_empty_index_recall_returns_empty_gracefully(memory_user: str) -> None:
    result = await memory_engine.recall(memory_user, "anything at all")
    assert result.memories == []
    assert result.total_count == 0


async def test_warm_recall_returns_results_and_reports_latency(corpus_user: str) -> None:
    """Latency is printed against a soft target, never asserted — a fixed wall-clock bound flaked, swinging ~10x across GPU CI / CPU laptop / contended workers."""
    timings_ms: list[float] = []
    for query in _LATENCY_PROBE_QUERIES:
        started = time.perf_counter()
        result = await memory_engine.recall(corpus_user, query)
        timings_ms.append((time.perf_counter() - started) * 1000)
        assert result.memories, f"recall probe returned nothing: {query!r}"

    fastest_ms = min(timings_ms)
    rendered = ", ".join(f"{ms:.0f}ms" for ms in timings_ms)
    over = "" if fastest_ms < _RECALL_LATENCY_SOFT_TARGET_MS else " [over soft target]"
    print(
        f"\nwarm uncached recall latency: {rendered} "
        f"(fastest {fastest_ms:.0f}ms, soft target {_RECALL_LATENCY_SOFT_TARGET_MS}ms){over}"
    )


# ---------------------------------------------------------------------------
# Graph expansion correctness
# ---------------------------------------------------------------------------


async def test_graph_expansion_drops_incidental_sibling(
    memory_user: str,
) -> None:
    """Expansion reranks siblings in the same pool as base results, so an off-topic sibling sharing only the entity is dropped by the relevance cutoff."""
    await seed_memories(
        memory_user,
        [
            {
                "content": "Arjun's girlfriend Nadia has a birthday on March 12.",
                "category": "relationships",
                "entities": [("Nadia", "person")],
                "importance": 0.9,
            },
            {
                "content": "Nadia recently changed jobs at a fintech startup.",
                "category": "work",
                "entities": [("Nadia", "person")],
                "importance": 0.5,
            },
        ],
    )
    result = await memory_engine.recall(
        memory_user,
        "birthday gift for my girlfriend",
        include_graph_expansion=True,
    )
    contents = _contents(result)
    assert "Arjun's girlfriend Nadia has a birthday on March 12." in contents
    assert "Nadia recently changed jobs at a fintech startup." not in contents, (
        f"expansion injected an off-topic sibling; got: {contents}"
    )


async def test_graph_expansion_siblings_respect_kinds_filter(
    memory_user: str,
) -> None:
    """Expansion intentionally crosses category boundaries, but siblings must still obey the kinds filter."""
    from app.constants.memory import MemoryKind

    await seed_memories(
        memory_user,
        [
            {
                "content": "Arjun's colleague Marco works on the platform team.",
                "category": "work",
                "entities": [("Marco", "person")],
                "importance": 0.9,
            },
            # Same entity, wrong kind — must be blocked by kinds=[FACT].
            {
                "content": "Marco visited Goa last November.",
                "category": "work",
                "kind": MemoryKind.EXPERIENCE,
                "entities": [("Marco", "person")],
                "importance": 0.6,
            },
        ],
    )

    result = await memory_engine.recall(
        memory_user,
        "colleague Marco platform team",
        scope=RecallScope(kinds=[MemoryKind.FACT]),
        include_graph_expansion=True,
        limit=10,
    )
    for memory in result.memories:
        assert memory.kind == MemoryKind.FACT, f"expansion leaked a non-FACT kind: {memory.kind!r}"
    assert "Marco visited Goa last November." not in _contents(result), (
        "experience sibling leaked through kinds=[FACT] filter"
    )


async def test_graph_expansion_expired_sibling_never_appears(
    memory_user: str,
) -> None:
    """A sibling whose forget_after is in the past must be excluded even via expansion."""
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    await seed_memories(
        memory_user,
        [
            {
                "content": "Arjun's friend Priya lives in Toronto.",
                "category": "relationships",
                "entities": [("Priya", "person")],
                "importance": 0.9,
            },
            {
                "content": "Priya's temporary phone number is +1-416-555-0123.",
                "category": "relationships",
                "entities": [("Priya", "person")],
                "importance": 0.6,
                "forget_after": now - timedelta(days=1),  # already expired
            },
        ],
    )
    result = await memory_engine.recall(
        memory_user,
        "friend Priya Toronto",
        include_graph_expansion=True,
        limit=10,
    )
    assert "Priya's temporary phone number is +1-416-555-0123." not in _contents(result), (
        "expired sibling appeared in recall via graph expansion"
    )


@pytest.mark.regression
async def test_a_folder_search_finds_matches_outnumbered_by_closer_ones_elsewhere(
    memory_user: str,
) -> None:
    """The folder was applied to the 30 nearest, so a folder with none among them looked empty."""
    closer_elsewhere: list[MemorySpec] = [
        {"content": f"Arjun loved the pasta at Italian restaurant {i}.", "category": "food"}
        for i in range(ANN_CANDIDATES + 5)
    ]
    await seed_memories(
        memory_user,
        [
            *closer_elsewhere,
            {"content": "Arjun's cousin Marco is a chef.", "category": "relationships"},
        ],
    )

    result = await memory_engine.recall(
        memory_user,
        "the pasta Arjun loved at the Italian restaurant",
        scope=RecallScope(folder="relationships"),
        include_graph_expansion=False,
    )

    assert [memory.content for memory in result.memories] == ["Arjun's cousin Marco is a chef."]


@pytest.mark.parametrize(
    ("window", "found"),
    [
        (TimeWindow(date(2026, 3, 1), date(2026, 3, 31)), {"happened in March", "said in March"}),
        (TimeWindow(date(2026, 3, 10), date(2026, 3, 10)), {"happened in March"}),
        (TimeWindow(date(2026, 3, 12), date(2026, 3, 14)), {"happened in March"}),
        (TimeWindow(since=date(2026, 6, 2)), set()),
        (TimeWindow(until=date(2026, 2, 28)), set()),
    ],
    ids=["month", "first day", "inside the span", "after", "before"],
)
async def test_a_time_window_matches_when_it_happened_or_when_it_was_said(
    memory_user: str, window: TimeWindow, found: set[str]
) -> None:
    happened, said = await seed_memories(
        memory_user,
        [{"content": "Arjun's trip to Lisbon"}, {"content": "Arjun wants another trip to Lisbon"}],
    )
    async with memory_session() as session:
        await session.execute(
            update(MemoryRecord)
            .where(MemoryRecord.id == happened.id)
            .values(
                occurred_start=datetime(2026, 3, 10, tzinfo=UTC),
                occurred_end=datetime(2026, 3, 14, tzinfo=UTC),
                mentioned_at=datetime(2026, 6, 1, 23, tzinfo=UTC),
            )
        )
        await session.execute(
            update(MemoryRecord)
            .where(MemoryRecord.id == said.id)
            .values(mentioned_at=datetime(2026, 3, 31, 23, 30, tzinfo=UTC))
        )
        await session.commit()
    names = {str(happened.id): "happened in March", str(said.id): "said in March"}

    result = await memory_engine.recall(
        memory_user,
        "Arjun's Lisbon trip",
        scope=RecallScope(window=window),
        include_graph_expansion=False,
    )

    assert {names[memory.id] for memory in result.memories if memory.id} == found
