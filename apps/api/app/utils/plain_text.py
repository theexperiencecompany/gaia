"""Markdown as the plain words a surface without formatting shows, cut to a length."""

from markdown_it import MarkdownIt
from markdown_it.token import Token

_PARSER = MarkdownIt("commonmark")
_BREAKS = frozenset({"softbreak", "hardbreak"})


def plain_text(markdown: str) -> str:
    """Return the words of markdown, one line per block; a link keeps its label and loses its address."""
    lines = [
        _words(token) if token.type == "inline" else token.content.strip()
        for token in _PARSER.parse(markdown)
        if token.content.strip()
    ]
    return "\n".join(line for line in lines if line)


def _words(inline: Token) -> str:
    return "".join(
        " " if child.type in _BREAKS else child.content for child in inline.children or []
    ).strip()


def cut_at_word(text: str, limit: int) -> str:
    """Return text within limit characters, ended at a whole word with an ellipsis when it was longer."""
    if len(text) <= limit:
        return text
    kept = text[: limit - 1]
    if not text[limit - 1].isspace():
        kept = kept.rsplit(maxsplit=1)[0]
    return f"{kept.rstrip()}…"
