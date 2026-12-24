"""The e2e tests' scripted model: a call its script has no answer for is an error, when replays are off."""

import pytest

from tests.e2e._harness.graph_run import streaming_model


async def test_a_call_past_the_script_fails_and_says_what_asked_for_it() -> None:
    model = streaming_model(["only answer"])
    model.replays = False
    assert (await model.ainvoke("first")).content == "only answer"

    with pytest.raises(AssertionError, match=r"model call 2 of a script of 1, .*'one more'$"):
        await model.ainvoke("one more")

    (asked,) = model.unscripted
    assert asked.endswith("last shown HumanMessage: 'one more'")
