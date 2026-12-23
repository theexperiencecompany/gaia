"""observations.md in a run prompt, and the old canvas section carried into it."""

from datetime import date

from app.agents.prompts.inbox_desk_prompts import INBOX_DESK_OBSERVATIONS_FILE
from app.constants.task_work import OBSERVATIONS_PROMPT_MAX_CHARS
from app.services.todo_observations import bounded_observations

TODAY = date(2026, 10, 3)


def test_observations_within_the_cap_reach_the_prompt_whole() -> None:
    whole = "o" * OBSERVATIONS_PROMPT_MAX_CHARS

    assert bounded_observations(whole) == whole


def test_the_seeds_commented_example_is_never_taken_for_a_conclusion() -> None:
    observations = INBOX_DESK_OBSERVATIONS_FILE + "x" * OBSERVATIONS_PROMPT_MAX_CHARS

    shown = bounded_observations(observations)

    assert "<what it is>" not in shown
    assert shown.splitlines()[1:] == ["# Observations", "## Senders", "## Recurring", "## People"]


def test_the_truncation_note_names_the_real_length_and_the_full_file() -> None:
    """The note tells the run what it is looking at and where the rest lives."""
    entry = "### a@example.com\n- conclusion: alerts, low priority\n"
    observations = "## Senders\n" + entry * (OBSERVATIONS_PROMPT_MAX_CHARS // len(entry) + 5)

    note = bounded_observations(observations).splitlines()[0]

    assert f"only the conclusions of {len(observations)} characters" in note
    assert "read observations.md before you write it]" in note
    assert "XX" not in note


def test_conclusions_past_the_cap_are_cut_at_a_whole_line() -> None:
    entry = "### a@example.com\n- conclusion: " + "c" * 80 + "\n"
    observations = "## Senders\n" + entry * (OBSERVATIONS_PROMPT_MAX_CHARS // len(entry) + 5)

    shown = bounded_observations(observations)

    assert len(shown) <= OBSERVATIONS_PROMPT_MAX_CHARS
    assert set(shown.splitlines()[1:]) <= set(observations.splitlines())
    assert len(shown) > OBSERVATIONS_PROMPT_MAX_CHARS - len(entry)


def test_a_comment_spanning_lines_does_not_take_the_conclusion_below_it() -> None:
    """The comment is cut out BEFORE the lines are picked, so the line under it survives."""
    body = "- conclusion: alerts, low priority\n"
    observations = "## Senders\n<!-- a note to the reader\nspanning two lines -->\n" + body * 400

    shown = bounded_observations(observations)
    without = bounded_observations("## Senders\n" + body * 400)

    assert "a note to the reader" not in shown
    # The comment costs the prompt nothing: the same conclusions reach it either way.
    assert shown.splitlines()[1:] == without.splitlines()[1:]


def test_a_comment_inside_a_conclusion_leaves_the_conclusion_intact() -> None:
    """A comment in the middle of a line is cut out of that line, not replaced."""
    body = "- conclusion: alerts, low priority\n"
    observations = "## Senders\n- conclusion: GitHub<!-- inline --> notifications\n" + body * 400

    shown = bounded_observations(observations)

    assert "- conclusion: GitHub notifications" in shown
    assert "<!--" not in shown
    assert "inline" not in shown


def _room_for(file_length: int) -> int:
    """Return the characters bounded_observations leaves for the body of a file that long.

    The truncation note embeds the file's own character count, so its length (and the
    room it leaves) is a function of the file's length alone. Holding that fixed is what
    lets a test size a body to land exactly on the room.
    """
    head = "## Senders\n"
    filler = "p" * (file_length - len(head))
    note = bounded_observations(head + filler).splitlines()[0]
    return OBSERVATIONS_PROMPT_MAX_CHARS - len(note) - 1


def test_conclusions_past_the_room_are_cut_so_no_line_is_left_half_written() -> None:
    """A body one character past the room is cut back to its last whole line."""
    head = "## Senders\n"
    file_length = OBSERVATIONS_PROMPT_MAX_CHARS * 3
    room = _room_for(file_length)

    line = "- conclusion: " + "c" * 19  # 33 characters; 34 counting the newline that joins it
    count = 173
    # The heading is kept as well as the conclusions, so it counts against the room too. The
    # body is sized to sit exactly TWO characters past the room: a room one character wider
    # would have kept the whole body, and this is where the two answers come apart.
    prefix = len(head.strip()) + 1
    pad = room + 2 - prefix - (34 * count - 1)
    body = "\n".join([line] * (count - 1) + ["- conclusion: " + "c" * (19 + pad)])
    observations = head + body + "\n" + "p" * (file_length - len(head) - len(body) - 1)

    shown = bounded_observations(observations)

    assert prefix + len(body) == room + 2
    # The cut happened: the prompt ends on a whole line instead of carrying the overhang.
    assert len("\n".join(shown.splitlines()[1:])) <= room
    assert shown.splitlines()[1:].count(line) == count - 1


def test_conclusions_that_exactly_fill_the_room_are_kept_whole() -> None:
    """A body landing exactly on the room is kept whole."""
    head = "## Senders\n"
    file_length = OBSERVATIONS_PROMPT_MAX_CHARS * 3
    room = _room_for(file_length)

    line = "- conclusion: " + "c" * 19
    count = 170
    kept = len(head.strip()) + 1 + len("\n".join([line] * count))
    body = "\n".join([line] * (count - 1) + ["- conclusion: " + "c" * (19 + room - kept)])
    observations = head + body + "\n" + "p" * (file_length - len(head) - len(body) - 1)

    shown = bounded_observations(observations)

    assert len("\n".join(shown.splitlines()[1:])) == room
