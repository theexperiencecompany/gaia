"""A reply's text is spoken in sentence-sized chunks, and the heard offset rounds down to the last whole chunk."""

import asyncio

from livekit.agents.tokenize.blingfire import SentenceTokenizer as LiveKitSentences
import pytest
from src.speech import PromptSentences, ReplySpeech

FIRST = "Your flight to **Berlin** leaves at nine tomorrow morning."
SECOND = " The hotel near the station is booked for two nights."


def spoken_reply() -> ReplySpeech:
    speech = ReplySpeech("r1")
    speech.add(FIRST)
    speech.add(SECOND)
    speech.finish()
    return speech


def test_each_sentence_is_flushed_once_sanitised_for_speech() -> None:
    speech = ReplySpeech("r1")
    first = speech.add(FIRST)
    assert first is not None
    assert first.spoken == "Your flight to Berlin leaves at nine tomorrow morning."
    assert speech.add(" Short") is None


def test_the_heard_offset_is_the_end_of_the_last_chunk_played_whole() -> None:
    speech = spoken_reply()
    spoken_first = "Your flight to Berlin leaves at nine tomorrow morning."
    assert speech.heard_through("") == 0
    assert speech.heard_through(spoken_first[:20]) == 0
    # The aligned transcript drops the chunks' spacing; only the letters count.
    assert speech.heard_through(spoken_first.replace(" ", "")) == len(FIRST)
    assert speech.heard_through(spoken_first + " The hotel") == len(FIRST)
    assert speech.heard_through(spoken_first + SECOND) == len(FIRST + SECOND)


def test_the_chunks_end_when_the_reply_settles() -> None:
    async def chunks() -> list[str]:
        return [chunk async for chunk in spoken_reply().chunks()]

    assert asyncio.run(chunks()) == [
        "Your flight to Berlin leaves at nine tomorrow morning. ",
        "The hotel near the station is booked for two nights. ",
    ]


async def _sent_before_more_comes(*chunks: str) -> list[str]:
    """Return what TTS has been given once chunks are in and the reply is still being written."""
    stream = PromptSentences().stream()
    for chunk in chunks:
        stream.push_text(chunk)
    sent: list[str] = []
    while True:
        try:
            sent.append((await asyncio.wait_for(anext(stream), timeout=0.05)).token)
        except TimeoutError:
            await stream.aclose()
            return sent


def test_every_sentence_is_one_to_the_voice_it_is_joined_for() -> None:
    async def joined() -> str:
        return "".join([chunk async for chunk in spoken_reply().chunks()])

    assert LiveKitSentences().tokenize(asyncio.run(joined())) == [
        "Your flight to Berlin leaves at nine tomorrow morning.",
        "The hotel near the station is booked for two nights.",
    ]


def test_the_first_sentence_is_spoken_before_the_second_is_written() -> None:
    first = "Smile Studio is open on Saturday, and it is ten minutes away on foot."
    assert asyncio.run(_sent_before_more_comes(first)) == [first]


@pytest.mark.parametrize(
    "unfinished",
    ["You have an appointment on Saturday with Dr.", "The whole thing comes to about 3."],
)
def test_a_full_stop_that_may_not_end_the_sentence_waits_for_more(unfinished: str) -> None:
    assert asyncio.run(_sent_before_more_comes(unfinished)) == []
