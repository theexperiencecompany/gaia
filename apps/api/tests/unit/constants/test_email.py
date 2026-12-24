"""The address pattern read over untrusted text: what it finds, and that a long run cannot stall it."""

import time

from app.constants.email import EMAIL_ADDRESS


def test_every_address_in_running_text_is_found() -> None:
    text = "From <ana.b+x@mail.acme.co>, cc:bob@x.io; not-an@address, c@d.ee."
    assert EMAIL_ADDRESS.findall(text) == ["ana.b+x@mail.acme.co", "bob@x.io", "c@d.ee"]


def test_a_long_unbroken_run_is_read_in_linear_time() -> None:
    started = time.perf_counter()
    assert EMAIL_ADDRESS.findall("a" * 200_000 + " bob@x.io") == ["bob@x.io"]
    assert time.perf_counter() - started < 1
