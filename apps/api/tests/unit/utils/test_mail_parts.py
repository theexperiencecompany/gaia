"""What of a mail is a file on it, and what is only a picture its text draws."""

import pytest

from app.utils.mail_parts import goes_with, is_drawn, pictures_drawn


@pytest.mark.parametrize(
    "html",
    [
        '<img src="cid:logo@acme">',
        "<IMG alt='us' SRC='CID:logo@acme'>",
        '<img src="cid:logo%40acme">',
        '<td background="cid:logo@acme"></td>',
        "<div style=\"background-image:url('cid:logo@acme')\"></div>",
    ],
)
def test_a_picture_is_known_however_the_text_draws_it(html: str) -> None:
    assert is_drawn("image/png", "<logo@acme>", pictures_drawn(html))


@pytest.mark.parametrize(
    ("content_type", "content_id"),
    [
        ("application/pdf", "<logo@acme>"),
        ("image/png", "<logo@acme2>"),
        ("image/png", None),
        (None, "<logo@acme>"),
    ],
)
def test_anything_the_text_does_not_draw_is_a_file(
    content_type: str | None, content_id: str | None
) -> None:
    assert not is_drawn(content_type, content_id, pictures_drawn('<img src="cid:logo@acme">'))


@pytest.mark.parametrize(
    "html",
    [
        '<a href="cid:logo@acme">our logo</a>',
        "<p>src=cid:logo@acme</p>",
        '<p>&lt;img src="cid:logo@acme"&gt;</p>',
        '<img src="https://acme.example/cid:logo@acme">',
    ],
)
def test_words_about_a_picture_do_not_draw_it(html: str) -> None:
    assert not is_drawn("image/png", "<logo@acme>", pictures_drawn(html))


def test_a_part_with_no_name_is_a_file_unless_it_is_the_text() -> None:
    assert goes_with(None, "application/pdf", is_leaf=True)
    assert goes_with("", "message/rfc822", is_leaf=False)
    assert goes_with("notes.txt", "text/plain", is_leaf=True)
    assert not goes_with(None, "text/html", is_leaf=True)
    assert not goes_with(None, "multipart/mixed", is_leaf=False)
