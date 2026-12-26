"""Turn prep: the work a turn starts at request arrival so it overlaps ingress."""

from unittest.mock import patch

from app.services.conversation import turn_prep


def test_prep_starts_the_memory_and_catalog_query_embeddings() -> None:
    with (
        patch.object(turn_prep, "start_query_embedding") as memory_embed,
        patch.object(turn_prep, "start_catalog_query_embedding") as catalog_embed,
    ):
        turn_prep.start_turn_prep("who am I dating")

    memory_embed.assert_called_once_with("who am I dating")
    catalog_embed.assert_called_once_with("who am I dating")
