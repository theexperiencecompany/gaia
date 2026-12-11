from tests.contracts.postgres.index_plans import IndexCatalog, IssuedStatement, unindexed_scans

CATALOG = IndexCatalog(
    partial=frozenset(),
    leading={"conversations": frozenset({"conversation_id"})},
)
STATEMENT = IssuedStatement(
    finder="ConversationRepository.has_sent_message", sql="SELECT ...", parameters=()
)
HEADS_WALK = {
    "Node Type": "Index Scan",
    "Relation Name": "conversations",
    "Index Name": "conversations_conversation_id_user_id_key",
    "Filter": "(system_purpose IS NULL)",
}
ENTRIES_READ = {
    "Node Type": "Index Scan",
    "Relation Name": "conversation_entries",
    "Index Name": "ix_conversation_entries_user_kind",
    "Index Cond": "((user_id)::text = $1)",
}


def test_an_index_walked_to_feed_a_merge_join_is_served_by_its_join_key() -> None:
    plan = {
        "Node Type": "Merge Join",
        "Merge Cond": "(conversation_entries.conversation_id = conversations.conversation_id)",
        "Plans": [ENTRIES_READ, HEADS_WALK],
    }

    assert unindexed_scans(STATEMENT, plan, CATALOG) == []


def test_a_merge_join_on_a_key_no_index_leads_with_still_judges_the_walk() -> None:
    plan = {
        "Node Type": "Merge Join",
        "Merge Cond": "(conversation_entries.user_id = conversations.user_id)",
        "Plans": [ENTRIES_READ, HEADS_WALK],
    }

    assert len(unindexed_scans(STATEMENT, plan, CATALOG)) == 1


def test_an_index_walked_for_a_filter_alone_is_still_unindexed() -> None:
    plan = {"Node Type": "Limit", "Plans": [HEADS_WALK]}

    [scan] = unindexed_scans(STATEMENT, plan, CATALOG)

    assert (scan.table, scan.predicate) == ("conversations", "(system_purpose IS NULL)")
