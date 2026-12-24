"""What the user typed to a question a background run asked. A leaf: the run's config carries it."""

from pydantic import BaseModel, ConfigDict


class TypedAnswer(BaseModel):
    """The question a background run asked and the user's own words to it, theirs for that question alone."""

    model_config = ConfigDict(frozen=True)

    question: str
    words: str
