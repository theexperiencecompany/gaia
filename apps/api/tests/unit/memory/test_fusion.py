"""Several rankings merged into one."""

import pytest

from app.memory.fusion import fuse


@pytest.mark.unit
class TestFuse:
    def test_agreement_beats_a_single_top_rank(self) -> None:
        assert fuse((1.0, ["a", "b"]), (1.0, ["c", "b"]))[0] == "b"

    def test_one_ranking_keeps_its_order_and_nothing_twice(self) -> None:
        assert fuse((1.0, ["x", "y"])) == ["x", "y"]
        assert sorted(fuse((1.0, ["a", "b"]), (1.0, ["b", "a"]))) == ["a", "b"]
        assert fuse((1.0, []), (1.0, [])) == []

    @pytest.mark.parametrize(("weight", "winner"), [(1.0325, "first"), (1.0333, "third")])
    def test_a_place_is_worth_its_weight_over_sixty_and_the_place(
        self, weight: float, winner: str
    ) -> None:
        """First is worth 1/61 and third weight/63: they are level at 1.0328."""
        ranked = fuse((1.0, ["first"]), (weight, ["x", "y", "third"]))
        assert (ranked.index("third") < ranked.index("first")) == (winner == "third")
