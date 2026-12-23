"""When several tasks are one thing to the user, so the brief says it once."""

from app.models.brief_task_models import BriefTask


def same_text_key(text: str) -> str:
    """Fold whitespace and case, so two spellings of one title compare equal."""
    return " ".join(text.split()).casefold()  # pragma: no mutate — spaced joins stay injective


def subject_key(doc: BriefTask) -> str:
    """Return what makes tasks one thing to the user: the outside thing it owns, a shared parent, else the same title.

    The inbox desk's threads share the desk as parent yet are one subject each.
    """
    if doc.ref is not None:
        return f"ref:{doc.ref.source.value}:{doc.ref.id}"
    return f"parent:{doc.parent_id}" if doc.parent_id else same_text_key(doc.title)
